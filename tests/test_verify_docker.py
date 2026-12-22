"""verify up/down for real, in Docker: a repo that is its own stack (Postgres + two services that
call each other), the job changes one of them. Slow; runs only with SF_DOCKER_TESTS=1.

Run: SF_DOCKER_TESTS=1 python3 -m unittest tests.test_verify_docker
"""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "kit/factory"

HANDLER = """#!/bin/sh
v="%s"
read -r method path _
case "$path" in
  /health) body="UP" ;;
  /db) body=$(psql "$DATABASE_URL" -tAc 'select current_database()' 2>&1) ;;
  /worker) body=$(wget -qO- "$WORKER_URL/ping" 2>&1) ;;
  /ping) body="pong $v" ;;
  *) body="$v" ;;
esac
printf 'HTTP/1.0 200 OK\\r\\nContent-Type: text/plain\\r\\nContent-Length: %%s\\r\\n\\r\\n%%s' "${#body}" "$body"
"""

DOCKERFILE = """FROM postgres:16-alpine
COPY handler.sh /handler.sh
RUN chmod +x /handler.sh
ENTRYPOINT []
CMD ["nc", "-lk", "-p", "8000", "-e", "/handler.sh"]
"""

COMPOSE = """name: %s
services:
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: postgres
    volumes:
      - ./initdb:/docker-entrypoint-initdb.d:ro
    ports: ["${DB_PORT}:5432"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 2s
      retries: 30
  api:
    build: ./api
    environment:
      DATABASE_URL: postgresql://shop_app:shop_app@db:5432/shop
      WORKER_URL: http://worker:8000
    depends_on:
      db:
        condition: service_healthy
    ports: ["8000"]
    healthcheck:
      test: ["CMD-SHELL", "wget -qO- http://localhost:8000/health"]
      interval: 2s
      retries: 30
  worker:
    build: ./worker
    ports: ["8000"]
    healthcheck:
      test: ["CMD-SHELL", "wget -qO- http://localhost:8000/health"]
      interval: 2s
      retries: 30
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(*cmd, cwd=None, env=None, check=True):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"{' '.join(map(str, cmd))} failed:\n{r.stdout}\n{r.stderr}")
    return r


def get(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return r.read().decode().strip()


@unittest.skipUnless(os.environ.get("SF_DOCKER_TESTS") == "1" and shutil.which("docker"), "SF_DOCKER_TESTS=1")
class OwnStackInDocker(unittest.TestCase):
    COMPOSE = COMPOSE
    PG_USER = "postgres"

    def setUp(self):
        # under home: a Docker VM (Rancher Desktop, Docker Desktop) shares it, often not /tmp
        base = Path.home() / ".cache/software-factory/tests"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=base))
        self.tmp.chmod(0o755)  # the containers' users read the bind-mounted init scripts
        self.name = f"sftest{os.getpid()}"
        repo = self.repo = self.tmp / "shop"
        for app in ("api", "worker"):
            (repo / app).mkdir(parents=True)
            (repo / app / "Dockerfile").write_text(DOCKERFILE)
            (repo / app / "handler.sh").write_text(HANDLER % f"{app}-v1")
        (repo / "initdb").mkdir()
        (repo / "initdb/01.sql").write_text("CREATE ROLE shop_app LOGIN PASSWORD 'shop_app';\n"
                                            "CREATE DATABASE shop OWNER shop_app;\n")
        (repo / "docker-compose.yml").write_text(self.COMPOSE % self.name)
        (repo / ".gitignore").write_text(".env\n/factory/\n/.worktrees/\n")
        (repo / ".env").write_text(f"DB_PORT={free_port()}\n")
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        run("git", "init", "-q", "-b", "main", cwd=repo)
        run(*g, "add", "-A", cwd=repo)
        run(*g, "commit", "-q", "-m", "shop", cwd=repo)
        run("git", "clone", "-q", "--bare", str(repo), str(self.tmp / "origin.git"))
        run("git", "remote", "add", "origin", str(self.tmp / "origin.git"), cwd=repo)
        run("git", "fetch", "-q", "origin", cwd=repo)
        # the job: changes api only
        wt = self.wt = repo / ".worktrees/001-x"
        run("git", "worktree", "add", "-q", "-b", "factory/001-x", str(wt), "origin/main", cwd=repo)
        (wt / "api/handler.sh").write_text(HANDLER % "api-v2")
        run(*g, "commit", "-q", "-am", "api v2", cwd=wt)
        shutil.copytree(KIT, repo / "factory", ignore=shutil.ignore_patterns("__pycache__"))
        cfg = json.loads((repo / "factory/config.json").read_text())
        cfg["verify"].update({"infra": ["db"], "auth": {"provider": "none"}, "boot_seconds": 120})
        (repo / "factory/config.json").write_text(json.dumps(cfg))
        jd = repo / "factory/jobs/001-x"
        jd.mkdir(parents=True)
        (jd / "job.json").write_text(json.dumps({"id": "001-x", "stage": "verify", "round": 1, "worktree": str(wt)}))
        self.env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "cache")}
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.verify("gc", check=False)
        run("docker", "compose", "-p", self.name, "down", "-v", "--remove-orphans", cwd=self.repo, check=False)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def verify(self, *args, check=True):
        return run(str(self.repo / "factory/bin/verify"), *args, cwd=self.repo, env=self.env, check=check)

    def test_up_runs_the_branch_next_to_real_infra_and_down_cleans_up(self):
        self.assertIn("PREFLIGHT: OK", self.verify("preflight").stdout)
        out = self.verify("001-x", "up").stdout
        self.assertIn("HEALTH: UP", out)
        apps = {line.split()[1]: line.split() for line in out.splitlines() if line.startswith("APP: ")}
        self.assertEqual({"api", "worker"}, set(apps))
        self.assertEqual("changed", apps["api"][2])
        self.assertEqual("callee", apps["worker"][2])
        api = apps["api"][3]
        self.assertEqual("api-v2", get(api + "/"), "the job branch's code runs")
        self.assertEqual("sfv_shop_001_x", get(api + "/db"), "its own empty database in the stack's Postgres")
        self.assertEqual("pong worker-v1", get(api + "/worker"), "the real callee, reached by its compose name")
        self.assertEqual("X-Factory-Check: admin", self.verify("001-x", "auth", "admin").stdout.strip())
        dbs = run("docker", "compose", "-p", self.name, "exec", "-T", "db", "psql", "-U", self.PG_USER, "-d", "postgres", "-tAc",
                  "select datname from pg_database", cwd=self.repo).stdout.split()
        self.assertIn("sfv_shop_001_x", dbs)
        self.verify("001-x", "down")
        net = run("docker", "network", "ls", "-q", "--filter", "label=sf.task", check=False).stdout
        self.assertNotIn("sfv-", run("docker", "ps", "--format", "{{.Names}}").stdout)
        self.assertEqual("", run("docker", "network", "ls", "--filter", "name=sfv-shop", "-q").stdout.strip(), net)
        running = run("docker", "compose", "-p", self.name, "ps", "--status", "running", "--services",
                      cwd=self.repo, check=False).stdout.split()
        self.assertEqual([], running, "the infra the factory started stops with the last down")

    def test_restart_gives_one_app_a_value_the_flow_created(self):
        self.assertIn("HEALTH: UP", self.verify("001-x", "up", "--arg", "api:CLIENT_KEY=placeholder").stdout)
        worker = [l for l in self.verify("ps").stdout.splitlines() if "worker" in l]
        out = self.verify("001-x", "restart", "api", "--arg", "CLIENT_KEY=real-key").stdout
        self.assertIn("HEALTH: UP", out)
        cid = run("docker", "ps", "-q", "--filter", "label=com.docker.compose.service=api",
                  "--filter", "label=sf.task").stdout.split()[0]
        self.assertEqual("real-key", run("docker", "exec", cid, "printenv", "CLIENT_KEY").stdout.strip())
        self.assertEqual(worker, [l for l in self.verify("ps").stdout.splitlines() if "worker" in l],
                         "the other apps keep running untouched")
        api = [l for l in out.splitlines() if l.startswith("APP: api")][0].split()[3]
        self.assertEqual("api-v2", get(api + "/"))
        self.verify("001-x", "down")

    def test_fault_causes_a_real_outage_and_down_lifts_it(self):
        out = self.verify("001-x", "up").stdout
        api = [l for l in out.splitlines() if l.startswith("APP: api")][0].split()[3]
        self.assertIn("FAULT: worker (run) stop", self.verify("001-x", "fault", "worker", "stop").stdout)
        self.assertNotIn("pong", get(api + "/worker"), "the callee is really down")
        self.verify("gc")
        self.assertIn("worker", self.verify("ps").stdout, "gc keeps an app stopped on purpose")
        self.assertIn("(lifted)", self.verify("001-x", "fault", "worker", "start").stdout)
        self.assertEqual("pong worker-v1", get(api + "/worker"))
        self.assertIn("FAULT: db (stack) pause", self.verify("001-x", "fault", "db", "pause").stdout)
        self.assertIn("db: unpause (fault lifted)", self.verify("001-x", "down").stdout)
        paused = run("docker", "compose", "-p", self.name, "ps", "--status", "paused", "--services",
                     cwd=self.repo, check=False).stdout.split()
        self.assertEqual([], paused)

    def test_a_service_without_a_dockerfile_is_not_runnable(self):
        (self.wt / "api/Dockerfile").unlink()
        run("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-am", "no dockerfile", cwd=self.wt)
        r = self.verify("001-x", "up", check=False)
        self.assertEqual(4, r.returncode, r.stderr)
        self.assertIn("UP: NOT RUNNABLE api has no Dockerfile", r.stdout)


@unittest.skipUnless(os.environ.get("SF_DOCKER_TESTS") == "1" and shutil.which("docker"), "SF_DOCKER_TESTS=1")
class ProfiledOwnStackInDocker(OwnStackInDocker):
    """The apps sit under a compose profile (a plain `docker compose up` starts only the infra):
    the check still finds and boots them."""
    COMPOSE = COMPOSE.replace("  api:\n", "  api:\n    profiles: [services]\n") \
                     .replace("  worker:\n", "  worker:\n    profiles: [services]\n")



@unittest.skipUnless(os.environ.get("SF_DOCKER_TESTS") == "1" and shutil.which("docker"), "SF_DOCKER_TESTS=1")
class OwnAdminUserInDocker(OwnStackInDocker):
    """The stack's Postgres has its own admin user (POSTGRES_USER), not the image's `postgres`:
    verify takes it from the compose environment, with no verify.postgres in config.json."""
    PG_USER = "shop_admin"
    COMPOSE = COMPOSE.replace("      POSTGRES_PASSWORD: postgres\n",
                              "      POSTGRES_USER: shop_admin\n      POSTGRES_PASSWORD: postgres\n", 1) \
                     .replace("pg_isready -U postgres", "pg_isready -U shop_admin", 1)


MAIL = """  mail:
    image: postgres:16-alpine
    entrypoint: ["sleep", "3600"]
    volumes:
      - ./infra/mail.conf:/mail.conf:ro
"""
CACHE = """  cache:
    image: postgres:16-alpine
    entrypoint: ["sleep", "3600"]
    volumes:
      - ./infra/cache.conf:/cache.conf:ro
"""


@unittest.skipUnless(os.environ.get("SF_DOCKER_TESTS") == "1" and shutil.which("docker"), "SF_DOCKER_TESTS=1")
class BranchInfraInDocker(OwnStackInDocker):
    """The job adds an infra service (cache), changes a file another one mounts (mail) and the
    api leaves a secret blank: up starts both from the branch in the stack's project, gives the
    api a test value; `fault stack:worker` stops the stack's own worker; down puts it all back."""
    COMPOSE = COMPOSE.replace("  api:\n", MAIL + "  api:\n", 1) \
                     .replace("      WORKER_URL: http://worker:8000\n",
                              "      WORKER_URL: http://worker:8000\n      API_SECRET: ${API_SECRET:-}\n", 1)

    @unittest.skip("covered by OwnStackInDocker")
    def test_up_runs_the_branch_next_to_real_infra_and_down_cleans_up(self):
        pass

    @unittest.skip("covered by OwnStackInDocker")
    def test_restart_gives_one_app_a_value_the_flow_created(self):
        pass

    @unittest.skip("covered by OwnStackInDocker")
    def test_fault_causes_a_real_outage_and_down_lifts_it(self):
        pass

    @unittest.skip("covered by OwnStackInDocker")
    def test_a_service_without_a_dockerfile_is_not_runnable(self):
        pass

    def stack(self, *args, check=True):
        return run("docker", "compose", *args, cwd=self.repo, check=check)

    def in_stack(self, svc, *cmd):
        cid = run("docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={self.name}",
                  "--filter", f"label=com.docker.compose.service={svc}").stdout.split()
        return run("docker", "exec", cid[0], *cmd).stdout.strip() if cid else None

    def test_branch_infra_starts_from_the_worktree_and_down_restores_the_stack(self):
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        (self.repo / "infra").mkdir()
        (self.repo / "infra/mail.conf").write_text("mail v1\n")
        run(*g, "add", "-A", cwd=self.repo)
        run(*g, "commit", "-q", "-m", "mail", cwd=self.repo)
        run("git", "push", "-q", "origin", "main", cwd=self.repo)
        run("git", "fetch", "-q", "origin", cwd=self.repo)
        run(*g, "rebase", "-q", "origin/main", cwd=self.wt)
        (self.wt / "infra/mail.conf").write_text("mail v2\n")
        (self.wt / "infra/cache.conf").write_text("cache v1\n")
        (self.wt / "docker-compose.yml").write_text(self.COMPOSE.replace("  api:\n", CACHE + "  api:\n", 1) % self.name)
        run(*g, "add", "-A", cwd=self.wt)
        run(*g, "commit", "-q", "-m", "cache and mail", cwd=self.wt)
        self.stack("up", "-d", "mail", "worker")  # the stack runs mail and its own worker
        pre = self.verify("preflight", "001-x").stdout
        self.assertIn("BRANCH-INFRA: cache added", pre)
        self.assertIn("BRANCH-INFRA: mail changed", pre)
        out = self.verify("001-x", "up").stdout
        self.assertIn("HEALTH: UP", out)
        self.assertIn("GENERATED: api API_SECRET", out)
        self.assertEqual("mail v2", self.in_stack("mail", "cat", "/mail.conf"), "the branch's file")
        self.assertEqual("cache v1", self.in_stack("cache", "cat", "/cache.conf"), "the branch's new service")
        cid = run("docker", "ps", "-q", "--filter", "label=com.docker.compose.service=api",
                  "--filter", "label=sf.task").stdout.split()[0]
        self.assertTrue(run("docker", "exec", cid, "printenv", "API_SECRET").stdout.strip().startswith("sfv-test-"))
        api = [l for l in out.splitlines() if l.startswith("APP: api")][0].split()[3]
        self.assertIn("FAULT: stack:worker (stack) stop", self.verify("001-x", "fault", "stack:worker", "stop").stdout)
        running = self.stack("ps", "--status", "running", "--services").stdout.split()
        self.assertNotIn("worker", running, "the stack's own worker is down")
        self.assertEqual("pong worker-v1", get(api + "/worker"), "the run's worker is untouched")
        self.assertIn("FAULT: stack:cache (stack) pause", self.verify("001-x", "fault", "stack:cache", "pause").stdout)
        down = self.verify("001-x", "down").stdout
        self.assertIn("stack:worker: start (fault lifted)", down)
        self.assertIn("cache: removed", down)
        self.assertIn("mail: restored", down)
        self.assertIsNone(self.in_stack("cache", "true"), "the added service is gone")
        self.assertEqual("mail v1", self.in_stack("mail", "cat", "/mail.conf"), "the stack's own file again")
        self.assertIn("worker", self.stack("ps", "--status", "running", "--services").stdout.split())


DEV_COMPOSE = """name: %s
services:
  db:
    image: postgres:16-alpine
    environment:
      POSTGRES_PASSWORD: postgres
    volumes:
      - ./initdb:/docker-entrypoint-initdb.d:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 2s
      retries: 30
  billing:
    build: ../billing
    environment:
      DATABASE_URL: postgresql://shop_app:shop_app@db:5432/shop
    depends_on:
      db:
        condition: service_healthy
    ports: ["8000"]
    healthcheck:
      test: ["CMD-SHELL", "wget -qO- http://localhost:8000/health"]
      interval: 2s
      retries: 30
  shop-ui:
    build: ../shop-ui
    environment:
      WORKER_URL: http://billing:8000
    ports: ["8000"]
    healthcheck:
      test: ["CMD-SHELL", "wget -qO- http://localhost:8000/health"]
      interval: 2s
      retries: 30
"""


@unittest.skipUnless(os.environ.get("SF_DOCKER_TESTS") == "1" and shutil.which("docker"), "SF_DOCKER_TESTS=1")
class DevRepoInDocker(OwnStackInDocker):
    """The service's block lives in a separate development repo; a service calling it runs too."""

    @unittest.skip("restart doesn't depend on the layout; the own-stack classes cover it")
    def test_restart_gives_one_app_a_value_the_flow_created(self):
        pass

    @unittest.skip("fault doesn't depend on the layout; the own-stack classes cover it")
    def test_fault_causes_a_real_outage_and_down_lifts_it(self):
        pass

    def setUp(self):
        base = Path.home() / ".cache/software-factory/tests"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=base))
        self.tmp.chmod(0o755)
        self.name = f"sfdev{os.getpid()}"
        g = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        for svc in ("billing", "shop-ui"):
            r = self.tmp / svc
            r.mkdir()
            (r / "Dockerfile").write_text(DOCKERFILE)
            (r / "handler.sh").write_text(HANDLER % f"{svc}-v1")
            (r / ".gitignore").write_text("/factory/\n/.worktrees/\n")
            run("git", "init", "-q", "-b", "main", cwd=r)
            run(*g, "add", "-A", cwd=r)
            run(*g, "commit", "-q", "-m", svc, cwd=r)
            run("git", "clone", "-q", "--bare", str(r), str(self.tmp / f"{svc}.git"))
            run("git", "remote", "add", "origin", str(self.tmp / f"{svc}.git"), cwd=r)
            run("git", "fetch", "-q", "origin", cwd=r)
            run("git", "remote", "set-head", "origin", "main", cwd=r)
        dev = self.dev = self.tmp / "development"
        (dev / "initdb").mkdir(parents=True)
        (dev / "initdb/01.sql").write_text("CREATE ROLE shop_app LOGIN PASSWORD 'shop_app';\n"
                                           "CREATE DATABASE shop OWNER shop_app;\n")
        (dev / "docker-compose.yml").write_text(DEV_COMPOSE % self.name)
        repo = self.repo = self.tmp / "billing"
        wt = self.wt = repo / ".worktrees/001-x"
        run("git", "worktree", "add", "-q", "-b", "factory/001-x", str(wt), "origin/main", cwd=repo)
        (wt / "handler.sh").write_text(HANDLER % "billing-v2")
        run(*g, "commit", "-q", "-am", "billing v2", cwd=wt)
        shutil.copytree(KIT, repo / "factory", ignore=shutil.ignore_patterns("__pycache__"))
        cfg = json.loads((repo / "factory/config.json").read_text())
        cfg["verify"].update({"infra": ["db"], "auth": {"provider": "none"}, "boot_seconds": 120,
                              "dev_dir": str(dev)})
        (repo / "factory/config.json").write_text(json.dumps(cfg))
        jd = repo / "factory/jobs/001-x"
        jd.mkdir(parents=True)
        (jd / "job.json").write_text(json.dumps({"id": "001-x", "stage": "verify", "round": 1, "worktree": str(wt)}))
        self.env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "cache")}
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.verify("gc", check=False)
        run("docker", "compose", "-p", self.name, "down", "-v", cwd=self.dev, check=False)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_up_runs_the_branch_next_to_real_infra_and_down_cleans_up(self):
        out = self.verify("001-x", "up").stdout
        self.assertIn("HEALTH: UP", out)
        apps = {line.split()[1]: line.split() for line in out.splitlines() if line.startswith("APP: ")}
        self.assertEqual({"billing": "changed", "shop-ui": "caller"}, {k: v[2] for k, v in apps.items()})
        self.assertEqual("billing-v2", get(apps["billing"][3] + "/"))
        self.assertEqual("sfv_shop_001_x", get(apps["billing"][3] + "/db"))
        self.assertEqual("shop-ui-v1", get(apps["shop-ui"][3] + "/"), "the caller runs its base branch")
        self.assertEqual("pong billing-v2", get(apps["shop-ui"][3] + "/worker"), "and calls the job's branch")
        self.verify("001-x", "down")
        self.assertNotIn("sfv-", run("docker", "ps", "--format", "{{.Names}}").stdout)
        self.assertEqual(1, run("git", "worktree", "list", "--porcelain", cwd=self.tmp / "shop-ui").stdout
                         .count("worktree "), "the caller's base checkout is gone")

    def test_a_service_without_a_dockerfile_is_not_runnable(self):
        (self.wt / "Dockerfile").unlink()
        run("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-am", "no dockerfile", cwd=self.wt)
        r = self.verify("001-x", "up", check=False)
        self.assertEqual(4, r.returncode, r.stderr)
        self.assertIn("UP: NOT RUNNABLE billing has no Dockerfile", r.stdout)


if __name__ == "__main__":
    unittest.main()
