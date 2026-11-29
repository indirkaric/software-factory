"""After a merge the main checkout (and, once a task is merged, every linked service's) is
fast-forwarded to origin/<base>; anything in the way only warns.

Run: python3 -m unittest discover -s tests
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
JOB = ROOT / "kit/factory/bin/job"


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class RefreshMainTest(unittest.TestCase):
    def setUp(self):
        self.job = load(JOB, "sf_job_refresh")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.base = self.job.BASE
        self.repo, self.origin = self.service("service")
        for name, value in [("REPO", self.repo), ("JOBS", self.repo / "factory/jobs")]:
            p = mock.patch.object(self.job, name, value)
            p.start()
            self.addCleanup(p.stop)

    def service(self, name, base=None):
        """A bare origin with one commit on base, and a main checkout cloned from it."""
        base = base or self.base
        origin = self.tmp / f"{name}.git"
        git(self.tmp, "init", "-q", "--bare", f"--initial-branch={base}", str(origin))
        repo = self.tmp / name
        git(self.tmp, "clone", "-q", str(origin), str(repo))
        for k, v in [("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")]:
            git(repo, "config", k, v)
        git(repo, "checkout", "-q", "-b", base)
        (repo / "a.txt").write_text("1\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "one")
        git(repo, "push", "-q", "origin", base)
        (repo / "factory").mkdir()
        (repo / "factory/config.json").write_text(json.dumps({"base_branch": base}))
        return repo, origin

    def land(self, repo, base=None):
        """A commit lands on origin/<base> from elsewhere (a merged PR). Returns its sha."""
        base = base or self.base
        other = self.tmp / f"{repo.name}-other"
        if not other.exists():
            git(self.tmp, "clone", "-q", "-b", base, str(self.tmp / f"{repo.name}.git"), str(other))
            for k, v in [("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")]:
                git(other, "config", k, v)
        git(other, "pull", "-q")
        (other / "b.txt").write_text(f"{len(list(other.iterdir()))}\n")
        git(other, "add", ".")
        git(other, "commit", "-qm", "merged PR")
        git(other, "push", "-q", "origin", base)
        return git(other, "rev-parse", "HEAD")

    def after_merge(self, job=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.job.refresh_after_merge(job or {"id": "001-x", "stage": "merged"})
        return err.getvalue()

    def test_fast_forwards_and_keeps_untracked_files(self):
        sha = self.land(self.repo)
        (self.repo / "notes.txt").write_text("mine\n")
        self.assertEqual("", self.after_merge())
        self.assertEqual(sha, git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual("mine\n", (self.repo / "notes.txt").read_text())

    def test_other_branch_warns_and_stays(self):
        git(self.repo, "checkout", "-q", "-b", "wip")
        head = git(self.repo, "rev-parse", "HEAD")
        self.land(self.repo)
        err = self.after_merge()
        self.assertIn("is on wip", err)
        self.assertEqual(1, len(err.strip().splitlines()))
        self.assertEqual(head, git(self.repo, "rev-parse", "HEAD"))

    def test_local_commits_warn_and_stay(self):
        self.land(self.repo)
        (self.repo / "a.txt").write_text("local\n")
        git(self.repo, "commit", "-qam", "local")
        head = git(self.repo, "rev-parse", "HEAD")
        err = self.after_merge()
        self.assertIn("couldn't fast-forward", err)
        self.assertEqual(1, len(err.strip().splitlines()))
        self.assertEqual(head, git(self.repo, "rev-parse", "HEAD"))

    def test_failed_fetch_only_warns(self):
        git(self.repo, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        err = self.after_merge()
        self.assertIn("couldn't update the main checkout", err)

    def task(self, linked_stage):
        other, _ = self.service("other", base="develop")
        (other / "factory/jobs/002-y").mkdir(parents=True)
        (other / "factory/jobs/002-y/job.json").write_text(json.dumps({"id": "002-y", "stage": linked_stage}))
        tdir = self.repo / "factory/jobs/001-x"
        tdir.mkdir(parents=True)
        (tdir / "task.json").write_text(json.dumps({"members": [
            {"service": "other", "repo": str(other), "job": "002-y"},
            {"service": "service", "repo": str(self.repo), "job": "001-x"}]}))
        return other, {"id": "001-x", "stage": "merged", "task": str(tdir)}

    def test_task_fast_forwards_every_linked_service(self):
        other, job = self.task("merged")
        mine, theirs = self.land(self.repo), self.land(other, "develop")
        self.assertEqual("", self.after_merge(job))
        self.assertEqual(mine, git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(theirs, git(other, "rev-parse", "HEAD"))

    def test_task_not_all_merged_leaves_linked_service(self):
        other, job = self.task("approve")
        before = git(other, "rev-parse", "HEAD")
        self.land(other, "develop")
        self.after_merge(job)
        self.assertEqual(before, git(other, "rev-parse", "HEAD"))

    def test_merge_of_already_merged_pr_refreshes(self):
        job = {"id": "001-x", "stage": "merging", "pr": 7}
        stubs = {"sync": lambda j: j, "task_members": lambda j: [("service", self.repo, j)],
                 "pr_state": lambda j: "MERGED", "save": lambda j: None,
                 "advance": lambda j, st, how=None: {**j, "stage": st}}
        with contextlib.ExitStack() as stack:
            for name, fn in stubs.items():
                stack.enter_context(mock.patch.object(self.job, name, side_effect=fn))
            refresh = stack.enter_context(mock.patch.object(self.job, "refresh_after_merge"))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.job.cmd_merge(job)
        refresh.assert_called_once()


if __name__ == "__main__":
    unittest.main()
