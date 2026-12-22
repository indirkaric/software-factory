#!/usr/bin/env bash
# The repo's checks. Exit 0 only when the branch is fit to review.
#
# The gate runs this script from the main checkout with the job's worktree as
# the working directory, so a branch can't change the checks it is judged by.
# Keep it deterministic and non-interactive: nothing that rewrites files.
#
# For a service generated from the factory skeleton, `mvn verify` runs the unit
# tests, the JaCoCo coverage gate and checkstyle (see the service's CLAUDE.md).
#
# Offline (-o) by default, like the template. If a job adds a dependency that
# isn't in ~/.m2 yet, the gate fails with "offline mode" in checks.log: run
# `mvn dependency:go-offline` once in that worktree, or set FACTORY_MVN_ONLINE=1
# in the environment of the session that runs /software-factory.
set -euo pipefail

# A Python/FastAPI service (pyproject.toml, no pom.xml): its own checks, then done.
if [[ -f pyproject.toml && ! -f pom.xml ]]; then
  exec bash "$(dirname "$0")/checks-python.sh"
fi

MVN_FLAGS=(-B -ntp)
if [[ "${FACTORY_MVN_ONLINE:-0}" != "1" ]]; then
  MVN_FLAGS+=(-o)
fi

BIN="$(cd "$(dirname "$0")/bin" && pwd)"

# A multi-module repo verifies only the modules the branch changed, what they need (-am) and what
# depends on them (-amd); a change outside every module (the root pom.xml, .mvn/) builds it all.
# CI on GitHub keeps the full build.
SELECTED="$(python3 "$BIN/modules.py" select)"
if [[ -n "$SELECTED" ]]; then
  echo "checks: changed modules only: -pl $SELECTED -am -amd"
  MVN_FLAGS+=(-pl "$SELECTED" -am -amd)
fi

# Each worktree gets its own target/; ~/.m2 is shared and read-mostly. factory/bin/mvn
# waits for any other Maven run in this worktree (the builder's, its hook's) first, then for the
# Docker lock: one full build (Testcontainers) at a time on this host, whatever the job.
FACTORY_DOCKER_LOCK=1 "$BIN/mvn" "${MVN_FLAGS[@]}" clean verify

# Coverage floor: the JaCoCo check must exist and never ask for less than 80 %, so a branch
# can't pass by lowering it (instruction and line coverage, see the skeleton's pom.xml). In a
# multi-module repo it may sit in the root pom.xml or in the modules' ones: all of them are read.
python3 - "$BIN" <<'PY'
import re, sys
sys.path.insert(0, sys.argv[1])
import modules
poms = {p: open(p, encoding="utf-8").read() for p in (r + "pom.xml" for r in modules.roots())}
props = {}
for pom in poms.values():
    if (m := re.search(r"<properties>(.*?)</properties>", pom, re.S)):
        props.update(re.findall(r"<([\w.-]+)>([^<]*)</\1>", m.group(1)))
mins = [props.get(m.group(1), m.group(0)) if m.group(1) else m.group(2) for pom in poms.values()
        for m in re.finditer(r"<minimum>\s*(?:\$\{([\w.-]+)\}|([\d.]+%?))\s*</minimum>", pom)]
every = "".join(poms.values())
if "jacoco-maven-plugin" not in every or "<goal>check</goal>" not in every or not mins:
    sys.exit("checks: pom.xml has no JaCoCo check goal with a <minimum>; services need coverage >= 0.80")
for value in mins:
    ratio = float(value.rstrip("%")) / (100 if value.endswith("%") else 1)
    if ratio < 0.80:
        sys.exit(f"checks: JaCoCo minimum {value} is below 0.80")
print(f"checks: coverage floor ok ({', '.join(mins)})")
PY

# Tests ship with the code: every class with logic the branch adds (service, validator, response
# creator, controller, client, filter, helper) needs its <Class>Test next to it under src/test/java
# (of its own module in a multi-module repo).
python3 - "$BIN" <<'PY'
import re, subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import modules
mb = subprocess.run(["git", "merge-base", "HEAD", f"origin/{modules.base_branch()}"], capture_output=True, text=True)
if mb.returncode != 0:
    sys.exit(0)  # no base to compare with (a fresh repo): nothing was added on a branch
added = subprocess.run(["git", "diff", "--name-only", "--diff-filter=A", mb.stdout.strip(), "HEAD",
                        "--", *(r + "src/main/java" for r in modules.roots())],
                       capture_output=True, text=True, check=True).stdout.split()
logic = re.compile(r"/(service|modules|client|security|util|processor|annotations/validator)/")
data = re.compile(r"(/model/|/I[A-Z]\w*\.java$|package-info\.java$|Constants\.java$)")
def test_of(f):
    root, _, rest = f.partition("src/main/java/")
    return Path(root + "src/test/java/" + rest[:-len(".java")] + "Test.java")
missing = [f for f in added if logic.search(f) and not data.search(f) and not test_of(f).exists()]
if missing:
    sys.exit("checks: classes added without their unit test:\n" + "\n".join(f"  {f}" for f in missing))
print(f"checks: every added class with logic has a test ({len(added)} added files)")
PY

# Liquibase changeset files are numbered (0004-add-x.sql); two jobs built in parallel must not
# both add 0004. `job reserve <job> changeset [<module>]` hands out the numbers; this catches a
# clash after syncing with the base branch. Each module numbers its own changesets.
python3 - "$BIN" <<'PY'
import collections, re, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import modules
dupes, files = [], 0
for root in modules.roots():
    changes = Path(root + "src/main/resources/liquibase/changes")
    nums = collections.defaultdict(list)
    for f in sorted(changes.glob("*")) if changes.is_dir() else []:
        if (m := re.match(r"(\d+)-", f.name)):
            nums[int(m.group(1))].append(f"{root}{f.name}")
    dupes += [names for names in nums.values() if len(names) > 1]
    files += sum(map(len, nums.values()))
if dupes:
    sys.exit("checks: Liquibase changeset numbers used twice (renumber this branch's file and its "
             "changelog.xml include):\n" + "\n".join(f"  {', '.join(n)}" for n in dupes))
print(f"checks: changeset numbers unique ({files} files)")
PY
