"""factory/bin/job merge, approve and tasks: every branch of `job merge` (happy path, CI red,
conflict with the base, gate after the sync, GitHub refusals, auto_merge off), `job approve`,
and the task's merge order. Driven in the sandbox of factory_harness (real git, fake gh).

Run: python3 -m unittest discover -s tests
"""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from factory_harness import FactoryCase, git


class MergeTest(FactoryCase):
    def approved_job(self, **kw):
        job = self.new_job(stage="approve", pr=7, **kw)
        self.write(job, "decision.md", "APPROVE\n\n## Why\nGood.\n")
        return job

    def merge(self, job):
        _, out, err = self.quiet(self.job.cmd_merge, job)
        return self.saved(job), out, err

    def test_happy_path_merges_and_cleans_up(self):
        job = self.approved_job()
        landed = git(self.repo, "rev-parse", "HEAD")
        job, out, _ = self.merge(job)
        self.assertEqual("merged", job["stage"])
        self.assertIn("merged PR #7", out)
        self.assertEqual("MERGED", self.gh()["pr"]["state"])
        self.assertTrue(self.called("pr", "ready", "7"))
        self.assertTrue(self.called("pr", "merge", "7", "--squash"))
        self.assertIn("publish", self.scripts())
        self.assertFalse(Path(job["worktree"]).exists())
        self.assertNotIn(job["branch"], git(self.origin, "branch", "--list"))
        self.assertEqual(landed, git(self.repo, "rev-parse", "HEAD"))

    def test_main_checkout_is_fast_forwarded_after_merge(self):
        job = self.approved_job()
        landed = self.land_on_base()  # what the squash merge put on origin/<base>
        job, _, _ = self.merge(job)
        self.assertEqual(landed, git(self.repo, "rev-parse", "HEAD"))

    def test_only_approve_or_merging_can_merge(self):
        job = self.new_job(stage="review", pr=7)
        with self.assertRaises(SystemExit):
            self.merge(job)
        self.assertFalse(self.called("pr", "merge"))

    def test_already_merged_pr_just_follows(self):
        job = self.approved_job()
        self.update_gh(pr={"state": "MERGED"})
        job, out, _ = self.merge(job)
        self.assertEqual("merged", job["stage"])
        self.assertFalse(self.called("pr", "merge"))

    def test_red_ci_goes_to_a_human(self):
        job = self.approved_job()
        self.update_gh(runs=[{"id": 1, "run_number": 1, "name": "ci", "status": "completed",
                              "conclusion": "failure", "html_url": "https://github.test/run/1"}])
        job, out, _ = self.merge(job)
        self.assertEqual("needs-human", job["stage"])
        self.assertEqual("merge-failure.md", job["escalation"])
        self.assertIn("GitHub Actions failed", (self.job.job_dir(job["id"]) / "merge-failure.md").read_text())
        self.assertFalse(self.called("pr", "merge"))

    def test_auto_merge_off_waits_for_a_person(self):
        job = self.approved_job()
        with mock.patch.dict(self.job.CONFIG, {"auto_merge": False}):
            job, out, _ = self.merge(job)
        self.assertEqual("merging", job["stage"])
        self.assertIn("auto_merge is off", out)
        self.assertFalse(self.called("pr", "merge"))

    def test_refused_merge_goes_to_a_human(self):
        job = self.approved_job()
        self.update_gh(merge_error="GraphQL: Pull request is not mergeable")
        job, out, _ = self.merge(job)
        self.assertEqual("needs-human", job["stage"])
        self.assertIn("The merge failed", (self.job.job_dir(job["id"]) / "merge-failure.md").read_text())

    def test_retry_that_already_merged_is_merged(self):
        job = self.approved_job()
        self.update_gh(merge_error="Pull request was already merged", merge_error_but_merged=True)
        job, _, _ = self.merge(job)
        self.assertEqual("merged", job["stage"])

    def test_transient_github_error_leaves_the_job_in_merging(self):
        job = self.approved_job()
        self.update_gh(merge_error="HTTP 502: Bad Gateway")
        with self.assertRaises(self.job.Transient):
            self.quiet(self.job.cmd_merge, job)
        self.assertEqual("merging", self.saved(job)["stage"])

    def test_base_moved_cleanly_is_merged_in_and_gated(self):
        job = self.approved_job()
        self.land_on_base()
        job, _, _ = self.merge(job)
        self.assertEqual("merged", job["stage"])
        self.assertIn("--merge", self.scripts())

    def test_gate_failing_after_the_sync_goes_to_a_human(self):
        job = self.approved_job()
        self.land_on_base()
        before = self.head(job)
        with mock.patch.dict(os.environ, {"FAKE_GATE_RC": "1"}):
            job, _, _ = self.merge(job)
        self.assertEqual("needs-human", job["stage"])
        self.assertIn("gate failed after syncing", (self.job.job_dir(job["id"]) / "merge-failure.md").read_text())
        self.assertFalse(self.called("pr", "merge"))
        self.assertEqual(before, self.head(job), "the failed sync merge is undone")

    def test_conflict_with_the_base_goes_back_to_the_builder(self):
        job = self.approved_job()
        self.land_on_base(f"{job['id']}.txt", "theirs\n")  # the same file the job added
        job, out, _ = self.merge(job)
        self.assertEqual(("build", 2), (job["stage"], job["round"]))
        feedback = (self.job.job_dir(job["id"]) / "feedback-1.md").read_text()
        self.assertIn("From the factory while merging", feedback)
        self.assertIn(f"{job['id']}.txt", feedback)
        self.assertFalse(self.called("pr", "merge"))

    def test_third_conflict_goes_to_a_human(self):
        job = self.approved_job()
        for k in (1, 2):
            self.write(job, f"feedback-{k}.md", "# Feedback\n\nFrom the factory while merging, round 1.\n")
        self.land_on_base(f"{job['id']}.txt", "theirs\n")
        job, _, _ = self.merge(job)
        self.assertEqual("needs-human", job["stage"])
        self.assertIn("already resolved conflicts", (self.job.job_dir(job["id"]) / "merge-failure.md").read_text())


class ApproveCommandTest(FactoryCase):
    def test_human_approval_keeps_the_old_decision_and_merges(self):
        job = self.new_job(stage="needs-human", pr=7)
        self.write(job, "decision.md", "ESCALATE\n\n## Why\nAuthorization change.\n")
        self.quiet(self.job.cmd_approve, job, "Owner asked for it.")
        d = self.job.job_dir(job["id"])
        self.assertEqual("merged", self.saved(job)["stage"])
        self.assertTrue((d / "decision-1.md").read_text().startswith("ESCALATE"))
        self.assertIn("Owner asked for it.", (d / "decision.md").read_text())

    def test_only_from_needs_human(self):
        job = self.new_job(stage="review", pr=7)
        with self.assertRaises(self.job.Refused):
            self.quiet(self.job.cmd_approve, job, "")


class TaskTest(FactoryCase):
    """A task: a linked job in another service repo (merged first) and the root job here."""

    def linked(self, stage, decision=None):
        other = self.tmp / "other"
        d = other / "factory/jobs/002-y"
        d.mkdir(parents=True)
        (d / "job.json").write_text(json.dumps({"id": "002-y", "stage": stage}))
        if decision:
            (d / "decision.md").write_text(f"{decision}\n")
        return other

    def root(self, other, **kw):
        job = self.new_job(stage="approve", pr=7, **kw)
        self.write(job, "decision.md", "APPROVE\n\n## Why\nGood.\n")
        tdir = self.job.job_dir(job["id"])
        (tdir / "task.json").write_text(json.dumps({"members": [
            {"service": "other", "repo": str(other), "job": "002-y"},
            {"service": "service", "repo": str(self.repo), "job": job["id"]}]}))
        job["task"] = str(tdir)
        self.job.save(job)
        return job

    def test_every_service_must_be_approved_first(self):
        job = self.root(self.linked("review"))
        with self.assertRaises(self.job.Refused) as cm:
            self.quiet(self.job.cmd_merge, job)
        self.assertIn("not yet: other", str(cm.exception))

    def test_callees_merge_before_the_root(self):
        job = self.root(self.linked("approve", "APPROVE"))
        with self.assertRaises(self.job.Refused) as cm:
            self.quiet(self.job.cmd_merge, job)
        self.assertIn("merge other (002-y) first", str(cm.exception))
        self.assertFalse(self.called("pr", "merge"))

    def test_root_merges_once_the_others_are(self):
        job = self.root(self.linked("merged"))
        self.quiet(self.job.cmd_merge, job)
        self.assertEqual("merged", self.saved(job)["stage"])


class TaskNextTest(FactoryCase):
    def members(self, *stages):
        return [(f"s{i}", self.repo, {"id": f"00{i}-x", "stage": st}) for i, st in enumerate(stages)]

    def test_next_step(self):
        nxt = self.job.task_next
        self.assertEqual("blocked s1 needs-human", nxt(self.members("verify", "needs-human")))
        self.assertEqual("blocked s0 rejected", nxt(self.members("rejected", "merged")))
        self.assertEqual("done", nxt(self.members("merged", "merged")))
        self.assertEqual("verify", nxt(self.members("verify", "verify")))
        self.assertEqual("wait", nxt(self.members("merged", "review")))
        self.assertTrue(nxt(self.members("merged", "merging")).startswith("merge s1 "))


if __name__ == "__main__":
    unittest.main()
