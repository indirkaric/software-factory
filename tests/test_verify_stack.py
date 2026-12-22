"""verify: the stack's own services from the task's branch (#27), generated test values for blank
app environment (#27) and `fault stack:<service>` on the stack's own container (#26). No
containers run here; `branch_infra` needs `docker compose config` only.

Run: python3 -m unittest discover -s tests
"""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_verify_preflight import load_verify

COMPOSE = """name: shop
services:
  db:
    image: postgres:16-alpine
    volumes:
      - ./initdb:/docker-entrypoint-initdb.d:ro
  prometheus:
    image: prom/prometheus:v3.1.0
    volumes:
      - ./infra/prometheus.yml:/etc/prometheus/prometheus.yml:ro
  api:
    build: ./api
    environment:
      API_KEY: ${API_KEY:-}
      CHAT_ID: ${CHAT_ID:-}
      KEY_PATH: ${KEY_PATH:-}
      BASE_URL: ${BASE_URL:-}
      SET: ${SET:-given}
    ports: ["8000"]
"""
GRAFANA = """  grafana:
    image: grafana/grafana:11.4.0
    volumes:
      - ./infra/grafana:/etc/grafana/provisioning:ro
"""

HAVE_COMPOSE = shutil.which("docker") and subprocess.run(
    ["docker", "compose", "version"], capture_output=True).returncode == 0


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@unittest.skipUnless(HAVE_COMPOSE, "docker compose")
class BranchInfraTest(unittest.TestCase):

    def setUp(self):
        self.v = load_verify()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        repo = self.repo = self.tmp / "shop"
        for d in ("api", "initdb", "infra/grafana"):
            (repo / d).mkdir(parents=True)
        (repo / "api/Dockerfile").write_text("FROM scratch\n")
        (repo / "infra/prometheus.yml").write_text("scrape_configs: []\n")
        (repo / "infra/grafana/ds.yml").write_text("apiVersion: 1\n")
        (repo / "docker-compose.yml").write_text(COMPOSE)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "base")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.wt = self.tmp / "wt"
        git(repo, "worktree", "add", "-q", "-b", "job", str(self.wt), "origin/main")
        self.members = [{"service": "shop", "repo": str(repo), "job": "001-x", "worktree": self.wt}]
        self.v._CFG.clear()

    def plan(self):
        with mock.patch.object(self.v, "stack_dir", return_value=self.repo), \
                mock.patch.object(self.v, "BASE", "main"):
            _, _, plan = self.v.branch_infra(self.members)
        return plan

    def commit(self, msg):
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", msg)

    def test_an_added_service_and_a_changed_mounted_file_start_from_the_branch(self):
        (self.wt / "docker-compose.yml").write_text(COMPOSE + GRAFANA)
        (self.wt / "infra/prometheus.yml").write_text("scrape_configs: [{job_name: api}]\n")
        self.commit("monitoring")
        self.assertEqual({"grafana": "added", "prometheus": "changed"}, self.plan())

    def test_a_changed_compose_block_is_changed(self):
        (self.wt / "docker-compose.yml").write_text(COMPOSE.replace("v3.1.0", "v3.2.0"))
        self.commit("bump")
        self.assertEqual({"prometheus": "changed"}, self.plan())

    def test_app_code_only_starts_no_stack_service(self):
        (self.wt / "api/main.py").write_text("print(1)\n")
        self.commit("code")
        self.assertEqual({}, self.plan())

    def test_a_job_of_another_repo_never_touches_the_stack(self):
        (self.wt / "docker-compose.yml").write_text(COMPOSE + GRAFANA)
        self.commit("monitoring")
        with mock.patch.object(self.v, "stack_dir", return_value=self.tmp / "development"):
            self.assertEqual((None, {}, {}), self.v.branch_infra(self.members))


class TestValuesTest(unittest.TestCase):

    def test_blank_required_values_get_test_values_paths_and_urls_stay_blank(self):
        v = load_verify()
        made = v.test_values({"environment": {"API_KEY": "", "WEBHOOK_SECRET": "", "CHAT_ID": "",
                                              "KEY_PATH": "", "BASE_URL": "", "SET": "given", "PASS": None}})
        self.assertEqual({"API_KEY", "WEBHOOK_SECRET", "CHAT_ID"}, set(made))
        self.assertTrue(made["API_KEY"].startswith("sfv-test-"))
        self.assertTrue(made["CHAT_ID"].isdigit())
        self.assertNotEqual(made["API_KEY"], made["WEBHOOK_SECRET"])


class StackFaultTest(unittest.TestCase):

    def setUp(self):
        self.v = load_verify()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.run_dir = self.tmp / "run"
        (self.run_dir / "projects/sfv-t").mkdir(parents=True)
        (self.run_dir / "demo-client--001-x.json").write_text(json.dumps(
            {"task": "shop/001-x", "service": "demo-client", "project": "sfv-t", "network": "sfv-t", "port": 1}))
        self.calls = []
        patches = [
            mock.patch.object(self.v, "RUN", self.run_dir),
            mock.patch.object(self.v, "stack_services", return_value={"demo-client", "redis", "prometheus"}),
            mock.patch.object(self.v, "stack_project", return_value="shop"),
            mock.patch.object(self.v, "stack_containers", side_effect=lambda p, s, running=False: [f"{p}-{s}-1"]),
            mock.patch.object(self.v, "task", return_value=(None, "shop/001-x", [])),
            mock.patch.object(self.v, "task_apps", return_value=[{"service": "demo-client"}]),
            mock.patch.object(self.v, "docker_action", side_effect=lambda a, c: self.calls.append((a, c)) or (0, "")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def out(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.v.fault("001-x", *args)
        return buf.getvalue()

    def test_stack_prefix_stops_the_stacks_own_container_not_the_runs_copy(self):
        self.assertIn("FAULT: stack:demo-client (stack) stop", self.out("stack:demo-client", "stop"))
        self.assertEqual([("stop", ["shop-demo-client-1"])], self.calls)
        held = json.loads(self.v.faults_path("shop/001-x").read_text())
        self.assertEqual({"stack:demo-client": {"action": "stop", "containers": ["shop-demo-client-1"]}}, held)
        self.assertIn("(lifted)", self.out("stack:demo-client", "start"))
        self.assertFalse(self.v.faults_path("shop/001-x").exists())

    def test_unqualified_name_of_a_run_app_still_targets_the_run(self):
        with mock.patch.object(self.v.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")) as r:
            self.assertIn("FAULT: demo-client (run) stop", self.out("demo-client", "stop"))
        self.assertEqual(["docker", "compose", "-p", "sfv-t"], r.call_args[0][0][:4])
        self.assertEqual([], self.calls)

    def test_an_unknown_stack_service_is_refused(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.out("stack:nope", "stop")

    def test_down_and_gc_lift_stack_faults_by_container(self):
        self.out("stack:demo-client", "stop")
        self.v.faults_path("shop/old").write_text(json.dumps({"stack:redis": "pause"}))  # an older file
        with contextlib.redirect_stdout(io.StringIO()):
            self.v.lift_faults("shop/001-x")
            self.v.orphans_cleanup()  # shop/old holds no lease: its fault is lifted too
        self.assertIn(("start", ["shop-demo-client-1"]), self.calls)
        self.assertIn(("unpause", ["shop-redis-1"]), self.calls)
        self.assertEqual([], list((self.run_dir / "faults").glob("*.json")))

    def test_gc_restores_branch_infra_of_a_task_without_leases(self):
        path = self.v.branch_infra_path("shop/gone")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"task": "shop/gone", "project": "shop", "stack_dir": str(self.tmp),
                                    "worktree": "/wt", "services": {"grafana": {"how": "added", "was_running": False}}}))
        live = self.v.branch_infra_path("shop/001-x")
        live.write_text(json.dumps({"task": "shop/001-x", "project": "shop", "stack_dir": str(self.tmp),
                                    "worktree": "/wt", "services": {}}))
        with mock.patch.object(self.v.subprocess, "run") as r, contextlib.redirect_stdout(io.StringIO()) as out:
            self.v.orphans_cleanup()
        self.assertEqual(["docker", "rm", "-f", "shop-grafana-1"], r.call_args[0][0])
        self.assertIn("grafana: removed", out.getvalue())
        self.assertFalse(path.exists())
        self.assertTrue(live.exists(), "a task that still runs keeps its branch infra")


if __name__ == "__main__":
    unittest.main()
