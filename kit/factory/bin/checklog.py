#!/usr/bin/env python3
"""Why did checks.sh fail? Reads its output (checks.log) for the gate and the builder (imported or run).

Usage: checklog.py <checks.log>     print the `## Cause` section

cause(log) finds the failing Maven modules (reactor summary), the failing test classes, the first
root `Caused by:`, compile and checkstyle errors, pytest failures and the factory's own `checks:`
failures. environment(log) is the matched line when the failure is the environment's
(Testcontainers or Docker could not start a container) and no test assertion, compile error or
checkstyle violation failed: the gate runs such a build once more instead of failing the branch.
"""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ENVIRONMENT = re.compile(
    r"ContainerLaunchException|Could not connect to Ryuk|Timed out waiting for container port"
    r"|Ryuk.*\b404\b|\b404\b.*[Rr]yuk|Could not find a valid Docker environment"
    r"|Container startup failed|DockerClientProviderStrategy.*(failed|not available)"
    r"|java\.net\.ConnectException: Connection refused|Connection to localhost:\d+ refused"
    r"|No such container")
REAL_FAILURE = re.compile(
    r"<<< FAILURE!|COMPILATION ERROR|AssertionError|AssertionFailedError|ComparisonFailure"
    r"|Checkstyle violations?|^\s*E\s+assert |^FAILED .*(assert|Error)", re.M)
REACTOR = re.compile(r"^\[INFO\] (\S.*?) [. ]{2,}\s*(FAILURE)\b")
TESTS = re.compile(r"Tests run:.*<<< (FAILURE|ERROR)!\s*[-–]+\s*in\s+(\S+)")
CAUSED = re.compile(r"^\s*Caused by:\s*(.*)")
FRAME = re.compile(r"^\s*(at |\.\.\. \d+ more|Suppressed:|\[ERROR\]\s+at )")
COMPILE = re.compile(r"^\[ERROR\] (/\S+\.java:\[\d+,\d+\].*)")
CHECKSTYLE = re.compile(r"^\[(?:WARN|ERROR)\]\s+(\S+\.java:\d+(?::\d+)?: .*\[\w+\])\s*$")
PYTEST = re.compile(r"^(FAILED|ERROR) (\S+.*)")
MAVEN_GOAL = re.compile(r"^\[ERROR\] (Failed to execute goal .*)")
MAX = 8


def _clip(text, n=300):
    text = text.strip()
    return text if len(text) <= n else text[:n] + "…"


def _first(pattern, lines, group=1, limit=MAX):
    out = []
    for line in lines:
        if (m := pattern.search(line)) and _clip(m.group(group)) not in out:
            out.append(_clip(m.group(group)))
            if len(out) == limit:
                break
    return out


def root_cause(lines):
    """The deepest `Caused by:` of the first exception chain."""
    deepest = None
    for line in lines:
        if (m := CAUSED.match(line)):
            deepest = m.group(1)
        elif deepest and not FRAME.match(line) and line.strip():
            break
    return _clip(deepest) if deepest else None


def environment(log):
    if REAL_FAILURE.search(log):
        return None
    return next((_clip(l) for l in log.splitlines() if ENVIRONMENT.search(l)), None)


def cause(log):
    """Markdown bullets for checks.md's `## Cause`; empty when nothing is recognised."""
    lines = log.splitlines()
    out = []
    if (env := environment(log)):
        out.append(f"**environment**: a container or Docker failed to start, no test failed: `{env}`")
    if (mods := _first(REACTOR, lines)):
        out.append("Failing modules: " + ", ".join(f"`{m}`" for m in mods))
    if (tests := _first(TESTS, lines, group=2)):
        out.append("Failing test classes: " + ", ".join(f"`{t}`" for t in tests))
    if (root := root_cause(lines)):
        out.append(f"Root cause: `{root}`")
    for label, pattern, group in (("Compile error", COMPILE, 1), ("Checkstyle", CHECKSTYLE, 1),
                                  ("pytest", PYTEST, 0)):
        out += [f"{label}: `{hit}`" for hit in _first(pattern, lines, group, limit=5)]
    if not out and (goal := _first(MAVEN_GOAL, lines, limit=1)):
        out.append(f"Maven: `{goal[0]}`")
    # The factory's own checks exit with their message last (ok lines end in a count: "(3 files)").
    last = next((l for l in reversed(lines) if l.strip() and not l.startswith(" ")), "")
    if last.startswith("checks: ") and not last.endswith(")"):
        out.append(f"Factory check: `{_clip(last)}`")
    return out


def checks_sha(factory):
    """What the checks are: a run is reused only while checks.sh and config.json stay the same."""
    h = hashlib.sha1()
    for f in (factory / "checks.sh", factory / "checks-python.sh", factory / "config.json"):
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()


def finished(worktree, factory):
    """The builder's finished background run (factory/bin/checks) for the worktree's current state
    (same commit, clean tree, same checks) as {"code", "log", "seconds"}, or None."""
    def g(*args):
        return subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True).stdout.strip()
    d = Path(g("rev-parse", "--absolute-git-dir") or "/nonexistent")
    try:
        run = json.loads((d / "factory-checks.json").read_text())
        code = int((d / "factory-checks.exit").read_text().strip())
        log = (d / "factory-checks.log").read_text(errors="replace")
    except (OSError, ValueError):
        return None
    if (run.get("commit") != g("rev-parse", "HEAD") or not run.get("clean") or g("status", "--porcelain")
            or run.get("checks") != checks_sha(factory)):
        return None
    return {"code": code, "log": log, "seconds": int((d / "factory-checks.exit").stat().st_mtime - run["started"])}


def section(log):
    bullets = cause(log)
    return "## Cause\n" + ("\n".join(f"- {b}" for b in bullets) if bullets
                           else "Not recognised; see the log below.") + "\n"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__.strip())
    print(section(open(sys.argv[1], encoding="utf-8", errors="replace").read()), end="")
