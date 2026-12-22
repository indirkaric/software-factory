"""`job next`: the script, not the orchestrator, walks a job through the pipeline."""

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from factory_harness import FactoryCase, ROOT, git

sys.path.insert(0, str(ROOT / "kit/factory/bin"))
import services  # noqa: E402


class NextCase(FactoryCase):
    def next(self, job_id="001-thing", owner="s1"):
        _, out, err = self.quiet(self.job.cmd_next, self.job.load(job_id), owner)
        fh = self.job._locks.pop(job_id, None)
        if fh:
            fh.close()
        return out

    def lines(self, out, kind):
        return [l[len(kind) + 1:] for l in out.splitlines() if l.startswith(kind + " ")]

    def later(self, path):
        """Mark a file as written after the last dispatch."""
        t = time.time() + 2
        os.utime(path, (t, t))


class IntakeToBuild(NextCase):
    def test_walks_from_intake_to_the_builder(self):
        job = self.new_job(stage="intake", round_=0)
        out = self.next()
        self.assertEqual(self.lines(out, "SPAWN"), ["sf-intake"])
        self.assertIn("Job folder: ", self.lines(out, "PROMPT")[0])

        self.later(self.write(job, "intake.md", "DECISION: ACCEPT\nRISK: low\nSURFACES: none\n\n## Not built here\nnone\n"))
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "spec")
        self.assertEqual(self.lines(out, "SPAWN"), ["sf-spec-writer model=sonnet"])
        self.assertEqual(self.saved(job)["agents"]["reviewers"], {"code": "haiku"})

        self.write(job, "spec.md", "# Spec\n\n## Other services\nnone\n")
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "build")
        self.assertEqual(self.lines(out, "BUILDER"), ["builder-001-thing model=sonnet"])  # low risk
        self.assertTrue(self.lines(out, "PROMPT")[0].endswith("Build round 1."))

    def test_another_sessions_job_is_busy(self):
        self.new_job(stage="intake", round_=0)
        self.next(owner="s1")
        self.assertIn("BUSY", self.next(owner="s2"))

    def test_spec_needing_an_unapproved_service_asks_once(self):
        job = self.new_job(stage="spec", round_=0)
        self.write(job, "spec.md", "# Spec\n\n## Other services\n- billing: GET /invoices/{id}\n")
        with mock.patch.dict(self.job.CONFIG, {"auto_link": "ask"}), \
                mock.patch.object(services, "locate", return_value=self.tmp):
            out = self.next()
        self.assertIn("billing", self.lines(out, "ASK")[0])
        self.assertTrue(self.lines(out, "YES")[0].endswith("link-ok 001-thing billing"))
        self.assertEqual(self.saved(job)["stage"], "spec")


class BuildToVerify(NextCase):
    def test_ready_build_runs_the_gate_then_reviews_then_verify(self):
        job = self.new_job(stage="build", round_=1)
        out = self.next()
        self.assertEqual(self.lines(out, "BUILDER"), ["builder-001-thing"])
        self.later(self.write(job, "build.md", "STATUS: READY\n\n## Summary\nDone.\n"))
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "gate")
        self.assertTrue(self.lines(out, "RUN")[0].endswith("gate 001-thing"))

        self.write(job, "round-1/checks.md", f"GATE: PASS\nCOMMIT: {self.head(job)}\n")
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "review")
        self.assertEqual(self.lines(out, "SPAWN"), ["sf-reviewer-code"])

        self.write(job, "round-1/review-code.md", "VERDICT: PASS\n")
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "verify")
        self.assertEqual(self.lines(out, "SPAWN"), ["sf-verifier"])

    def test_stale_build_md_is_not_taken_as_this_rounds_answer(self):
        job = self.new_job(stage="build", round_=2)
        self.write(job, "build.md", "STATUS: READY\n")  # from round 1
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "build")
        self.assertEqual(len(self.lines(out, "BUILDER")), 1)

    def test_a_builder_that_never_writes_build_md_goes_to_a_human(self):
        job = self.new_job(stage="build", round_=1)
        for _ in range(3):
            out = self.next()
            self.assertEqual(len(self.lines(out, "BUILDER")), 1)
        self.assertIn("resuming", self.lines(out, "PROMPT")[0])
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "needs-human")
        self.assertIn("DONE", out)

    def test_review_changes_send_the_builder_the_reviews(self):
        job = self.new_job(stage="review", round_=1)
        job["reviews"] = {"code": "pending"}
        self.job.save(job)
        self.write(job, "round-1/review-code.md", "VERDICT: CHANGES\n")
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "build")
        self.assertIn("Round 1 reviews are in round-1/", self.lines(out, "PROMPT")[0])

    def test_gate_failure_goes_back_to_the_builder(self):
        job = self.new_job(stage="gate", round_=1)
        self.write(job, "round-1/checks.md", f"GATE: FAIL\nCOMMIT: {self.head(job)}\n")
        out = self.next()
        self.assertEqual(self.saved(job)["round"], 2)
        self.assertIn("The gate failed", self.lines(out, "PROMPT")[0])


class VerifyAndTasks(NextCase):
    def test_risk_never_turns_the_local_check_off(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        job["intake"] = {"risk": "low", "surfaces": []}
        cfg = {**self.job.CONFIG, "verify": {"mode": "full", "mode_by_risk": {"low": "off"}}}
        with mock.patch.object(self.job, "CONFIG", cfg):
            self.assertEqual(self.job.verify_mode(job), "full")

    def test_off_without_a_reason_is_still_full(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        cfg = {**self.job.CONFIG, "verify": {"mode": "off"}}
        with mock.patch.object(self.job, "CONFIG", cfg):
            self.assertEqual(self.job.verify_mode(job), "full")

    def test_off_with_a_reason_goes_to_the_approver_and_warns(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        job["intake"] = {"risk": "high", "surfaces": []}
        self.job.save(job)
        self.write(job, "intake.md", "DECISION: ACCEPT\nRISK: high\nSURFACES: none\n\nok\n")
        cfg = {**self.job.CONFIG, "verify": {"mode": "off", "off_reason": "a CLI tool, nothing to serve"}}
        with mock.patch.object(self.job, "CONFIG", cfg):
            out = self.next()
        self.assertEqual(self.saved(job)["stage"], "approve")
        self.assertEqual(self.lines(out, "SPAWN"), ["sf-approver"])
        self.assertIn("WARNING, no local check", " ".join(self.lines(out, "TELL")))
        verify = (self.job.round_dir(job) / "verify.md").read_text()
        self.assertTrue(verify.startswith("VERIFY: OFF"))
        self.assertIn("a CLI tool, nothing to serve", verify)

    def test_verify_off_never_applies_to_a_task_across_services(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        cfg = {**self.job.CONFIG, "verify": {"mode": "off", "off_reason": "x"}}
        with mock.patch.object(self.job, "CONFIG", cfg), \
                mock.patch.object(self.job, "task_root", return_value=(self.repo, job["id"])):
            self.assertEqual(self.job.verify_mode(job), "full")

    def depends_on_open_issue(self, open_=True):
        issue = {**self.gh()["issue"], "body": "Depends on: #5"}
        self.update_gh(issue=issue, issues={"5": {"number": 5, "state": "OPEN" if open_ else "CLOSED"}})

    def test_a_dependency_added_after_the_start_holds_the_local_check(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        self.depends_on_open_issue()
        out = self.next()
        self.assertEqual(self.saved(job)["stage"], "verify")
        self.assertEqual(self.lines(out, "SPAWN"), [])
        self.assertIn("depends on #5 (still open)", " ".join(self.lines(out, "WAIT")))

    def test_a_dependency_holds_the_check_even_when_it_is_off(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        self.depends_on_open_issue()
        cfg = {**self.job.CONFIG, "verify": {"mode": "off", "off_reason": "x"}}
        with mock.patch.object(self.job, "CONFIG", cfg):
            out = self.next()
        self.assertEqual(self.saved(job)["stage"], "verify")
        self.assertIn("the local check runs once it is closed", " ".join(self.lines(out, "WAIT")))

    def test_a_closed_dependency_lets_the_check_run(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        self.depends_on_open_issue(open_=False)
        cfg = {**self.job.CONFIG, "verify": {"mode": "off", "off_reason": "x"}}
        with mock.patch.object(self.job, "CONFIG", cfg):
            out = self.next()
        self.assertEqual(self.saved(job)["stage"], "approve")
        self.assertNotIn("depends on", " ".join(self.lines(out, "WAIT")))

    def test_an_open_dependency_holds_the_merge_of_an_approved_job(self):
        job = self.new_job(stage="approve", round_=1, pr=7)
        job["approved"] = self.head(job)
        self.job.save(job)
        self.depends_on_open_issue()
        out = self.next()
        self.assertEqual(self.lines(out, "RUN"), [])
        self.assertIn("it merges once it is closed", " ".join(self.lines(out, "WAIT")))

    def test_a_python_service_is_checked_too(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        with mock.patch.object(self.job.services, "language", return_value="python"):
            self.assertEqual(self.job.verify_mode(job), "full")

    def test_a_task_with_a_java_service_is_checked_in_full(self):
        job = self.new_job(stage="verify", round_=1, pr=7)
        members = [("pricing", self.tmp / "pricing", job), ("billing", self.tmp / "billing", job)]
        with mock.patch.object(self.job, "task_members", return_value=members), \
                mock.patch.object(self.job, "task_root", return_value=(self.repo, job["id"])), \
                mock.patch.object(self.job.services, "language", side_effect=["python", "java"]):
            self.assertEqual(self.job.verify_mode(job), "full")

    def test_a_found_service_is_linked_without_asking(self):
        job = self.new_job(stage="spec", round_=0)
        self.write(job, "spec.md", "# Spec\n\n## Other services\n- billing: GET /invoices/{id}\n")
        other = self.tmp / "billing"
        other.mkdir()
        linked = []

        def link(j, svc, what):
            linked.append((svc, what))
            j["task"] = str(self.job.job_dir(j["id"]))
            tdir = self.job.job_dir(j["id"])
            (tdir / "task.json").write_text(__import__("json").dumps({"members": [
                {"service": "billing", "repo": str(other), "job": "001-x"},
                {"service": "service", "repo": str(self.repo), "job": j["id"]}]}))
            return other, "001-x", "missing"
        with mock.patch.object(services, "locate", return_value=other), \
                mock.patch.object(self.job, "cmd_link", side_effect=link), \
                mock.patch.object(self.job, "task_members", side_effect=lambda j: (
                    [("billing", other, {"stage": "spec"})] if linked else []) + [("service", self.repo, j)]):
            out = self.next()
        self.assertEqual(linked, [("billing", "billing: GET /invoices/{id}")])
        self.assertEqual(self.lines(out, "ALSO"), [f"{other}/factory/bin/job next 001-x s1"])
        self.assertEqual(self.lines(out, "CONTEXT"), [str(other)])
        self.assertEqual(self.lines(out, "ASK"), [])

    def test_a_linked_job_in_verify_hands_over_to_the_root(self):
        job = self.new_job(stage="verify", round_=1)
        with mock.patch.object(self.job, "task_root", return_value=(self.tmp / "root", "009-root")):
            out = self.next()
        self.assertIn("runs from its root", out)
        self.assertEqual(self.lines(out, "ALSO"), [f"{self.tmp / 'root'}/factory/bin/job next 009-root s1"])


class Cli(NextCase):
    def test_the_installed_script_runs_job_next(self):
        import shutil
        import subprocess
        dest = self.repo / "factory"
        shutil.copytree(ROOT / "kit/factory/bin", dest / "bin", dirs_exist_ok=True)
        shutil.copy(ROOT / "kit/factory/config.json", dest / "config.json")
        self.new_job(stage="intake", round_=0)
        res = subprocess.run([str(dest / "bin/job"), "next", "001-thing", "s1"], cwd=self.repo,
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("SPAWN sf-intake", res.stdout)
        res = subprocess.run([str(dest / "bin/job"), "where", "nope"], cwd=self.repo, capture_output=True,
                             text=True, env={**os.environ, "SF_REPO_CACHE": str(self.tmp / "cache")})
        self.assertEqual(res.returncode, 1)


class Queue(NextCase):
    def issues(self, *items):
        self.update_gh(issues=list(items))

    def test_depends_on_another_repo_waits(self):
        fake = self.tmp / "bin/gh"
        fake.write_text(fake.read_text().replace(
            'elif kind == "issue" and verb == "view":',
            'elif kind == "issue" and verb == "list":\n    out(state.get("issues", []))\n'
            'elif kind == "issue" and verb == "view" and "-R" in args:\n    out({"state": "OPEN"})\n'
            'elif kind == "issue" and verb == "view":'))
        self.issues({"number": 1, "title": "A", "body": "Depends on: acme/identity#4"},
                    {"number": 2, "title": "B", "body": "After: #1"},
                    {"number": 3, "title": "C", "body": ""})
        _, out, _ = self.quiet(self.job.cmd_queue, "s1")
        rows = [l.split("\t") for l in out.splitlines()]
        self.assertEqual([r[:2] for r in rows if r[0] == "wait"], [["wait", "1"], ["wait", "2"]])
        self.assertIn(["new", "3"], [r[:2] for r in rows])


class Services(unittest.TestCase):
    def test_config_path_and_github_values(self):
        repo = Path("/tmp/x/service")
        cfg = {"services": {"a": "/opt/a", "b": "acme/b", "c": "https://github.com/acme/c.git", "d": "../d"}}
        self.assertEqual(services.where("a", repo, cfg), ("path", Path("/opt/a")))
        self.assertEqual(services.where("b", repo, cfg), ("github", "acme/b"))
        self.assertEqual(services.where("c", repo, cfg), ("github", "acme/c"))
        self.assertEqual(services.where("d", repo, cfg), ("path", Path("/tmp/x/d")))
        self.assertEqual(services.where("e", repo, {"github_owner": "acme"}), ("github", "acme/e"))
        self.assertIsNone(services.where("../etc", repo, cfg))


if __name__ == "__main__":
    unittest.main()
