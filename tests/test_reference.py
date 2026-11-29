"""Reference project: spec.md paths, a `Reference:` in the issue (untrusted), the build block,
and the agents' ref-hook (read-only access while the job runs).

Run: python3 -m unittest discover -s tests
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
JOB = ROOT / "kit/factory/bin/job"
HOOK = ROOT / "kit/hooks/ref-hook"


def load(path, name):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        self.job = load(JOB, "sf_job_ref")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.projects = self.tmp / "projects"
        self.repo = self.projects / "service"
        self.ref = self.projects / "legacy"
        (self.ref / ".git").mkdir(parents=True)
        (self.ref / "src").mkdir()
        (self.ref / "src/Flow.java").write_text("class Flow {}\n")
        (self.ref / "src/Rules.java").write_text("class Rules {}\n")
        (self.repo / "factory/jobs/001-x").mkdir(parents=True)
        self.conf = self.tmp / "conf"
        for name, value in [("REPO", self.repo), ("JOBS", self.repo / "factory/jobs"),
                            ("REF_GRANTS", self.conf / "reference-grants.json")]:
            p = mock.patch.object(self.job, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(self.job, "operator", return_value="op")
        p.start()
        self.addCleanup(p.stop)

    def spec(self, text):
        (self.repo / "factory/jobs/001-x/spec.md").write_text(text)
        return {"id": "001-x", "reference": str(self.ref), "stage": "spec"}

    # ---- spec.md → reference/ ----------------------------------------------

    def test_path_followed_by_colon_or_comma_is_copied(self):
        job = self.spec(f"- reference {self.ref}/src/Flow.java: the flow\n"
                        f"- reference `{self.ref}/src/Rules.java`, (rules) — checks\n")
        with contextlib.redirect_stderr(io.StringIO()):
            copied, problems = self.job.copy_reference(job)
        self.assertEqual(["src/Flow.java", "src/Rules.java"], copied)
        self.assertEqual([], problems)
        self.assertTrue((self.repo / "factory/jobs/001-x/reference/src/Flow.java").is_file())

    def test_outside_or_missing_file_is_a_problem(self):
        job = self.spec(f"reference {self.ref}/src/Nope.java (flow) — x\nreference /etc/passwd (shape)\n")
        with contextlib.redirect_stderr(io.StringIO()):
            copied, problems = self.job.copy_reference(job)
        self.assertEqual([], copied)
        self.assertEqual(2, len(problems))

    # ---- Reference in the issue --------------------------------------------

    def issue(self, body, comments=()):
        return {"body": body, "author": {"login": "author"},
                "comments": [{"author": {"login": who}, "body": text} for who, text in comments]}

    def test_issue_forms_and_trusted_comments(self):
        trusted = {"author", "op"}
        self.assertEqual("/a/b", self.job.issue_reference(self.issue("Reference: `/a/b`\n"), trusted))
        self.assertEqual("/a/c", self.job.issue_reference(
            self.issue("Koristi referentni projekat /a/c za ovo."), trusted))
        self.assertEqual("/a/d", self.job.issue_reference(
            self.issue("- **Reference:** /a/d\n", [("stranger", "Reference: /evil")]), trusted))
        self.assertEqual("/a/e", self.job.issue_reference(
            self.issue("Reference: /a/d", [("author", "Use the reference project /a/e.")]), trusted))
        self.assertIsNone(self.job.issue_reference(self.issue("The reference is broken"), trusted))

    def test_untrusted_path_checks(self):
        check = self.job.untrusted_reference
        self.assertEqual((str(self.ref), None), check(str(self.ref)))
        self.assertIsNotNone(check("/etc")[1])
        self.assertIsNotNone(check(str(self.projects / "service/../legacy"))[1])
        self.assertIsNotNone(check(str(self.repo))[1])
        self.assertIsNotNone(check(str(self.projects))[1])
        self.assertIsNotNone(check("legacy")[1])
        self.assertIsNotNone(check(str(self.ref) + ";rm")[1])
        (self.projects / "plain").mkdir()
        self.assertIsNotNone(check(str(self.projects / "plain"))[1], "not a git project")
        (self.projects / "link").symlink_to("/etc")
        self.assertIsNotNone(check(str(self.projects / "link"))[1], "symlink out of the roots")

    def test_operator_choice_wins_over_the_issue(self):
        issue = self.issue(f"Reference: {self.ref}")
        job = {"id": "001-x", "reference": None, "reference_source": "operator"}
        self.job.apply_issue_reference(job, issue)
        self.assertIsNone(job["reference"])
        job = {"id": "001-x", "reference": "/x", "reference_source": "config"}
        self.job.apply_issue_reference(job, issue)
        self.assertEqual((str(self.ref), "issue"), (job["reference"], job["reference_source"]))

    def test_refused_issue_path_leaves_a_note(self):
        job = {"id": "001-x", "reference": None}
        with contextlib.redirect_stderr(io.StringIO()):
            note = self.job.apply_issue_reference(job, self.issue("Reference: /etc"))
        self.assertIsNone(job["reference"])
        self.assertIn("ignored", note)

    # ---- grants + hook -----------------------------------------------------

    def hook(self, tool, args):
        res = subprocess.run(["python3", str(HOOK)], input=json.dumps({"tool_name": tool, "tool_input": args}),
                             capture_output=True, text=True, env={**os.environ, "SF_CONF": str(self.conf)})
        self.assertEqual(0, res.returncode, res.stderr)
        return json.loads(res.stdout)["hookSpecificOutput"] if res.stdout.strip() else None

    def test_hook_allows_reads_refuses_changes_while_the_job_runs(self):
        job = {"id": "001-x", "reference": str(self.ref), "stage": "build"}
        self.job.save(job)
        self.assertEqual({str((self.repo / "factory/jobs/001-x").resolve()): str(self.ref)},
                         json.loads((self.conf / "reference-grants.json").read_text()))
        self.assertEqual("allow", self.hook("Read", {"file_path": f"{self.ref}/src/Flow.java"})["permissionDecision"])
        self.assertEqual("allow", self.hook("Glob", {"pattern": f"{self.ref}/src/**/*.java"})["permissionDecision"])
        self.assertEqual("deny", self.hook("Edit", {"file_path": f"{self.ref}/src/Flow.java"})["permissionDecision"])
        self.assertIsNone(self.hook("Read", {"file_path": "/etc/hosts"}))
        self.assertIsNone(self.hook("Bash", {"command": f"ls {self.ref}x"}), "a sibling with the same prefix")
        out = self.hook("Bash", {"command": f"git -C {self.ref} log --oneline -5 -- src"})
        self.assertEqual("allow", out["permissionDecision"])
        self.assertIn("--no-textconv", out["updatedInput"]["command"])
        self.assertIn("core.fsmonitor=false", out["updatedInput"]["command"])
        for bad in [f"git -C {self.ref} log; rm -rf {self.ref}", f"rm {self.ref}/src/Flow.java",
                    f"git -C {self.ref} log --output=/tmp/x", f"git -C {self.ref} grep -Ovi x",
                    f"git -C {self.ref} checkout .", f"cd {self.ref} && git log"]:
            self.assertEqual("deny", self.hook("Bash", {"command": bad})["permissionDecision"], bad)
        # Merged: the grant goes away, and the hook ignores a stale entry too.
        job["stage"] = "merged"
        self.job.save(job)
        self.assertEqual({}, json.loads((self.conf / "reference-grants.json").read_text()))
        self.assertIsNone(self.hook("Read", {"file_path": f"{self.ref}/src/Flow.java"}))


if __name__ == "__main__":
    unittest.main()
