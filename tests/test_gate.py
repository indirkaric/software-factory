"""factory/bin/gate and checklog: checks.md names the cause of a failure (failing module, test
classes, root cause, environment), and the gate runs again instead of failing a branch on a killed
run or a Testcontainers startup failure. The gate runs in a sandbox repo with a fake checks.sh
that replays the logs queued in its folder, one per run.

Run: python3 -m unittest discover -s tests
"""

import hashlib
import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_harness import git, identity

BIN = Path(__file__).resolve().parents[1] / "kit/factory/bin"

TEST_FAILURE = """[INFO] Running com.x.webhook.service.SendServiceTest
[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0, Time elapsed: 0.4 s <<< FAILURE! -- in com.x.webhook.service.SendServiceTest
[ERROR] com.x.webhook.service.SendServiceTest.sends -- Time elapsed: 0.1 s <<< FAILURE!
org.opentest4j.AssertionFailedError: expected: <200> but was: <500>
\tat org.junit.jupiter.api.AssertionUtils.fail(AssertionUtils.java:151)
[INFO] Reactor Summary for relay 1.0.0:
[INFO] common ............................................. SUCCESS [  3.1 s]
[INFO] webhook-service .................................... FAILURE [ 41.0 s]
[INFO] dispatcher ......................................... SKIPPED
[ERROR] Failed to execute goal org.apache.maven.plugins:maven-surefire-plugin:3.2.5:test (default-test) on project webhook-service: There are test failures.
"""

CONTAINER_FAILURE = """[INFO] Running com.x.limit.RedisLimiterIT
[ERROR] Tests run: 2, Failures: 0, Errors: 2, Skipped: 0, Time elapsed: 61 s <<< ERROR! -- in com.x.limit.RedisLimiterIT
[ERROR] com.x.limit.RedisLimiterIT.limits -- Time elapsed: 60 s <<< ERROR!
java.lang.IllegalStateException: Failed to load ApplicationContext
\tat org.springframework.test.context.cache.DefaultCacheAwareContextLoaderDelegate.loadContext(X.java:180)
Caused by: org.testcontainers.containers.ContainerLaunchException: Container startup failed for image redis:7.4
\tat org.testcontainers.containers.GenericContainer.doStart(GenericContainer.java:359)
Caused by: org.testcontainers.containers.ContainerLaunchException: Timed out waiting for container port to open (localhost ports: [32771] should be listening)
\tat org.testcontainers.containers.wait.strategy.HostPortWaitStrategy.waitUntilReady(H.java:112)
\t... 12 more
[INFO] rate-limit-redis ................................... FAILURE [ 75.2 s]
"""

COMPILE_FAILURE = """[ERROR] COMPILATION ERROR :
[ERROR] /w/src/main/java/com/x/service/Send.java:[12,8] cannot find symbol
[INFO] BUILD FAILURE
"""

FACTORY_CHECK_FAILURE = """[INFO] BUILD SUCCESS
checks: changed modules only: -pl a -am -amd
checks: coverage floor ok (0.80)
checks: classes added without their unit test:
  a/src/main/java/x/service/Send.java
"""


def load_checklog():
    loader = importlib.machinery.SourceFileLoader("sf_checklog", str(BIN / "checklog.py"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("sf_checklog", loader))
    loader.exec_module(module)
    return module


class CauseTest(unittest.TestCase):
    def setUp(self):
        self.log = load_checklog()

    def test_a_test_failure_names_the_module_and_the_class(self):
        cause = "\n".join(self.log.cause(TEST_FAILURE))
        self.assertIn("Failing modules: `webhook-service`", cause)
        self.assertIn("`com.x.webhook.service.SendServiceTest`", cause)
        self.assertNotIn("environment", cause)
        self.assertIsNone(self.log.environment(TEST_FAILURE))

    def test_a_container_failure_is_the_environment_with_its_root_cause(self):
        cause = "\n".join(self.log.cause(CONTAINER_FAILURE))
        self.assertIn("**environment**", cause)
        self.assertIn("`rate-limit-redis`", cause)
        self.assertIn("Root cause: `org.testcontainers.containers.ContainerLaunchException: Timed out waiting", cause)
        self.assertIn("ContainerLaunchException", self.log.environment(CONTAINER_FAILURE))

    def test_a_container_failure_next_to_a_test_failure_is_not_the_environment(self):
        self.assertIsNone(self.log.environment(CONTAINER_FAILURE + TEST_FAILURE))

    def test_compile_and_factory_check_failures(self):
        self.assertIn("Compile error: `/w/src/main/java/com/x/service/Send.java:[12,8] cannot find symbol`",
                      self.log.cause(COMPILE_FAILURE))
        self.assertEqual(["Factory check: `checks: classes added without their unit test:`"],
                         self.log.cause(FACTORY_CHECK_FAILURE))

    def test_an_unknown_failure_says_so(self):
        self.assertIn("Not recognised", self.log.section("something broke\n"))


FAKE_CHECKS = """#!/usr/bin/env bash
# Replays the oldest queued run: <n>.log is the output, <n>.code the exit code.
q="$(dirname "$0")/queue"
next="$(ls "$q" | grep '\\.log$' | sort -n | head -1)"
[ -f "$q/sleep" ] && sleep "$(cat "$q/sleep")"
cat "$q/$next"; code="$(cat "$q/${next%.log}.code")"; rm "$q/$next" "$q/${next%.log}.code"
echo run >> "$(dirname "$0")/runs"
exit "$code"
"""


class GateCase(unittest.TestCase):
    """A service with factory/bin/{gate,checklog.py}, a fake checks.sh and a job on round 1."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "--initial-branch=main", str(origin))
        self.repo = self.tmp / "service"
        git(self.tmp, "clone", "-q", str(origin), str(self.repo))
        identity(self.repo)
        git(self.repo, "checkout", "-q", "-b", "main")
        (self.repo / ".gitignore").write_text("factory/\n.worktrees/\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "init")
        git(self.repo, "push", "-q", "origin", "main")
        self.factory = self.repo / "factory"
        (self.factory / "bin").mkdir(parents=True)
        for name in ("gate", "checklog.py", "checks"):
            shutil.copy(BIN / name, self.factory / "bin" / name)
        (self.factory / "config.json").write_text(json.dumps({"base_branch": "main", "protected_paths": []}))
        (self.factory / "checks.sh").write_text(FAKE_CHECKS)
        (self.factory / "queue").mkdir()
        self.worktree = self.repo / ".worktrees/001-x"
        git(self.repo, "worktree", "add", "-q", "-b", "factory/001-x", str(self.worktree), "origin/main")
        identity(self.worktree)
        (self.worktree / "a.txt").write_text("a\n")
        git(self.worktree, "add", ".")
        git(self.worktree, "commit", "-qm", "work")
        self.round = self.factory / "jobs/001-x/round-1"
        self.round.mkdir(parents=True)
        (self.round.parent / "job.json").write_text(json.dumps({"worktree": str(self.worktree), "round": 1}))

    def queue(self, *runs):
        """Runs checks.sh will replay, as (exit code, log)."""
        have = len(list((self.factory / "queue").glob("*.log")))
        for i, (code, log) in enumerate(runs, start=have):
            (self.factory / "queue" / f"{i}.log").write_text(log)
            (self.factory / "queue" / f"{i}.code").write_text(str(code))

    def hook_run(self, code, log):
        """The builder's Stop hook ran checks.sh on this exact commit."""
        h = hashlib.sha1()
        for name in ("checks.sh", "checks-python.sh", "config.json"):
            if (self.factory / name).exists():
                h.update((self.factory / name).read_bytes())
        checks = h.hexdigest()
        (self.round / ".hook-checks.json").write_text(json.dumps({
            "commit": git(self.worktree, "rev-parse", "HEAD"), "clean": True, "checks": checks,
            "code": code, "log": log, "seconds": 5}))

    def gate(self, *args):
        res = subprocess.run([str(self.factory / "bin/gate"), "001-x", *args], capture_output=True, text=True)
        return res.returncode, res.stdout + res.stderr

    def runs(self):
        f = self.factory / "runs"
        return len(f.read_text().splitlines()) if f.exists() else 0

    def checks_md(self, name="checks.md"):
        return (self.round / name).read_text()


class GateCauseTest(GateCase):
    def test_checks_md_has_the_cause_of_a_failure(self):
        self.queue((1, TEST_FAILURE))
        code, out = self.gate()
        self.assertEqual(1, code, out)
        md = self.checks_md()
        self.assertIn("## Cause\n- Failing modules: `webhook-service`", md)
        self.assertLess(md.index("## Cause"), md.index("## checks.sh"))

    def test_a_pass_has_no_cause(self):
        self.queue((0, "[INFO] BUILD SUCCESS\n"))
        self.assertEqual(0, self.gate()[0])
        self.assertNotIn("## Cause", self.checks_md())


class GateRerunTest(GateCase):
    def test_a_killed_builder_run_is_not_reused(self):
        for killed in (143, 137):
            with self.subTest(exit=killed):
                self.hook_run(killed, "[INFO] Building webhook-service\n")
                self.queue((0, "[INFO] BUILD SUCCESS\n"))
                before = self.runs()
                code, out = self.gate()
                self.assertEqual(0, code, out)
                self.assertEqual(before + 1, self.runs(), "the gate ran checks.sh itself")
                self.assertIn(f"killed (exit {killed})", self.checks_md())

    def test_an_environment_failure_runs_once_more(self):
        self.queue((1, CONTAINER_FAILURE), (0, "[INFO] BUILD SUCCESS\n"))
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertEqual(2, self.runs())
        self.assertIn("failed on the environment", self.checks_md())

    def test_a_reused_environment_failure_runs_once_more(self):
        self.hook_run(1, CONTAINER_FAILURE)
        self.queue((0, "[INFO] BUILD SUCCESS\n"))
        self.assertEqual(0, self.gate()[0])
        self.assertEqual(1, self.runs())
        self.assertIn("The reused run failed on the environment", self.checks_md())

    def test_a_second_environment_failure_fails_and_says_environment(self):
        self.queue((1, CONTAINER_FAILURE), (1, CONTAINER_FAILURE))
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertEqual(2, self.runs())
        md = self.checks_md()
        self.assertIn("GATE: FAIL", md)
        self.assertIn("- **environment**: a container or Docker failed to start", md)
        self.assertIn("ContainerLaunchException", md)

    def test_a_real_test_failure_is_reused_and_fails_at_once(self):
        self.hook_run(1, TEST_FAILURE)
        code, out = self.gate()
        self.assertEqual(1, code, out)
        self.assertEqual(0, self.runs())
        self.assertIn("reused", self.checks_md())

    def test_the_merge_gate_runs_once_more_on_the_environment_too(self):
        self.queue((1, CONTAINER_FAILURE), (0, "[INFO] BUILD SUCCESS\n"))
        self.assertEqual(0, self.gate("--merge")[0])
        self.assertEqual(2, self.runs())


CONNECTION_REFUSED = """[ERROR] Tests run: 8, Failures: 0, Errors: 8, Skipped: 0, Time elapsed: 9.9 s <<< ERROR! -- in com.x.OutboxIT
Caused by: java.net.ConnectException: Connection refused
"""


class GateThroughputTest(GateCase):
    def commit(self, name, text="x\n"):
        path = self.worktree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(self.worktree, "add", ".")
        git(self.worktree, "commit", "-qm", name)

    def next_round(self, n):
        self.round = self.factory / f"jobs/001-x/round-{n}"
        self.round.mkdir(parents=True, exist_ok=True)
        (self.round.parent / "job.json").write_text(json.dumps({"worktree": str(self.worktree), "round": n}))

    def test_connection_refused_is_the_environment(self):
        log = load_checklog()
        self.assertIn("Connection refused", log.environment(CONNECTION_REFUSED))
        self.assertIsNone(log.environment(CONNECTION_REFUSED + TEST_FAILURE))

    def test_the_gate_waits_for_a_running_hook_and_reuses_its_run(self):
        sleeper = subprocess.Popen(["sleep", "30"])
        self.addCleanup(sleeper.kill)
        (self.round / ".hook-running").write_text(json.dumps({"pid": sleeper.pid}))

        def finish_hook():
            import time
            time.sleep(3)
            self.hook_run(0, "[INFO] BUILD SUCCESS\n")
            (self.round / ".hook-running").unlink()
        import threading
        t = threading.Thread(target=finish_hook)
        t.start()
        code, out = self.gate()
        t.join()
        self.assertEqual(0, code, out)
        self.assertEqual(0, self.runs(), "the gate reused the hook's run instead of building again")
        self.assertIn("reused", self.checks_md())

    def test_a_dead_hook_marker_is_not_waited_for(self):
        (self.round / ".hook-running").write_text(json.dumps({"pid": 999999}))
        self.queue((0, "[INFO] BUILD SUCCESS\n"))
        self.assertEqual(0, self.gate()[0])
        self.assertEqual(1, self.runs())

    def test_a_docs_only_round_gets_the_light_gate(self):
        self.queue((0, "[INFO] BUILD SUCCESS\n"))
        self.assertEqual(0, self.gate()[0])
        self.next_round(2)
        self.commit("docs/learnings.md")
        self.commit("README.md")
        code, out = self.gate()
        self.assertEqual(0, code, out)
        self.assertEqual(1, self.runs(), "no build for a docs-only round")
        self.assertIn("LIGHT FROM round-1", self.checks_md())

    def test_a_code_change_after_the_pass_is_built(self):
        self.queue((0, "[INFO] BUILD SUCCESS\n"), (0, "[INFO] BUILD SUCCESS\n"))
        self.gate()
        self.next_round(2)
        self.commit("docs/learnings.md")
        self.commit("src/main/java/A.java")
        self.assertEqual(0, self.gate()[0])
        self.assertEqual(2, self.runs())
        self.assertNotIn("LIGHT", self.checks_md())

    def test_a_failure_on_a_commit_whose_hook_passed_runs_once_more(self):
        h = json.loads("{}")
        self.hook_run(0, "[INFO] BUILD SUCCESS\n")
        data = json.loads((self.round / ".hook-checks.json").read_text())
        data["clean"] = False  # not reusable, but it passed on this commit
        (self.round / ".hook-checks.json").write_text(json.dumps(data))
        self.queue((1, "[ERROR] something odd\n"), (0, "[INFO] BUILD SUCCESS\n"))
        self.assertEqual(0, self.gate()[0])
        self.assertEqual(2, self.runs())


class BackgroundChecksTest(GateCase):
    """factory/bin/checks: the builder starts checks.sh in the background and polls it."""

    def checks(self, *args):
        res = subprocess.run([str(self.factory / "bin/checks"), *args], cwd=self.worktree,
                             capture_output=True, text=True)
        return res.returncode, res.stdout + res.stderr

    def test_start_then_wait_until_pass(self):
        (self.factory / "queue/sleep").write_text("3")
        self.queue((0, "[INFO] BUILD SUCCESS\n"))
        self.assertIn("CHECKS: STARTED", self.checks("start")[1])
        self.assertIn("CHECKS: RUNNING", self.checks("start")[1], "one run at a time")
        code, out = self.checks("wait", "1")
        self.assertEqual((0, True), (code, out.startswith("CHECKS: RUNNING")), out)
        code, out = self.checks("wait", "20")
        self.assertEqual((0, True), (code, out.startswith("CHECKS: PASS")), out)
        self.assertEqual(1, self.runs())

    def test_a_failure_shows_the_cause(self):
        self.queue((1, TEST_FAILURE))
        self.checks("start")
        code, out = self.checks("wait", "20")
        self.assertEqual(1, code)
        self.assertIn("CHECKS: FAIL", out)
        self.assertIn("## Cause\n- Failing modules: `webhook-service`", out)

    def test_wait_without_start(self):
        self.assertIn("CHECKS: NONE", self.checks("wait", "1")[1])

    def hook(self):
        transcript = self.tmp / "transcript.jsonl"
        transcript.write_text(json.dumps({"message": {"content": "Job: 001-x. Build it."}}) + "\n")
        event = json.dumps({"agent_transcript_path": str(transcript)})
        return subprocess.run([str(self.factory / "bin/gate"), "--hook"], input=event,
                              capture_output=True, text=True).returncode

    def test_the_stop_hook_and_the_gate_reuse_the_builders_finished_run(self):
        self.queue((0, "[INFO] BUILD SUCCESS\n"))
        self.checks("start")
        self.assertIn("CHECKS: PASS", self.checks("wait", "20")[1])
        self.assertEqual(0, self.hook())
        self.assertEqual(0, self.gate()[0])
        self.assertEqual(1, self.runs(), "one build for the builder, the hook and the gate")
        self.assertIn("reused", self.checks_md())

    def test_a_new_commit_after_the_run_is_built_again(self):
        self.queue((0, "[INFO] BUILD SUCCESS\n"), (0, "[INFO] BUILD SUCCESS\n"))
        self.checks("start")
        self.checks("wait", "20")
        (self.worktree / "b.txt").write_text("b\n")
        git(self.worktree, "add", ".")
        git(self.worktree, "commit", "-qm", "more")
        self.assertEqual(0, self.hook())
        self.assertEqual(2, self.runs())


if __name__ == "__main__":
    unittest.main()
