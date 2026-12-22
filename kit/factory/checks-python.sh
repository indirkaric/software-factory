#!/usr/bin/env bash
# The checks of a Python/FastAPI service (run by checks.sh when there is a pyproject.toml and no
# pom.xml), with the job's worktree as the working directory. Exit 0 only when the branch is fit
# to review. Same rules as checks.sh: deterministic, nothing that rewrites tracked files.
#
# The venv lives in the worktree (.venv, git-ignored) and is reinstalled only when pyproject.toml
# changes. The coverage floor (80 %) is passed here, so a branch can't lower it in pyproject.toml.
set -euo pipefail

FACTORY="$(cd "$(dirname "$0")" && pwd)"
PY="${FACTORY_PYTHON:-python3}"
LOCK="$(git rev-parse --absolute-git-dir)/factory-python.lock"

# One run at a time per worktree (the builder, its Stop hook and the gate share it).
exec 9>"$LOCK"
flock -n 9 || { echo "checks: another check runs in this worktree; waiting for it" >&2; flock 9; }

want="$(sha1sum pyproject.toml | cut -d' ' -f1)"
if [[ ! -x .venv/bin/python || "$(cat .venv/.factory-deps 2>/dev/null)" != "$want" ]]; then
  echo "checks: installing dependencies into .venv"
  [[ -x .venv/bin/python ]] || "$PY" -m venv .venv
  .venv/bin/pip install -q --disable-pip-version-check -e ".[dev]"
  echo "$want" > .venv/.factory-deps
fi

.venv/bin/ruff check .
.venv/bin/ruff format --check .
# One test run at a time on this Docker host, whatever the job (Testcontainers time out otherwise).
DOCKER_LOCK="${XDG_CACHE_HOME:-$HOME/.cache}/software-factory/docker.lock"
mkdir -p "$(dirname "$DOCKER_LOCK")"
exec 8>"$DOCKER_LOCK"
flock -n 8 || { echo "checks: another job's checks use Docker; waiting for the Docker lock" >&2; flock 8; }
.venv/bin/pytest -p no:cacheprovider --cov=app --cov-report=term-missing --cov-fail-under=80
flock -u 8

# Tests ship with the code: every module with logic the branch adds under app/ needs its
# tests/test_<module>.py (anywhere under tests/). Package markers, schemas, models and settings
# carry no logic of their own.
"$PY" - "$FACTORY/config.json" <<'PY'
import json, subprocess, sys
from pathlib import Path
base = json.load(open(sys.argv[1], encoding="utf-8")).get("base_branch", "main")
mb = subprocess.run(["git", "merge-base", "HEAD", f"origin/{base}"], capture_output=True, text=True)
if mb.returncode != 0:
    sys.exit(0)  # no base to compare with (a fresh repo): nothing was added on a branch
added = subprocess.run(["git", "diff", "--name-only", "--diff-filter=A", mb.stdout.strip(), "HEAD",
                        "--", "app"], capture_output=True, text=True, check=True).stdout.split()
data = {"__init__.py", "config.py", "main.py", "db.py"}
tests = {p.name for p in Path("tests").rglob("test_*.py")} if Path("tests").is_dir() else set()
missing = [f for f in added if f.endswith(".py") and Path(f).name not in data
           and not {"schemas", "models"} & set(Path(f).parts) and f"test_{Path(f).name}" not in tests]
if missing:
    sys.exit("checks: modules added without their test (tests/test_<module>.py):\n"
             + "\n".join(f"  {f}" for f in missing))
print(f"checks: every added module with logic has a test ({len(added)} added files)")
PY
