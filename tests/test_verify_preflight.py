"""verify preflight <job>: a REQUIRES service whose container is older than origin/<base>, or
that rejects the caller's service-communication-id, blocks the local check.

Run: python3 -m unittest discover -s tests
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

VERIFY = Path(__file__).resolve().parents[1] / "kit/factory/bin/verify"


def load_verify(name="verify"):
    loader = importlib.machinery.SourceFileLoader(f"sf_{name}", str(VERIFY.parent / name))
    spec = importlib.util.spec_from_loader(f"sf_{name}", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


class Callee(BaseHTTPRequestHandler):
    """Identity: trusts only TRUSTED; 404 for everything else it accepts."""
    TRUSTED = "Profile.Identity"
    seen = []

    def do_GET(self):
        cid = self.headers.get("service-communication-id")
        Callee.seen.append((self.path, cid))
        self.send_response(404 if cid == self.TRUSTED else 403)
        self.end_headers()

    def log_message(self, *args):
        pass


class PreflightTest(unittest.TestCase):

    def setUp(self):
        self.v = load_verify()
        self.tmp = Path(tempfile.mkdtemp())
        # The callee clone: origin/main is two commits, c1 then c2.
        self.callee = self.tmp / "identity"
        self.callee.mkdir()
        git(self.callee, "init", "-q", "-b", "main")
        git(self.callee, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c1")
        self.c1 = git(self.callee, "rev-parse", "HEAD")
        git(self.callee, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c2")
        self.c2 = git(self.callee, "rev-parse", "HEAD")
        git(self.callee, "update-ref", "refs/remotes/origin/main", self.c2)
        # The caller: its job's worktree holds the client id constant.
        self.caller = self.tmp / "profile"
        consts = self.caller / "wt/src/main/java/com/x/profile/constants"
        consts.mkdir(parents=True)
        (consts / "Constants.java").write_text(
            'class Constants { static final String UI_CLIENT = "UI.Profile";\n'
            '  static final String IDENTITY_CLIENT = "Profile.Identity"; }\n')
        jobjson = self.caller / "job.json"
        jobjson.write_text(json.dumps({"requires": [
            {"service": "identity", "commit": self.c1, "probe": "/v1/users/{id}", "note": None}]}))
        self.members = [{"service": "profile", "jobjson": str(jobjson), "worktree": self.caller / "wt"}]
        self.server = HTTPServer(("127.0.0.1", 0), Callee)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        Callee.seen = []
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def preflight(self, container_rev):
        patches = [
            mock.patch.object(self.v, "REPO", self.caller),
            mock.patch.object(self.v, "infra_problems", return_value=[]),
            mock.patch.object(self.v, "task", return_value=(None, "t", self.members)),
            mock.patch.object(self.v, "container_revision", return_value=(True, container_rev)),
            mock.patch.object(self.v, "base_ref", return_value="origin/main"),
            mock.patch.object(self.v, "platform",
                              return_value={"identity": (self.server.server_port, "/identity")}),
        ]
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stdout(out))
            try:
                self.v.preflight("007-x")
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_container_older_than_origin_main_blocks_with_rebuild(self):
        with mock.patch.object(self.v, "AUTO_REBUILD", False):
            code, out = self.preflight(self.c1)
        self.assertEqual(3, code)
        self.assertIn("PREFLIGHT: BLOCKED identity runs", out)
        self.assertIn("older than origin/main", out)
        self.assertIn("→ dev-rebuild identity", out)
        self.assertEqual([], Callee.seen, "a stale container is not probed")

    def test_a_stale_container_is_rebuilt_then_ok(self):
        built = []

        def rebuild(svc):
            built.append(svc)
            self.rev = self.c2
        self.rev = self.c1
        with mock.patch.object(self.v, "rebuild", side_effect=rebuild), \
                mock.patch.object(self.v, "AUTO_REBUILD", True), \
                mock.patch.object(self.v, "requires_problems_once", wraps=self.v.requires_problems_once), \
                mock.patch.object(self.v, "container_revision", side_effect=lambda s: (True, self.rev)):
            code, out = self.preflight_with_own_revision()
        self.assertEqual(["identity"], built)
        self.assertEqual((0, "PREFLIGHT: OK\n"), (code, out))

    def test_a_failed_rebuild_says_why(self):
        with mock.patch.object(self.v, "rebuild", return_value="docker build failed"), \
                mock.patch.object(self.v, "AUTO_REBUILD", True):
            code, out = self.preflight(self.c1)
        self.assertEqual(3, code)
        self.assertIn("automatic rebuild failed: docker build failed", out)

    def preflight_with_own_revision(self):
        out = io.StringIO()
        with mock.patch.object(self.v, "REPO", self.caller), \
                mock.patch.object(self.v, "infra_problems", return_value=[]), \
                mock.patch.object(self.v, "task", return_value=(None, "t", self.members)), \
                mock.patch.object(self.v, "base_ref", return_value="origin/main"), \
                mock.patch.object(self.v, "platform", return_value={"identity": (self.server.server_port, "/identity")}), \
                contextlib.redirect_stdout(out):
            try:
                self.v.preflight("007-x")
                return 0, out.getvalue()
            except SystemExit as e:
                return e.code, out.getvalue()

    def test_callee_answering_403_is_only_a_note(self):
        # The probe sends no user: a callee that checks the user's authorities says 403 to a
        # trusted caller too, so 403 must not block; the verifier's real flow decides.
        Callee.TRUSTED = "UI.Identity"
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                code, out = self.preflight(self.c2)
        finally:
            Callee.TRUSTED = "Profile.Identity"
        self.assertEqual(0, code)
        self.assertEqual("PREFLIGHT: OK\n", out)
        self.assertIn("NOTE: identity answers 403 to GET /identity/v1/users/{id} as Profile.Identity", err.getvalue())
        self.assertEqual([("/identity/v1/users/sf-probe", "Profile.Identity")], Callee.seen)

    def test_fresh_container_accepting_the_caller_is_ok(self):
        code, out = self.preflight(self.c2)
        self.assertEqual(0, code)
        self.assertEqual("PREFLIGHT: OK\n", out)

    def test_requires_line_parses_the_probe(self):
        job = load_verify("job")
        spec = self.tmp / "spec.md"
        spec.write_text(f"REQUIRES: identity {self.c1[:9]} GET `/identity/v1/users/{{id}}` (PR #4)\n"
                        f"- REQUIRES: `identity` {self.c2}\n")
        with mock.patch.object(job, "REPO", self.caller):
            reqs = job.spec_requires(spec)
        self.assertEqual([
            {"service": "identity", "commit": self.c1[:9], "probe": "/identity/v1/users/{id}", "note": "PR #4"},
            {"service": "identity", "commit": self.c2, "probe": None, "note": None}], reqs)

class DockerCpusTest(unittest.TestCase):
    def warned(self, cpus):
        v = load_verify()
        out = io.StringIO()
        with mock.patch.object(v, "infra_problems", return_value=[]), \
                mock.patch.object(v, "docker_cpus", return_value=cpus), contextlib.redirect_stdout(out):
            v.preflight()
        return out.getvalue()

    def test_a_small_docker_vm_is_a_warning_not_a_block(self):
        out = self.warned(2)
        self.assertTrue(out.startswith("PREFLIGHT: OK\n"), out)
        self.assertIn("WARN: the Docker engine has 2 CPUs", out)

    def test_four_cpus_or_more_say_nothing(self):
        self.assertEqual("PREFLIGHT: OK\n", self.warned(8))
        self.assertEqual("PREFLIGHT: OK\n", self.warned(None))


class AuthFallbackTest(unittest.TestCase):
    """`verify <job> auth` reaches the login service of this task's run while it runs, and the
    stack's once the run is gone: never another task's run, never an app that stopped."""

    def setUp(self):
        self.v = load_verify()
        lease = {"service": "identity", "task": "svc/001-x", "port": 51001, "project": "sfv-x"}
        self.leases = [(Path("/x"), lease)]

    def url(self, tid, alive=True, listening=True):
        with mock.patch.object(self.v, "leases", return_value=self.leases), \
                mock.patch.object(self.v, "alive", return_value=alive), \
                mock.patch.object(self.v, "port_busy", return_value=listening), \
                mock.patch.object(self.v, "published_ports", return_value=[50002]):
            return self.v.base_url("identity", tid)

    def test_this_tasks_run_while_it_runs(self):
        self.assertEqual("http://localhost:51001", self.url("svc/001-x"))

    def test_the_stack_once_the_run_is_gone(self):
        self.assertEqual("http://localhost:50002", self.url("svc/001-x", alive=False))
        self.assertEqual("http://localhost:50002", self.url("svc/001-x", listening=False))
        self.assertEqual("http://localhost:50002", self.url(None))
        self.assertEqual("http://localhost:50002", self.url("svc/002-other"))


if __name__ == "__main__":
    unittest.main()


class KeycloakInStack(unittest.TestCase):
    """verify.auth keycloak (the default) needs a Keycloak in the stack the check runs in."""

    def setUp(self):
        self.v = load_verify("verify")

    def problems(self, services, auth_cfg=None):
        vcfg = {"infra": []} if auth_cfg is None else {"infra": [], "auth": auth_cfg}
        with mock.patch.object(self.v, "VCFG", vcfg), mock.patch.object(self.v, "INFRA", []), \
                mock.patch.object(self.v, "stack_dir", return_value=Path("/repo")), \
                mock.patch.object(self.v.stack, "compose_files", return_value=["docker-compose.yml"]), \
                mock.patch.object(self.v, "stack_config", return_value={"services": services}), \
                mock.patch.object(self.v, "running_services", return_value=set()), \
                mock.patch.object(self.v.subprocess, "run", return_value=mock.Mock(returncode=0)):
            return self.v.infra_problems()

    def test_keycloak_without_one_in_the_stack_blocks(self):
        problems = self.problems({"postgres": {"image": "postgres:17"}})
        self.assertEqual(len(problems), 1)
        self.assertIn("runs no Keycloak", problems[0])

    def test_keycloak_in_the_stack_is_fine(self):
        self.assertEqual(self.problems({"auth": {"image": "quay.io/keycloak/keycloak:24.0.5"}}), [])

    def test_a_keycloak_url_is_fine_without_one_in_the_stack(self):
        self.assertEqual(self.problems({"postgres": {}}, {"provider": "keycloak", "url": "http://kc:8080"}), [])

    def test_the_projects_own_login_needs_no_keycloak(self):
        auth_cfg = {"provider": "token-endpoint", "service": "identity-service", "path": "/v1/auth/token",
                    "users": {"admin": {"username": "admin", "password": "env:ADMIN_PASSWORD"}}}
        self.assertEqual(self.problems({"postgres": {}}, auth_cfg), [])
