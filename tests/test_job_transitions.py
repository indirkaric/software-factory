"""factory/bin/job state machine: every legal move checks the files that justify it, and
illegal moves are refused. Driven in the sandbox of factory_harness (real git, fake gh).

Run: python3 -m unittest discover -s tests
"""

import unittest
from pathlib import Path

from factory_harness import FactoryCase, git


class IllegalMovesTest(FactoryCase):
    def test_skipping_a_stage_is_refused(self):
        job = self.new_job(stage="intake", round_=0, commit=False)
        self.assertIn("intake → build is not a legal transition", self.refused(job, "build"))

    def test_needs_human_to_build_points_to_feedback(self):
        job = self.new_job(stage="needs-human")
        self.assertIn("use `job feedback`", self.refused(job, "build"))

    def test_terminal_jobs_never_move(self):
        for stage in ("merged", "rejected"):
            with self.subTest(stage=stage):
                job = self.new_job(job_id=f"00{1 + (stage == 'rejected')}-{stage}", stage=stage)
                for target in ("build", "merged", "needs-human"):
                    self.assertIn("not a legal transition", self.refused(job, target))
                self.assertIn("not a legal transition", self.refused(job, "rejected", how="reject"))

    def test_special_moves_only_from_their_stages(self):
        job = self.new_job(stage="intake", round_=0)
        self.assertIn("not a legal transition", self.refused(job, "build", how="feedback"))
        self.assertIn("not a legal transition", self.refused(job, "merging", how="approve"))
        self.assertIn("not a legal transition", self.refused(job, "build", how="conflict"))


class MergedTest(FactoryCase):
    def test_any_unfinished_job_follows_its_merged_pr(self):
        job = self.new_job(stage="review", pr=7)
        self.assertIn("the PR isn't merged", self.refused(job, "merged"))
        self.update_gh(pr={"state": "MERGED"})
        job = self.advance(job, "merged")
        self.assertEqual("merged", job["stage"])
        self.assertIsNotNone(job["ended"])
        self.assertFalse(Path(job["worktree"]).exists(), "a finished job's worktree goes")
        self.assertNotIn(job["branch"], git(self.repo, "branch", "--list", job["branch"]))

    def test_without_a_pr_it_cannot_be_merged(self):
        job = self.new_job(stage="build")
        self.refused(job, "merged")


class IntakeTest(FactoryCase):
    def intake(self, decision, risk="low"):
        job = self.new_job(stage="intake", round_=0, pushed=False, commit=False)
        git(self.repo, "worktree", "remove", "--force", job["worktree"])
        git(self.repo, "branch", "-D", job["branch"])
        self.write(job, "intake.md", f"DECISION: {decision}\nRISK: {risk}\nSURFACES: api\n\n## Scope\nDo it.\n")
        return job

    def test_accept_needs_the_matching_decision_and_routing(self):
        job = self.intake("NEEDS-INFO")
        self.assertIn("DECISION: NEEDS-INFO, not ACCEPT", self.refused(job, "spec"))

    def test_accept_without_routing_is_refused(self):
        job = self.intake("ACCEPT")
        job["agents"] = None
        self.assertIn("route the job first", self.refused(job, "spec"))

    def test_accept_creates_the_worktree_from_the_base(self):
        job = self.intake("ACCEPT")
        job = self.advance(job, "spec")
        self.assertEqual("spec", job["stage"])
        self.assertEqual(git(self.repo, "rev-parse", f"origin/{self.base}"), self.head(job))
        self.assertTrue(self.called("issue", "comment", "1"))

    def test_needs_info_labels_the_issue(self):
        job = self.advance(self.intake("NEEDS-INFO"), "needs-info")
        self.assertEqual("needs-info", job["stage"])
        self.assertTrue(any(c[:3] == ["api", "-X", "POST"] and c[3].endswith("/issues/1/labels")
                            and "labels[]=factory:needs-info" in c for c in self.gh_calls()))


class BuildToGateTest(FactoryCase):
    def test_build_md_must_say_ready(self):
        job = self.new_job()
        self.write(job, "build.md", "STATUS: BLOCKED\n")
        self.assertIn("not STATUS: READY", self.refused(job, "gate"))

    def test_uncommitted_changes_are_refused(self):
        job = self.new_job()
        self.write(job, "build.md", "STATUS: READY\n")
        Path(job["worktree"], "dirty.txt").write_text("x\n")
        self.assertIn("uncommitted changes", self.refused(job, "gate"))

    def test_no_commits_on_top_of_the_base_is_refused(self):
        job = self.new_job(commit=False)
        self.write(job, "build.md", "STATUS: READY\n")
        self.assertIn("has no commits on top of", self.refused(job, "gate"))

    def test_unpushed_branch_is_refused(self):
        job = self.new_job(pushed=False)
        self.write(job, "build.md", "STATUS: READY\n")
        self.assertIn("isn't pushed", self.refused(job, "gate"))

    def test_ready_opens_a_draft_pr(self):
        job = self.new_job()
        self.write(job, "build.md", "STATUS: READY\n\n## Summary\nDid it.\n")
        job = self.advance(job, "gate")
        self.assertEqual(("gate", 7), (job["stage"], job["pr"]))
        create = next(c for c in self.gh_calls() if c[:2] == ["pr", "create"])
        self.assertIn("--draft", create)
        self.assertIn("Closes #1", create[create.index("--body") + 1])


class GateTest(FactoryCase):
    def checks(self, job, verdict, commit=None):
        self.write(job, f"round-{job['round']}/checks.md", f"GATE: {verdict}\nCOMMIT: {commit or self.head(job)}\n")

    def test_checks_for_another_commit_are_refused(self):
        job = self.new_job(stage="gate", pr=7)
        self.checks(job, "PASS", commit="0" * 40)
        self.assertIn("another commit", self.refused(job, "review"))

    def test_pass_goes_to_review_with_pending_reviews(self):
        job = self.new_job(stage="gate", pr=7)
        self.checks(job, "PASS")
        job = self.advance(job, "review")
        self.assertEqual({"code": "pending"}, job["reviews"])
        self.assertEqual(self.head(job), job["shas"]["1"]["gate"])

    def test_fail_goes_back_to_build_in_a_new_round(self):
        job = self.new_job(stage="gate", pr=7)
        self.checks(job, "FAIL")
        self.assertIn("the gate didn't pass", self.refused(job, "review"))
        job = self.advance(job, "build")
        self.assertEqual(("build", 2), (job["stage"], job["round"]))

    def test_fail_in_the_last_round_escalates(self):
        job = self.new_job(stage="gate", pr=7, round_=3)
        self.checks(job, "FAIL")
        self.assertIn("go to needs-human", self.refused(job, "build"))
        job = self.advance(job, "needs-human")
        self.assertEqual("needs-human", job["stage"])
        self.assertEqual("ESCALATE", (self.job.job_dir(job["id"]) / "decision.md").read_text().split("\n")[0])
        self.assertTrue(self.called("pr", "ready", "7"))


class ReviewTest(FactoryCase):
    def review(self, verdict, **kw):
        job = self.new_job(stage="review", pr=7, **kw)
        self.write(job, f"round-{job['round']}/review-code.md", f"VERDICT: {verdict}\n")
        return job

    def test_missing_review_is_refused(self):
        job = self.new_job(stage="review", pr=7)
        self.assertIn("missing reviews from: code", self.refused(job, "verify"))

    def test_changes_go_back_to_build(self):
        job = self.review("CHANGES")
        self.assertIn("reviews want CHANGES: code", self.refused(job, "verify"))
        job = self.advance(job, "build")
        self.assertEqual(("build", 2), (job["stage"], job["round"]))

    def test_pass_goes_to_verify(self):
        job = self.review("PASS")
        self.assertIn("every review passed", self.refused(job, "build"))
        self.assertEqual("verify", self.advance(job, "verify")["stage"])

    def test_invalid_verdict_line_is_refused(self):
        job = self.review("MAYBE")
        self.assertIn("isn't a verdict", self.refused(job, "verify"))


class VerifyTest(FactoryCase):
    def verify(self, verdict, proof=True, fault="code"):
        job = self.new_job(stage="verify", pr=7)
        self.write(job, "round-1/verify.md", f"VERIFY: {verdict}\nCOMMIT: {self.head(job)}\nFAULT: {fault}\n\n"
                   + ("## Proof\nGET /x → 200\n" if proof else ""))
        return job

    def test_pass_needs_proof(self):
        self.assertIn("no `## Proof`", self.refused(self.verify("PASS", proof=False), "approve"))

    def test_pass_goes_to_approve_and_posts_the_proof(self):
        job = self.advance(self.verify("PASS"), "approve")
        self.assertEqual("approve", job["stage"])
        self.assertTrue(self.called("pr", "comment", "7"))
        self.assertIn("down", self.scripts())

    def test_environment_fault_stays_in_verify(self):
        self.assertIn("blames the environment", self.refused(self.verify("FAIL", fault="environment"), "build"))

    def test_fail_goes_back_to_build(self):
        job = self.advance(self.verify("FAIL"), "build")
        self.assertEqual(("build", 2), (job["stage"], job["round"]))


class ApproveTest(FactoryCase):
    def test_decision_must_match_the_move(self):
        job = self.new_job(stage="approve", pr=7)
        self.write(job, "decision.md", "ESCALATE\n\n## Why\nRisky.\n")
        self.assertIn("not APPROVE", self.refused(job, "merging"))
        job = self.advance(job, "needs-human")
        self.assertEqual("needs-human", job["stage"])

    def test_approve_goes_to_merging(self):
        job = self.new_job(stage="approve", pr=7)
        self.write(job, "decision.md", "APPROVE\n\n## Why\nGood.\n")
        self.assertEqual("merging", self.advance(job, "merging")["stage"])


class RejectAndFeedbackTest(FactoryCase):
    def test_reject_needs_rejection_md_and_closes_the_pr(self):
        job = self.new_job(stage="review", pr=7)
        self.assertIn("use `job reject`", self.refused(job, "rejected", how="reject"))
        self.write(job, "rejection.md", "REJECTED\n\nNot wanted.\n")
        job = self.advance(job, "rejected", how="reject")
        self.assertEqual("rejected", job["stage"])
        self.assertEqual("CLOSED", self.gh()["pr"]["state"])
        self.assertFalse(Path(job["worktree"]).exists())

    def test_feedback_opens_new_rounds(self):
        job = self.new_job(stage="needs-human", pr=7, round_=3)
        _, out, _ = self.quiet(self.job.cmd_feedback, job, "Use PATCH, not PUT.")
        job = self.saved(job)
        self.assertEqual(("build", 4), (job["stage"], job["round"]))
        self.assertEqual(3 + self.job.CONFIG["max_rounds"], job["round_limit"])
        self.assertIn("Use PATCH", (self.job.job_dir(job["id"]) / "feedback-1.md").read_text())

    def test_feedback_in_build_keeps_the_round(self):
        job = self.new_job(stage="build")
        self.quiet(self.job.cmd_feedback, job, "Also log it.")
        self.assertEqual(("build", 1), (self.saved(job)["stage"], self.saved(job)["round"]))


if __name__ == "__main__":
    unittest.main()
