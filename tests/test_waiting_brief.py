"""What waits on the user (`job waiting`), the daily brief (`job brief`, `software-factory brief`),
the aggregation over several repos (lib/fleet.py) and factory lessons seen in 3+ jobs that
become a software-factory issue (`job lessons issue`)."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from factory_harness import ROOT, FactoryCase, git

FLEET = ROOT / "lib/fleet.py"


def load_fleet():
    spec = importlib.util.spec_from_file_location("sf_fleet", FLEET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def lesson(n, text, kind="factory", status="accepted", sources=("001-a",), **extra):
    return {"id": f"L{n}", "kind": kind, "text": text, "status": status, "sources": list(sources),
            "added": "2026-01-01T00:00:00Z", **extra}


class WaitingTest(FactoryCase):

    def kinds(self):
        items = self.job.waiting_items()
        return {(i["kind"], i["job"]): i for i in items}

    def test_needs_human_shows_the_escalation_and_its_answers(self):
        job = self.new_job("001-thing", stage="needs-human", pr=7)
        self.write(job, "decision.md", "ESCALATE\nThe security review found a leaked header.\n")
        item = self.kinds()[("needs-human", "001-thing")]
        self.assertIn("leaked header", item["need"])
        self.assertTrue(item["recommend"].startswith("no:"))
        self.assertIn("job approve 001-thing", item["commands"]["yes"])
        self.assertIn("job feedback 001-thing", item["commands"]["no"])
        self.assertIn("job reject 001-thing", item["commands"]["reject"])

    def test_skipped_local_check_offers_reverify(self):
        job = self.new_job("002-skip", stage="needs-human", pr=7)
        self.write(job, "round-1/verify.md", f"VERIFY: SKIP\nCOMMIT: {self.head(job)}\nFAULT: environment\n"
                                             "NEEDS: identity >= abc1234\n\nbody\n")
        item = self.kinds()[("verify-skip", "002-skip")]
        self.assertIn("identity >= abc1234", item["need"])
        self.assertIn("job reverify 002-skip", item["commands"]["reverify"])
        self.assertNotIn(("needs-human", "002-skip"), self.kinds())

    def test_skip_while_still_in_verify(self):
        job = self.new_job("003-verify", stage="verify")
        self.write(job, "round-1/verify.md", "VERIFY: SKIP\nNEEDS: docker\n\nbody\n")
        self.write(job, "round-1/verify-attempt-1.md", "VERIFY: SKIP\nNEEDS: docker\n\nbody\n")
        item = self.kinds()[("verify-skip", "003-verify")]
        self.assertIn("1 of 3", item["need"])

    def test_needs_info_and_open_decide_questions(self):
        info = self.new_job("004-info", stage="needs-info")
        self.write(info, "intake.md", "DECISION: NEEDS-INFO\n\n## Questions\n1. Which status code?\n")
        spec = self.new_job("005-spec", stage="spec")
        spec["decided"] = {"1": "yes"}
        self.job.save(spec)
        self.write(spec, "spec.md", "# Spec\nDECIDE: p99 may be 300 ms?\n- DECIDE: drop the CSV export?\n")
        k = self.kinds()
        self.assertIn("Which status code?", k[("needs-info", "004-info")]["need"])
        self.assertIn("advance 004-info intake", k[("needs-info", "004-info")]["commands"]["answer"])
        decide = [i for i in self.job.waiting_items() if i["kind"] == "decide"]
        self.assertEqual(["drop the CSV export?"], [i["need"] for i in decide])
        self.assertTrue(decide[0]["commands"]["yes"].endswith("job decide 005-spec 2 yes"))

    def test_lessons_issues_and_retros(self):
        self.new_job("006-done", stage="merged")
        self.job.save_lessons([lesson(1, "[builder] A.", kind="service", status="proposed", sources=["a", "b"]),
                               lesson(2, "[factory] B.", sources=["a", "b", "c"]),
                               lesson(3, "[factory] C.", sources=["a", "b", "c"], status="done"),
                               lesson(4, "[factory] D.", sources=["a", "b", "c"], issue="https://x/1")])
        items = self.job.waiting_items()
        by_kind = {i["kind"]: i for i in items}
        self.assertIn("accept L1", by_kind["lessons"]["recommend"])
        self.assertEqual(["L2"], [i["need"].split()[2] for i in items if i["kind"] == "lesson-issue"])
        self.assertIn("006-done", by_kind["retro"]["need"])

    def test_cli_json_and_nothing_waits(self):
        _, out, _ = self.quiet(self.job.main, ["waiting"])
        self.assertIn("nothing waits on you", out)
        self.new_job("007-h", stage="needs-human", pr=7)
        _, out, _ = self.quiet(self.job.main, ["waiting", "--json"])
        self.assertEqual("needs-human", json.loads(out)[0]["kind"])


class LessonIssueTest(FactoryCase):

    def setUp(self):
        super().setUp()
        p = mock.patch.object(self.job, "CONFIG", {**self.job.CONFIG, "factory_repo": "op/software-factory"})
        p.start()
        self.addCleanup(p.stop)

    def retro(self, job_id, seen):
        job = self.new_job(job_id, stage="merged")
        self.write(job, "retro.md", f"RETRO: LESSONS\nJOB: {job_id}\nCOST: 2 rounds, 1 gate fails\n\n"
                                    "## What happened\n- The merge step escalated on a GitHub timeout.\n"
                                    "- Something else.\n\n## Lessons\n" + seen + "\n")
        return self.quiet(self.job.cmd_retro, self.job.load(job_id))[1]

    def test_third_job_proposes_an_issue_and_yes_records_it(self):
        out = self.retro("001-a", "- NEW factory: [factory] Retry the merge step on a GitHub timeout before escalating.")
        self.assertNotIn("ISSUE?", out)
        self.assertNotIn("ISSUE?", self.retro("002-b", "- SEEN L1"))
        out = self.retro("003-c", "- SEEN L1")
        self.assertIn("ISSUE? L1 seen in 3 jobs", out)

        _, shown, _ = self.quiet(self.job.main, ["lessons", "issue", "L1", "--dry-run"])
        self.assertIn("-R op/software-factory", shown)
        for jid in ("001-a", "002-b", "003-c"):
            self.assertIn(f"`{jid}`", shown)
        self.assertIn("escalated on a GitHub timeout", shown)  # the retro line that shows it
        self.assertIn("## Suggested change", shown)
        self.assertNotIn("created", self.gh())  # a dry run creates nothing

        _, out, _ = self.quiet(self.job.main, ["lessons", "issue", "L1"])
        created = self.gh()["created"]
        self.assertEqual("op/software-factory", created[0]["repo"])
        self.assertTrue(created[0]["title"].startswith("Retry the merge step"))
        saved = json.loads((self.repo / "factory/lessons.json").read_text())[0]
        self.assertEqual("https://github.test/factory/issues/90", saved["issue"])
        _, listing, _ = self.quiet(self.job.cmd_lessons, [])
        self.assertNotIn("ISSUE?", listing)  # proposed once only
        with self.assertRaises(SystemExit):
            self.quiet(self.job.main, ["lessons", "issue", "L1"])

    def test_service_lessons_never_become_issues(self):
        (self.repo / "factory").mkdir(exist_ok=True)
        self.job.save_lessons([lesson(1, "[builder] A.", kind="service", sources=["a", "b", "c"])])
        self.assertEqual([], self.job.issue_candidates(json.loads((self.repo / "factory/lessons.json").read_text())))
        with self.assertRaises(SystemExit):
            self.quiet(self.job.main, ["lessons", "issue", "L1"])


class BriefTest(FactoryCase):

    def brief(self, *args):
        _, out, _ = self.quiet(self.job.main, ["brief", *args])
        return json.loads(out)

    def test_sections(self):
        stuck = self.new_job("001-stuck", stage="build", pr=7)
        stuck["claim"] = {"owner": "dead", "at": "2026-01-01T00:00:00Z"}
        self.job.save(stuck)
        old = time.time() - 3 * 3600
        for p in [*self.job.job_dir("001-stuck").rglob("*"), Path(stuck["worktree"]),
                  self.repo / ".git/worktrees/001-stuck/index"]:
            os.utime(p, (old, old))
        left = self.new_job("002-left", stage="merged")
        left["ended"] = self.job.now()
        left["cost_usd"] = 4.5
        self.job.save(left)
        self.update_gh(pr_list=[
            {"number": 7, "title": "Red", "url": "u7", "headRefName": "factory/001-stuck", "mergeable": "MERGEABLE",
             "statusCheckRollup": [{"name": "ci", "conclusion": "FAILURE"}, {"name": "lint", "conclusion": "SUCCESS"}]},
            {"number": 8, "title": "Clash", "url": "u8", "headRefName": "x", "mergeable": "CONFLICTING",
             "statusCheckRollup": []},
            {"number": 9, "title": "Fine", "url": "u9", "headRefName": "y", "mergeable": "MERGEABLE",
             "statusCheckRollup": [{"name": "ci", "conclusion": "SUCCESS"}]}])
        b = self.brief()
        self.assertEqual(["001-stuck"], [s["job"] for s in b["stuck"]])
        self.assertIn("claim of session dead lapsed", b["stuck"][0]["why"])
        self.assertEqual([(7, ["ci"], False), (8, [], True)], [(p["number"], p["red"], p["conflict"]) for p in b["prs"]])
        self.assertEqual(["002-left"], [w["job"] for w in b["worktrees"]])
        self.assertIn("worktree remove", b["worktrees"][0]["command"])
        self.assertEqual("002-left", b["costs"][0]["job"])
        self.assertEqual(1, b["stats"]["merged"])
        self.assertIn("waiting", b)
        self.assertEqual([], b["lesson_issues"])

    def test_no_github(self):
        b = self.brief("--no-github")
        self.assertEqual(([], "skipped"), (b["prs"], b["pr_error"]))
        self.assertEqual(0, len(self.gh_calls()))


class FleetTest(unittest.TestCase):
    """software-factory waiting/brief across two sandbox repos."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.projects = self.tmp / "projects"
        self.conf = self.tmp / "conf"
        self.conf.mkdir()
        (self.conf / "config.env").write_text(f"PROJECTS_DIR={self.projects}\nDEV_REPO=development\n")
        self.alpha = self.make_repo(self.projects / "alpha")
        self.beta = self.make_repo(self.tmp / "elsewhere/beta")  # only known from attach's list
        (self.conf / "repos").write_text(f"{self.beta}\n")
        (self.projects / "not-a-service").mkdir()
        self.job_in(self.alpha, "001-a", "needs-human", decision="ESCALATE\nAlpha needs a human.\n")
        self.job_in(self.beta, "001-b", "needs-info")
        lessons = [lesson(1, "[factory] Beta lesson.", sources=["x", "y", "z"])]
        (self.beta / "factory/lessons.json").write_text(json.dumps(lessons))
        env = {"SF_CONF": str(self.conf), "SF_REPO_CACHE": str(self.tmp / "cache"), "XDG_CACHE_HOME": str(self.tmp / "xdg")}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        self.fleet = load_fleet()

    def make_repo(self, path):
        (path / "factory/bin").mkdir(parents=True)
        git(path.parent, "init", "-q", str(path))
        shutil.copy(ROOT / "kit/factory/config.json", path / "factory/config.json")
        (path / "factory/bin/job").write_text("#!/bin/sh\n")
        return path

    def job_in(self, repo, job_id, stage, decision=None):
        d = repo / "factory/jobs" / job_id
        d.mkdir(parents=True)
        (d / "job.json").write_text(json.dumps({
            "id": job_id, "issue": 1, "title": "T", "issue_url": "u", "pr": None, "pr_url": None,
            "branch": f"factory/{job_id}", "worktree": str(repo / ".worktrees" / job_id), "stage": stage,
            "round": 1, "round_limit": 3, "agents": {"reviewers": []}, "cost_usd": 1.0,
            "started": "2026-01-01T00:00:00Z", "ended": "2026-01-01T01:00:00Z", "claim": None}))
        if decision:
            (d / "decision.md").write_text(decision)

    def test_finds_both_repos(self):
        self.assertEqual([self.alpha, self.beta], self.fleet.find_repos())

    def test_waiting_aggregates(self):
        items, errors = self.fleet.waiting(self.fleet.find_repos())
        self.assertEqual([], errors)
        got = {(Path(i["repo"]).name, i["kind"]) for i in items}
        self.assertEqual({("alpha", "needs-human"), ("beta", "needs-info"), ("beta", "lesson-issue")}, got)
        alpha = next(i for i in items if i["kind"] == "needs-human")
        self.assertIn("Alpha needs a human", alpha["need"])
        self.assertTrue(alpha["commands"]["yes"].startswith("echo"))
        self.assertIn(f"{self.alpha}/factory/bin/job approve 001-a", alpha["commands"]["yes"])
        self.assertIn("software-factory attach", alpha["attach"])  # no .stamp: older factory/

    def test_brief_writes_json_and_page(self):
        out = self.tmp / "brief"
        res = subprocess.run([sys.executable, str(FLEET), "brief", "--no-github", "--out", str(out)],
                             capture_output=True, text=True, env=os.environ)
        self.assertEqual(0, res.returncode, res.stderr)
        b = json.loads((out / "latest.json").read_text())
        self.assertEqual(3, len(b["waiting"]))
        self.assertEqual(["Beta lesson."], [x["text"].split("] ")[1] for x in b["lesson_issues"]])
        self.assertEqual({"alpha", "beta"}, {s["service"] for s in b["stats"]})
        page = (out / "latest.html").read_text()
        for title in ("Waits on you", "Stuck jobs", "Pull requests", "Leftovers", "Trend per service",
                      "Most expensive jobs", "Factory lessons ready to become issues"):
            self.assertIn(title, page)
        self.assertIn("job lessons issue L1", page)
        self.assertTrue(any(f.name.startswith("brief-") for f in out.iterdir()))


if __name__ == "__main__":
    unittest.main()
