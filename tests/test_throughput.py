"""Issue #31: fewer rounds and less waiting. A FAIL blaming a Maven module leaves verify (#29),
an inline SHORTCUT counts, labels and the PR body go through REST (#30), D-numbers are reserved,
a moved base is merged before the gate, docs-only rounds don't use up the round limit, a
needs-human job asks at once, DECIDE questions come before the build, measured values are
recorded after the local check, and lessons the code now does are retired."""

import json
import time
import unittest
from pathlib import Path

from factory_harness import git
from test_job_next import NextCase, SPEC


def multi_module(repo, *mods):
    (repo / "pom.xml").write_text("<project><modules>" + "".join(f"<module>{m}</module>" for m in mods)
                                  + "</modules></project>\n")
    for m in mods:
        (repo / m).mkdir(exist_ok=True)
        (repo / m / "pom.xml").write_text("<project/>\n")


class FaultInAModuleTest(NextCase):
    def test_a_module_named_in_fault_is_the_service(self):
        multi_module(self.repo, "message-api", "dispatcher")
        self.assertTrue(self.job.fault_names("relay", self.repo, {"message-api"}))
        self.assertTrue(self.job.fault_names("relay", self.repo, {"message_api"}))
        self.assertTrue(self.job.fault_names("relay", self.repo, {"relay"}))
        self.assertFalse(self.job.fault_names("relay", self.repo, {"identity"}))

    def report(self, job, verdict, fault):
        runf = self.job.job_dir(job["id"]) / "verify-run.json"
        rpt = self.job.round_dir(job) / "verify-attempt-1.md"
        rpt.write_text(f"VERIFY: {verdict}\nFAULT: {fault}\n\n## Why\nbroken\n")
        runf.write_text(json.dumps({"report": str(rpt), "commits": {self.repo.name: self.head(job)}}))

    def stage_after(self, job):
        """The stage cmd_task_result sends the job to (the `job advance` it runs, captured)."""
        import subprocess
        from unittest import mock
        real = subprocess.run
        targets = []

        def fake(cmd, *a, **k):
            if len(cmd) >= 4 and cmd[1] == "advance":
                targets.append(cmd[3])
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return real(cmd, *a, **k)
        with mock.patch.object(self.job.subprocess, "run", side_effect=fake):
            _, out, err = self.quiet(lambda: self._result(job))
        return (targets[0] if targets else self.saved(job)["stage"]), out + err

    def _result(self, job):
        try:
            self.job.cmd_task_result(self.job.load(job["id"]))
        except SystemExit:
            pass
        finally:
            fh = self.job._locks.pop(job["id"], None)
            if fh:
                fh.close()

    def test_a_fail_blaming_a_module_goes_back_to_build(self):
        multi_module(self.repo, "message-api", "dispatcher")
        job = self.new_job(stage="verify", pr=7)
        self.report(job, "FAIL", "message-api")
        stage, out = self.stage_after(job)
        self.assertEqual("build", stage, out)

    def test_a_fail_blaming_nothing_of_the_task_goes_to_a_human(self):
        job = self.new_job(stage="verify", pr=7)
        self.report(job, "FAIL", "someone-else")
        stage, out = self.stage_after(job)
        self.assertEqual("needs-human", stage, out)


class InlineShortcutTest(NextCase):
    def test_a_shortcut_inside_the_trigger_sentence_is_the_specs_reason(self):
        spec = self.tmp / "spec.md"
        spec.write_text("# S\n\n## Acceptance criteria\n1. x\n\n## Local check\n### Scenarios\n"
                        "S1. [happy] it works → AC 1\n"
                        "  Trigger: seeded rows by hand, which is a SHORTCUT: `SHORTCUT: no endpoint creates them`\n")
        self.assertEqual("no endpoint creates them", self.job.scenarios(spec)["rows"][1]["shortcut"])


class RestNotPrEditTest(NextCase):
    def test_labels_and_body_never_use_gh_edit(self):
        job = self.new_job(stage="build", pr=7)
        self.quiet(self.job.label, "issue", 1, add="factory:needs-human", remove="factory,factory:x")
        self.quiet(self.job.pr_body, 7, "new body")
        calls = self.gh_calls()
        self.assertFalse(any(c[1:2] == ["edit"] for c in calls), calls)
        self.assertTrue(any("labels/factory%3Ax" in " ".join(c) for c in calls))
        self.assertEqual("new body", self.gh()["pr"]["body"])


class ReserveDecisionTest(NextCase):
    def test_parallel_jobs_get_different_decision_numbers(self):
        (self.repo / "docs").mkdir()
        (self.repo / "docs/decisions.md").write_text("# Decisions\n\n## D-041 a\n\n## D-042 b\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "decisions")
        git(self.repo, "push", "-q", "origin", self.base)
        a = self.new_job("001-a")
        b = self.new_job("002-b")
        _, out_a, _ = self.quiet(self.job.cmd_reserve, self.job.load(a["id"]), "decision")
        _, out_b, _ = self.quiet(self.job.cmd_reserve, self.job.load(b["id"]), "decision")
        _, again, _ = self.quiet(self.job.cmd_reserve, self.job.load(a["id"]), "decision")
        self.assertEqual(("D-043", "D-044", "D-043"), (out_a.strip(), out_b.strip(), again.strip()))


class SyncBeforeGateTest(NextCase):
    def test_a_moved_base_is_merged_before_the_gate(self):
        job = self.new_job(stage="gate")
        landed = self.land_on_base("other.txt")
        out = self.next()
        self.assertIn("gate 001-thing", " ".join(self.lines(out, "RUN")))
        wt = job["worktree"]
        self.assertEqual(0, __import__("subprocess").run(["git", "-C", wt, "merge-base", "--is-ancestor", landed, "HEAD"]).returncode)
        self.assertEqual(self.head(job), git(self.repo, "rev-parse", f"origin/{job['branch']}"), "pushed")

    def test_a_conflict_goes_to_the_builder_before_the_gate(self):
        job = self.new_job(stage="gate")
        self.land_on_base("001-thing.txt", "theirs\n")
        out = self.next()
        self.assertEqual([], self.lines(out, "RUN"))
        self.assertIn("conflicts with your branch in: 001-thing.txt", self.lines(out, "PROMPT")[0])
        self.assertEqual("", git(job["worktree"], "status", "--porcelain"), "the merge was undone")


class RoundLimitTest(NextCase):
    def review(self, job, text):
        self.write(job, f"round-{job['round']}/review-code.md", text)

    def test_changes_without_a_blocker_is_a_pass(self):
        job = self.new_job(stage="review", round_=1)
        self.review(job, "VERDICT: CHANGES\n\n## Findings\nNone.\n\n## Notes\n- NOTE: wording\n- no BLOCKER here\n")
        self.assertEqual("PASS", self.job.sync(self.job.load(job["id"]))["reviews"]["code"])

    def test_docs_only_blockers_at_the_limit_get_one_more_round(self):
        job = self.new_job(stage="review", round_=3)
        self.review(job, "VERDICT: CHANGES\n\n## Findings\n1. BLOCKER (docs): README.md:3 stale\n")
        out = self.next()
        self.assertEqual("build", self.saved(job)["stage"], out)

    def test_a_code_blocker_at_the_limit_goes_to_a_human_and_asks_at_once(self):
        job = self.new_job(stage="review", round_=3, pr=7)
        self.review(job, "VERDICT: CHANGES\n\n## Findings\n1. BLOCKER: A.java:3 null\n")
        out = self.next()
        self.assertEqual("needs-human", self.saved(job)["stage"], out)
        self.assertTrue(self.lines(out, "ASK"), out)
        self.assertIn("job approve 001-thing", self.lines(out, "YES")[0])
        self.assertIn("job feedback 001-thing", self.lines(out, "NO")[0])

    def test_a_light_round_does_not_count(self):
        job = self.new_job(stage="gate", round_=3)
        self.write(job, "round-2/checks.md", "GATE: PASS\nCOMMIT: x\nCHECKS: y\nLIGHT FROM round-1 (abc)\n\n")
        self.assertFalse(self.job.last_round(self.job.load(job["id"])))


class DecideTest(NextCase):
    def test_decide_questions_come_before_the_build(self):
        job = self.new_job(stage="spec", round_=0)
        self.write(job, "spec.md", SPEC.replace("## Other services", "DECIDE: lag may keep growing at 1000 req/s; merge anyway?\n\n## Other services"))
        out = self.next()
        self.assertEqual("spec", self.saved(job)["stage"])
        self.assertIn("lag may keep growing", self.lines(out, "ASK")[0])
        self.assertIn("job decide 001-thing 1 yes", self.lines(out, "YES")[0])
        self.quiet(self.job.cmd_decide, self.job.load(job["id"]), "1", "yes")
        self.job._locks.pop(job["id"]).close()
        self.next()
        self.assertEqual("build", self.saved(job)["stage"])
        self.assertIn("Answer from @op: yes", (self.job.job_dir(job["id"]) / "decisions-human.md").read_text())


class DecideNoTest(NextCase):
    def test_no_sends_the_job_to_a_human(self):
        job = self.new_job(stage="spec", round_=0)
        self.write(job, "spec.md", SPEC.replace("## Other services", "DECIDE: relax the lag criterion?\n\n## Other services"))
        self.quiet(self.job.cmd_decide, self.job.load(job["id"]), "1", "no")
        self.assertEqual("needs-human", self.saved(job)["stage"])


class ResultsAfterVerifyTest(NextCase):
    def test_measured_values_are_recorded_after_the_local_check(self):
        job = self.new_job(stage="approve", pr=7)
        self.write(job, "spec.md", SPEC + "\nRESULTS: docs/learnings.md\n")
        self.write(job, "round-1/checks.md", f"GATE: PASS\nCOMMIT: {self.head(job)}\nCHECKS: x\n\n")
        out = self.next()
        self.assertIn("Copy the measured values", self.lines(out, "PROMPT")[0])
        self.assertEqual([], self.lines(out, "SPAWN"))
        (Path(job["worktree"]) / "docs").mkdir()
        (Path(job["worktree"]) / "docs/learnings.md").write_text("42 ms\n")
        git(job["worktree"], "add", ".")
        git(job["worktree"], "commit", "-qm", "results")
        out = self.next()
        self.assertIn("gate 001-thing", self.lines(out, "RUN")[0])
        self.write(job, "round-1/checks.md", f"GATE: PASS\nCOMMIT: {self.head(job)}\nCHECKS: x\n\n")
        out = self.next()
        self.assertIn("sf-approver", " ".join(self.lines(out, "SPAWN")))


class LessonsDoneTest(NextCase):
    def test_done_retires_a_lesson(self):
        (self.repo / "factory").mkdir(exist_ok=True)
        self.job.LESSONS.write_text(json.dumps([{"id": "L7", "kind": "factory", "text": "gate env",
                                                 "status": "accepted", "sources": ["001"], "added": "x"}]))
        self.quiet(self.job.cmd_lessons, ["done", "L7", "#31"])
        x = json.loads(self.job.LESSONS.read_text())[0]
        self.assertEqual(("done", "#31"), (x["status"], x["fixed_by"]))


if __name__ == "__main__":
    unittest.main()
