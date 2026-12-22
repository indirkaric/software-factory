#!/usr/bin/env python3
"""The Maven modules of a multi-module repo, for checks.sh and `job reserve` (imported or run).

Usage (in the repo or worktree):
  modules.py roots              the source roots, one per line: "" (the repo root) and every module
  modules.py select             the `-pl` list of the modules the branch changed, or nothing when
                                checks.sh must build everything
  modules.py poms               every pom.xml: the root one and each module's

A module is a folder the root pom.xml (or a module's own pom.xml, nested) lists under <modules>.
A single-module repo has no modules: roots prints "" alone and select prints nothing.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

# Changed files outside every module that never change what Maven builds.
NO_BUILD = re.compile(r"(\.md$|^factory/|^\.github/|^\.claude/|^docs/|^\.gitignore$|^\.worktrees/)")


def modules(root=Path(".")):
    """Module folders relative to root ("a", "services/b"), nested modules included."""
    found, todo = [], [""]
    while todo:
        rel = todo.pop(0)
        pom = root / rel / "pom.xml"
        if not pom.is_file():
            continue
        text = re.sub(r"<!--.*?-->", "", pom.read_text(encoding="utf-8"), flags=re.S)
        for block in re.findall(r"<modules>(.*?)</modules>", text, re.S):
            for name in re.findall(r"<module>\s*([^<\s]+)\s*</module>", block):
                path = (Path(rel) / name).as_posix().removesuffix("/pom.xml").strip("/")
                if path not in found and (root / path / "pom.xml").is_file():
                    found.append(path)
                    todo.append(path)
    return found


def roots(root=Path(".")):
    """"" for the repo root, then "<module>/" for each module: prefixes of src/main/java etc."""
    return [""] + [m + "/" for m in modules(root)]


def module_of(path, mods):
    """The innermost module a repo-relative path lies in, or None."""
    hits = [m for m in mods if path.startswith(m + "/")]
    return max(hits, key=len) if hits else None


def changed_files(base):
    """Files this branch changed against origin/<base>, plus uncommitted and untracked ones;
    None when there is no merge base (a fresh repo: build everything)."""
    mb = subprocess.run(["git", "merge-base", "HEAD", f"origin/{base}"], capture_output=True, text=True)
    if mb.returncode != 0:
        return None
    out = []
    for cmd in (["git", "diff", "--name-only", mb.stdout.strip()],
                ["git", "ls-files", "--others", "--exclude-standard"]):
        out += subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.split()
    return sorted(set(out))


def select(changed, mods):
    """The changed modules, or None for a full build: no modules, nothing known to have changed,
    or a change outside every module that can change the build (the root pom.xml, .mvn/...)."""
    if not mods or not changed:
        return None
    picked = set()
    for f in changed:
        m = module_of(f, mods)
        if m is not None:
            picked.add(m)
        elif not NO_BUILD.search(f):
            return None
    return sorted(picked) or None


def base_branch():
    config = Path(__file__).resolve().parents[1] / "config.json"
    try:
        return json.loads(config.read_text())["base_branch"]
    except (OSError, ValueError, KeyError):
        return "main"


def main(argv):
    if argv == ["roots"]:
        print("\n".join(roots()))
    elif argv == ["poms"]:
        print("\n".join(r + "pom.xml" for r in roots() if Path(r + "pom.xml").is_file()))
    elif argv == ["select"]:
        picked = select(changed_files(base_branch()), modules())
        print(",".join(picked) if picked else "")
    else:
        sys.exit(__doc__.strip())


if __name__ == "__main__":
    main(sys.argv[1:])
