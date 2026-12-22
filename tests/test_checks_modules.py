"""checks.sh and `job reserve` in a Maven multi-module repo: the gate builds only the changed
modules, and the test, changeset and coverage checks look inside every module. Maven is a fake
on PATH that logs its arguments.

Run: python3 -m unittest discover -s tests
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_harness import FactoryCase, git, identity

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "kit/factory/checks.sh"

JACOCO = """<build><plugins><plugin><artifactId>jacoco-maven-plugin</artifactId><executions><execution>
<goals><goal>check</goal></goals><configuration><rules><rule><limits><limit>
<minimum>${coverage.min}</minimum></limit></limits></rule></rules></configuration>
</execution></executions></plugin></plugins></build>"""
ROOT_POM = f"""<project><properties><coverage.min>0.80</coverage.min></properties>
<modules><module>common</module><module>webhook-service</module><module>dispatcher</module></modules>
{JACOCO}</project>"""
MODULE_POM = "<project><parent>root</parent></project>"
FAKE_MVN = '#!/bin/sh\necho "$*" >> "$FAKE_MVN_LOG"\n'


class ChecksCase(unittest.TestCase):
    """A clone of a bare origin with a multi-module (or single-module) main, and a feature branch."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "mvn").write_text(FAKE_MVN)
        (bindir / "mvn").chmod(0o755)
        self.mvn_log = self.tmp / "mvn.log"
        self.env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
                    "FAKE_MVN_LOG": str(self.mvn_log), "XDG_CACHE_HOME": str(self.tmp / "cache")}
        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "--initial-branch=main", str(origin))
        self.repo = self.tmp / "repo"
        git(self.tmp, "clone", "-q", str(origin), str(self.repo))
        identity(self.repo)
        git(self.repo, "checkout", "-q", "-b", "main")

    def files(self, files):
        for rel, text in files.items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(text)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "change")

    def main_then_branch(self, main, branch):
        self.files(main)
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "checkout", "-q", "-b", "feature")
        self.files(branch)

    def multi(self, **extra):
        return {"pom.xml": ROOT_POM, **{f"{m}/pom.xml": MODULE_POM for m in
                                        ("common", "webhook-service", "dispatcher")}, **extra}

    def checks(self):
        res = subprocess.run(["bash", str(CHECKS)], cwd=self.repo, env=self.env, capture_output=True, text=True)
        mvn = self.mvn_log.read_text().strip() if self.mvn_log.exists() else ""
        return res.returncode, res.stdout + res.stderr, mvn


class SelectTest(ChecksCase):
    def test_a_branch_in_one_module_builds_that_module_and_its_dependents(self):
        self.main_then_branch(self.multi(), {"webhook-service/src/main/java/a/A.java": "class A {}"})
        code, out, mvn = self.checks()
        self.assertEqual(0, code, out)
        self.assertIn("-pl webhook-service -am -amd", out)
        self.assertIn("-pl webhook-service -am -amd clean verify", mvn)

    def test_a_root_pom_change_builds_everything(self):
        self.main_then_branch(self.multi(), {"pom.xml": ROOT_POM + "\n",
                                             "webhook-service/src/main/java/a/A.java": "class A {}"})
        code, out, mvn = self.checks()
        self.assertEqual(0, code, out)
        self.assertNotIn("-pl", mvn)

    def test_docs_outside_the_modules_do_not_force_a_full_build(self):
        self.main_then_branch(self.multi(), {"README.md": "x", "dispatcher/x.txt": "x"})
        self.assertIn("-pl dispatcher", self.checks()[2])

    def test_a_single_module_service_builds_as_before(self):
        self.main_then_branch({"pom.xml": f"<project>{JACOCO}<properties><coverage.min>0.8"
                                          "</coverage.min></properties></project>"},
                              {"src/main/java/a/A.java": "class A {}"})
        code, out, mvn = self.checks()
        self.assertEqual(0, code, out)
        self.assertEqual("-B -ntp -o clean verify", mvn)


class ModuleChecksTest(ChecksCase):
    def test_an_added_service_class_in_a_module_needs_its_test(self):
        cls = "webhook-service/src/main/java/a/service/Send.java"
        self.main_then_branch(self.multi(), {cls: "class Send {}"})
        code, out, _ = self.checks()
        self.assertNotEqual(0, code)
        self.assertIn(cls, out)
        self.files({"webhook-service/src/test/java/a/service/SendTest.java": "class SendTest {}"})
        code, out, _ = self.checks()
        self.assertEqual(0, code, out)
        self.assertIn("(1 added files)", out)

    def test_changeset_numbers_clash_only_within_one_module(self):
        changes = "src/main/resources/liquibase/changes"
        self.main_then_branch(self.multi(), {f"common/{changes}/0004-a.sql": "",
                                             f"dispatcher/{changes}/0004-b.sql": ""})
        code, out, _ = self.checks()
        self.assertEqual(0, code, out)
        self.files({f"dispatcher/{changes}/0004-c.sql": ""})
        code, out, _ = self.checks()
        self.assertNotEqual(0, code)
        self.assertIn("dispatcher/0004-b.sql, dispatcher/0004-c.sql", out)

    def test_a_low_coverage_minimum_in_a_module_pom_fails(self):
        low = MODULE_POM.replace("</project>", "<x><minimum>0.50</minimum></x></project>")
        self.main_then_branch(self.multi(), {"dispatcher/pom.xml": low})
        code, out, _ = self.checks()
        self.assertNotEqual(0, code)
        self.assertIn("JaCoCo minimum 0.50 is below 0.80", out)


class DockerLockTest(ChecksCase):
    def test_two_jobs_run_their_builds_one_after_the_other(self):
        slow = '#!/bin/sh\necho "start $(date +%s.%N)" >> "$FAKE_MVN_LOG"\nsleep 1\n' \
               'echo "end $(date +%s.%N)" >> "$FAKE_MVN_LOG"\n'
        (self.tmp / "bin/mvn").write_text(slow)
        self.main_then_branch(self.multi(), {"dispatcher/x.txt": "x"})
        other = self.tmp / "other"
        git(self.repo, "worktree", "add", "-q", "-b", "other", str(other))
        runs = [subprocess.Popen(["bash", str(CHECKS)], cwd=cwd, env=self.env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True) for cwd in (self.repo, other)]
        outs = [r.communicate()[0] for r in runs]
        self.assertEqual([0, 0], [r.returncode for r in runs], outs)
        events = [l.split() for l in self.mvn_log.read_text().splitlines()]
        self.assertEqual(["start", "end", "start", "end"], [e[0] for e in events])
        self.assertTrue(any("waiting for the Docker lock" in o or "the Docker lock" in o for o in outs), outs)


class ReserveTest(FactoryCase):
    CHANGES = "src/main/resources/liquibase/changes"

    def setUp(self):
        super().setUp()
        poms = {"pom.xml": "<project><modules><module>a</module><module>b</module></modules></project>",
                "a/pom.xml": "<project/>", "b/pom.xml": "<project/>",
                f"a/{self.CHANGES}/0003-x.sql": "", f"b/{self.CHANGES}/0007-y.sql": ""}
        for rel, text in poms.items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(text)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "modules")
        git(self.repo, "push", "-q", "origin", self.base)

    def reserve(self, job, *args):
        return self.quiet(self.job.cmd_reserve, self.job.peek(job["id"]), "changeset", *args)[1].strip()

    def test_each_module_numbers_its_own_changesets(self):
        one, two = self.new_job("001-one"), self.new_job("002-two")
        self.assertEqual("0004", self.reserve(one, "a"))
        self.assertEqual("0008", self.reserve(one, "b"))
        self.assertEqual("0004", self.reserve(one, "a"), "the same job gets the same number")
        self.assertEqual("0005", self.reserve(two, "a"))

    def test_a_multi_module_repo_needs_the_module(self):
        job = self.new_job()
        with self.assertRaises(self.job.Refused) as cm:
            self.reserve(job)
        self.assertIn("changeset <module>", str(cm.exception))
        with self.assertRaises(self.job.Refused):
            self.reserve(job, "nope")


if __name__ == "__main__":
    unittest.main()
