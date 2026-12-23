"""A sandbox for factory/bin/job: real git repos (a bare origin, the main checkout, a job
worktree), a fake `gh` on PATH that answers from a JSON state file and logs every call, and
fake `gate` and `verify` scripts. Tests drive the job module in-process.
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
JOB = ROOT / "kit/factory/bin/job"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
state_file = os.environ["FAKE_GH_STATE"]
state = json.load(open(state_file))
args = sys.argv[1:]
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")

def opt(name, default=None):
    return args[args.index(name) + 1] if name in args else default

def out(value):
    print(value if isinstance(value, str) else json.dumps(value))

def save():
    json.dump(state, open(state_file, "w"))

def fail(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)

kind, verb = (args + ["", ""])[:2]
pr = state.setdefault("pr", {})
if args[:2] == ["api", "user"]:
    out("op")
elif kind == "api" and "/actions/runs?" in verb:
    out({"workflow_runs": state.get("runs", [])})
elif kind == "api" and "/actions/runs/" in verb:
    out({"jobs": []})
elif kind == "api" and "-X" in args and "/labels" in " ".join(args):
    pass
elif kind == "api" and "-X" in args and "/pulls/" in " ".join(args):
    body = next((a[5:] for a in args if a.startswith("body=")), None)
    if body is not None:
        pr["body"] = body
        save()
elif kind == "run" and verb == "view":
    out("")
elif kind == "issue" and verb == "view":
    out(state.get("issues", {}).get(args[2], state["issue"]))
elif kind == "pr" and verb == "view":
    out({k: pr.get(k) for k in opt("--json", "").split(",")})
elif kind == "pr" and verb == "list" and "pr_list" in state:
    out(state["pr_list"])
elif kind == "issue" and verb == "create":
    out("https://github.test/factory/issues/" + str(len(state.setdefault("created", [])) + 90))
    state["created"].append({"repo": opt("-R"), "title": opt("--title"), "body": opt("--body")})
    save()
elif kind == "pr" and verb == "list":
    want = opt("--state", "open").upper()
    out([{"number": pr["number"], "url": pr["url"]}] if pr.get("state") == want else [])
elif kind == "pr" and verb == "create":
    pr.update({"number": 7, "url": "https://github.test/pr/7", "state": "OPEN", "isDraft": True, "body": opt("--body")})
    save()
elif kind == "pr" and verb == "ready":
    pr["isDraft"] = False
    save()
elif kind == "pr" and verb == "merge":
    if state.get("merge_error"):
        if state.get("merge_error_but_merged"):
            pr["state"] = "MERGED"
            save()
        fail(state["merge_error"])
    pr["state"] = "MERGED"
    save()
elif kind == "pr" and verb == "close":
    pr["state"] = "CLOSED"
    save()
elif kind in {"pr", "issue"} and verb in {"comment", "edit"}:
    pass
else:
    fail("fake gh: unknown call " + " ".join(args))
'''

FAKE_SCRIPT = '''#!/bin/sh
echo "$0 $*" >> "{log}"
case "$1 $2" in
  *" --merge") exit ${{FAKE_GATE_RC:-0}} ;;
esac
echo ok
'''


def load_job(name):
    loader = importlib.machinery.SourceFileLoader(name, str(JOB))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def identity(repo):
    for k, v in [("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")]:
        git(repo, "config", k, v)


class FactoryCase(unittest.TestCase):
    """setUp builds the sandbox; `self.job` is the loaded module, `self.new_job()` a job on a
    pushed branch with one commit on top of origin/<base>."""

    def setUp(self):
        self.job = load_job(f"sf_job_{type(self).__name__}")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.base = self.job.BASE
        self.origin = self.tmp / "service.git"
        git(self.tmp, "init", "-q", "--bare", f"--initial-branch={self.base}", str(self.origin))
        self.repo = self.tmp / "service"
        git(self.tmp, "clone", "-q", str(self.origin), str(self.repo))
        identity(self.repo)
        git(self.repo, "checkout", "-q", "-b", self.base)
        (self.repo / "README.md").write_text("service\n")
        (self.repo / ".gitignore").write_text("factory/\n.worktrees/\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "init")
        git(self.repo, "push", "-q", "origin", self.base)

        # fake gh, gate, verify
        bindir = self.tmp / "bin"
        bindir.mkdir()
        self.gh_state = self.tmp / "gh-state.json"
        self.gh_log = self.tmp / "gh-log.jsonl"
        self.gh_log.touch()
        self.scripts_log = self.tmp / "scripts.log"
        self.scripts_log.touch()
        (bindir / "gh").write_text(FAKE_GH)
        for name in ("gate", "verify"):
            (bindir / name).write_text(FAKE_SCRIPT.format(log=self.scripts_log))
        for p in bindir.iterdir():
            p.chmod(0o755)
        self.set_gh({"issue": {"number": 1, "title": "Thing", "body": "", "author": {"login": "author"},
                               "labels": [], "state": "OPEN", "url": "https://github.test/issues/1",
                               "comments": []}})
        env = {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}", "FAKE_GH_STATE": str(self.gh_state),
               "FAKE_GH_LOG": str(self.gh_log), "FAKE_GATE_RC": "0"}
        patches = [mock.patch.dict(os.environ, env)]
        for name, value in [("REPO", self.repo), ("JOBS", self.repo / "factory/jobs"), ("BIN", bindir),
                            ("FACTORY", self.repo / "factory"), ("LESSONS", self.repo / "factory/lessons.json"),
                            ("REF_GRANTS", self.tmp / "conf/reference-grants.json"), ("RETRY_WAITS", [0])]:
            patches.append(mock.patch.object(self.job, name, value))
        patches.append(mock.patch.object(self.job, "cost_usd", return_value=0.0))
        patches.append(mock.patch.object(self.job, "preflight", return_value=(True, [])))
        # rag off: a test never reaches a real rag-service (test_rag.py turns on a fake one)
        patches.append(mock.patch.object(self.job, "CONFIG", {**self.job.CONFIG, "ci_wait_minutes": 0,
                                                              "rag": {"enabled": "off"}}))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.assert_real_repo_untouched, self.real_repo_state())

    @staticmethod
    def real_repo_state():
        """This repo's worktrees and branches: a test must never touch them."""
        return (git(ROOT, "worktree", "list", "--porcelain"), git(ROOT, "branch", "--list"))

    def assert_real_repo_untouched(self, before):
        self.assertEqual(before, self.real_repo_state(), "a test touched the software-factory repo itself")

    # ---- fake GitHub -------------------------------------------------------

    def gh(self):
        return json.loads(self.gh_state.read_text())

    def set_gh(self, state):
        self.gh_state.write_text(json.dumps(state))

    def update_gh(self, **changes):
        state = self.gh()
        for k, v in changes.items():
            if k == "pr":
                state.setdefault("pr", {}).update(v)
            else:
                state[k] = v
        self.set_gh(state)

    def gh_calls(self):
        return [json.loads(l) for l in self.gh_log.read_text().splitlines()]

    def called(self, *prefix):
        return any(c[:len(prefix)] == list(prefix) for c in self.gh_calls())

    def scripts(self):
        return self.scripts_log.read_text()

    # ---- jobs --------------------------------------------------------------

    def new_job(self, job_id="001-thing", stage="build", round_=1, pr=None, pushed=True, commit=True):
        """A job on stage with its worktree on factory/<id>: one commit on top of the base, pushed."""
        worktree = self.repo / ".worktrees" / job_id
        branch = f"factory/{job_id}"
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(worktree), f"origin/{self.base}")
        identity(worktree)
        if commit:
            (worktree / f"{job_id}.txt").write_text("work\n")
            git(worktree, "add", ".")
            git(worktree, "commit", "-qm", f"work {job_id}")
        if pushed:
            git(worktree, "push", "-q", "origin", branch)
        d = self.repo / "factory/jobs" / job_id
        d.mkdir(parents=True)
        for n in range(1, round_ + 1):
            (d / f"round-{n}").mkdir()
        job = {
            "id": job_id, "issue": 1, "title": "Thing", "issue_url": "https://github.test/issues/1",
            "pr": pr, "pr_url": f"https://github.test/pr/{pr}" if pr else None,
            "branch": branch, "worktree": str(worktree),
            "stage": stage, "round": round_, "round_limit": self.job.CONFIG["max_rounds"],
            "intake": None, "agents": {"reviewers": ["code"]}, "gate": None, "reviews": {},
            "cost_usd": 0.0, "started": "2026-01-01T00:00:00Z", "ended": None, "claim": None,
            "task": None, "reference": None, "reference_source": None,
        }
        if pr:
            self.update_gh(pr={"number": pr, "url": job["pr_url"], "state": "OPEN", "isDraft": True, "body": ""})
        self.job.save(job)
        return job

    def head(self, job):
        return git(job["worktree"], "rev-parse", "HEAD")

    def write(self, job, name, text):
        path = self.job.job_dir(job["id"]) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def land_on_base(self, name="other.txt", text="other\n"):
        """A commit lands on origin/<base> from elsewhere (another PR merged)."""
        other = self.tmp / "elsewhere"
        if not other.exists():
            git(self.tmp, "clone", "-q", "-b", self.base, str(self.origin), str(other))
            identity(other)
        git(other, "pull", "-q")
        (other / name).write_text(text)
        git(other, "add", ".")
        git(other, "commit", "-qm", f"land {name}")
        git(other, "push", "-q", "origin", self.base)
        return git(other, "rev-parse", "HEAD")

    # ---- running -------------------------------------------------------------

    def quiet(self, fn, *args, **kwargs):
        """Call fn with stdout/stderr captured: (result, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = fn(*args, **kwargs)
        return result, out.getvalue(), err.getvalue()

    def advance(self, job, stage, how=None):
        result, _, _ = self.quiet(self.job.advance, self.job.sync(job), stage, how)
        return result

    def refused(self, job, stage, how=None):
        with self.assertRaises(self.job.Refused) as cm:
            self.advance(job, stage, how)
        return str(cm.exception)

    def saved(self, job):
        return self.job.peek(job["id"])
