"""Where another service's git clone is, for job and verify (imported, not run).

A service name resolves, in this order, to:
  1. config.json `services` → {"<name>": "<path>" | "github:<owner>/<repo>" | "<owner>/<repo>"
     | "https://github.com/<owner>/<repo>"}
  2. a git repo next to this one (<parent>/<name>), or under one of config.json `service_roots`
  3. GitHub: <config.json github_owner, default the owner of this repo's origin>/<name>, cloned
     once (partial clone, blobs fetched on demand) into ~/.cache/software-factory/repos/<owner>/<repo>
     and fetched after that. A clone there is a normal clone: the factory may run a job in it.
None when nothing matches (no such folder and no such GitHub repo).
"""

import fcntl
import os
import re
import subprocess
from pathlib import Path

CACHE = Path(os.environ.get("SF_REPO_CACHE", Path.home() / ".cache/software-factory/repos"))
NAME = re.compile(r"[a-z0-9][a-z0-9._-]*", re.I)
GITHUB = re.compile(r"^(?:github:|https://github\.com/|git@github\.com:)?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def _run(cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def origin_owner(repo):
    url = _run(["git", "remote", "get-url", "origin"], cwd=repo).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+)/", url)
    return m.group(1) if m else None


def where(name, repo, config):
    """("path", Path) or ("github", "owner/repo") for a service name, or None."""
    if not NAME.fullmatch(name or ""):
        return None
    value = (config.get("services") or {}).get(name)
    if value:
        m = GITHUB.match(value)
        if m and not value.startswith(("/", "~", ".")):
            return "github", f"{m.group(1)}/{m.group(2)}"
        p = Path(os.path.expanduser(value))
        return "path", (p if p.is_absolute() else repo / p).resolve()
    for root in [repo.parent, *[Path(os.path.expanduser(r)) for r in config.get("service_roots") or []]]:
        if (root / name / ".git").exists():
            return "path", (root / name).resolve()
    owner = config.get("github_owner") or origin_owner(repo)
    return ("github", f"{owner}/{name}") if owner else None


def locate(name, repo, config, fetch=True):
    """The local clone of a service (cloned from GitHub into the cache when needed), or None."""
    found = where(name, repo, config)
    if not found:
        return None
    kind, value = found
    if kind == "path":
        return value if (value / ".git").exists() else None
    dest = CACHE / value
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(CACHE / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # two sessions never clone the same repo at once
        if (dest / ".git").exists():
            if fetch:
                _run(["git", "fetch", "-q", "origin"], cwd=dest)
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        res = _run(["gh", "repo", "clone", value, str(dest), "--", "-q", "--filter=blob:none"])
        if res.returncode != 0:
            return None
        _run(["git", "remote", "set-head", "origin", "--auto"], cwd=dest)
        return dest


def is_service(path):
    """A repo the factory builds: Maven (Java/Spring Boot) or pyproject.toml (Python/FastAPI)."""
    return (path / "pom.xml").exists() or (path / "pyproject.toml").exists()


def language(path):
    """java or python, from the build file at the repo root."""
    return "python" if (path / "pyproject.toml").exists() and not (path / "pom.xml").exists() else "java"


def known(repo, config):
    """Service names the factory can find without asking GitHub: config.json `services`, git
    repos with a pom.xml (or a pyproject.toml) next to this one or under `service_roots`, and clones
    already cached."""
    out = set(config.get("services") or {})
    for root in [repo.parent, *[Path(os.path.expanduser(r)) for r in config.get("service_roots") or []]]:
        if root.is_dir():
            out |= {p.name for p in root.iterdir() if (p / ".git").exists() and is_service(p)}
    if CACHE.is_dir():
        out |= {p.name for p in CACHE.glob("*/*") if is_service(p)}
    return sorted(out - {repo.name})
