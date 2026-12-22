#!/usr/bin/env bash
# Internal, run by `software-factory attach` (the /software-factory skill does
# that first): put the factory's runtime part into a service repo, or upgrade it.
#
#   lib/attach.sh <service repo> <stamp>
#
# Copies kit/factory/ to <repo>/factory/ keeping the repo's config.json choices,
# sets base_branch from origin, keeps factory/, .worktrees/ and CLAUDE.local.md
# out of git through .git/info/exclude (nothing to commit), creates the
# factory labels on GitHub, and downloads the Maven dependencies once (a Python
# service, pyproject.toml without pom.xml: creates .venv and installs it once).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="$(cd "$1" && pwd)"; STAMP="$2"
fail() { echo "attach: $*" >&2; exit 1; }
warn() { echo "attach: warning: $*" >&2; }

[[ "$(git -C "$TARGET" rev-parse --show-toplevel)" == "$TARGET" ]] || fail "$TARGET is not the root of its git repository"
LANG_="java"
if [[ ! -f "$TARGET/pom.xml" && -f "$TARGET/pyproject.toml" ]]; then LANG_="python"
elif [[ ! -f "$TARGET/pom.xml" ]]; then fail "$TARGET has no pom.xml or pyproject.toml; the factory works on Maven and Python services"; fi
ORIGIN="$(git -C "$TARGET" remote get-url origin 2>/dev/null || true)"
[[ "$ORIGIN" == *github.com* ]] || warn "origin is '${ORIGIN:-missing}', not GitHub; the factory needs GitHub issues and PRs"

BASE="$(git -C "$TARGET" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null | sed 's#^origin/##' || true)"
[[ -n "$BASE" ]] || BASE="$(git -C "$TARGET" branch --show-current)"
[[ -n "$BASE" ]] || BASE=main

KEEP=""; [[ -f "$TARGET/factory/config.json" ]] && KEEP="$(cat "$TARGET/factory/config.json")"
FIRST=1; [[ -e "$TARGET/factory/bin/job" ]] && FIRST=0
mkdir -p "$TARGET/factory"
rm -rf "$TARGET/factory/bin"
cp -R "$HERE/kit/factory/." "$TARGET/factory/"
find "$TARGET/factory/bin" -name '__pycache__' -prune -exec rm -rf {} +
chmod +x "$TARGET/factory/checks.sh" "$TARGET/factory/checks-python.sh" "$TARGET/factory/bin/"*

# the compose services the repo defines itself ("-" when it has none or docker can't say)
OWN="-"
if compgen -G "$TARGET/docker-compose*.y*ml" >/dev/null || compgen -G "$TARGET/compose*.y*ml" >/dev/null; then
  OWN="$(cd "$TARGET" && docker compose config --services 2>/dev/null | tr '\n' ' ')" || OWN="-"
  [[ -n "${OWN// }" ]] || OWN="-"
fi
python3 - "$TARGET/factory/config.json" "$BASE" "$KEEP" "$LANG_" "$OWN" <<'PY'
import json, sys
path, base, keep, lang = sys.argv[1:5]
own_services = set(sys.argv[5].split()) if len(sys.argv) > 5 and sys.argv[5] != "-" else None
cfg = json.load(open(path))
if keep:
    old = json.loads(keep)
    for k in ("concurrency", "max_rounds", "auto_merge", "merge_method", "ci_wait_minutes",
              "lease_minutes", "activity_minutes", "auto_link", "services", "service_roots",
              "github_owner", "routing", "agent_models", "surface_reviewers", "reference", "reference_roots"):
        if k in old:
            cfg[k] = old[k]
    # verify: the project's choices over the new defaults; risk never turns the check off any more
    v = {**cfg["verify"], **(old.get("verify") or {})}
    for gone in ("mode_by_risk", "mode", "off_reason"):  # the local check is never off any more
        v.pop(gone, None)
    # the old default infra (the development stack's db/auth/aws) is not a project's choice: in a
    # repo whose own compose files define none of them, the new default ([]) replaces it
    if v.get("infra") == ["db", "auth", "aws"] and own_services is not None \
            and not own_services & {"db", "auth", "aws"}:
        v["infra"] = cfg["verify"]["infra"]
        print("attach: config.json verify.infra was the old default [db, auth, aws], which this repo's "
              "compose files don't define; reset to []")
    if "auth" not in (old.get("verify") or {}) and ("realm" in v or "client_id" in v):
        v["auth"] = {"provider": "keycloak", "realm": v.pop("realm", "factory"),
                     "client_id": v.pop("client_id", "factory-app")}
    cfg["verify"] = v
    cfg["protected_paths"] = sorted(set(cfg["protected_paths"]) | set(old.get("protected_paths", [])))
cfg["base_branch"] = base
cfg["language"] = lang
open(path, "w").write(json.dumps(cfg, indent=2) + "\n")
PY

EXCLUDE="$(git -C "$TARGET" rev-parse --git-path info/exclude)"
[[ "$EXCLUDE" = /* ]] || EXCLUDE="$TARGET/$EXCLUDE"
mkdir -p "$(dirname "$EXCLUDE")"; touch "$EXCLUDE"
EXTRA=(); [[ "$LANG_" == python ]] && EXTRA=("/.venv/" "*.egg-info/" ".coverage" ".pytest_cache/" ".ruff_cache/" "__pycache__/")
for line in "/factory/" "/.worktrees/" "/CLAUDE.local.md" "${EXTRA[@]}"; do
  grep -qxF "$line" "$EXCLUDE" || echo "$line" >> "$EXCLUDE"
done

NOTES="$TARGET/CLAUDE.local.md"; touch "$NOTES"
if [[ "$LANG_" == python ]] && ! grep -q '^## Software factory' "$NOTES"; then cat >> "$NOTES" <<'NOTE'

## Software factory

`/software-factory run` builds the open GitHub issues labeled `factory`:
intake → spec → build → gate (`factory/checks.sh`: ruff, pytest with coverage
>= 80 %) → review → local check in Docker → approve → merge, one PR per issue on branch
`factory/<job-id>`, each in its own worktree `.worktrees/<job-id>` with its own
`.venv`. State is in `factory/jobs/`; `factory/bin/job` is its only writer.
`factory/`, `.worktrees/`, `.venv/` and this file are in `.git/info/exclude`.
This is a Python/FastAPI service: CLAUDE.md holds every rule, and
`~/.config/software-factory/templates/python/FACTORY.md` maps the factory's
Java wording onto Python. Factory agents report through their files; the
operator's run authorizes commits and pushes on the job's own branch only.
NOTE
fi
grep -q '^## Software factory' "$NOTES" || cat >> "$NOTES" <<'NOTE'

## Software factory

`/software-factory run` builds the open GitHub issues labeled `factory`:
intake → spec → build → gate (`mvn -o clean verify`) → review → local verify →
approve → merge, one PR per issue on branch `factory/<job-id>`, each in its
own worktree `.worktrees/<job-id>`. State is in `factory/jobs/`;
`factory/bin/job` is its only writer. `factory/`, `.worktrees/` and this file
are in `.git/info/exclude`. The reference for infrastructure code is the
factory's skeleton at `~/.config/software-factory/templates/java/` (read-only;
`skeleton/`, with `mongo/overlay/` over it for a MongoDB service, or `proxy-skeleton/` for a proxy).
Factory agents report through their files; the operator's run authorizes
commits and pushes on the job's own branch only.
NOTE

(cd "$TARGET" && git check-ignore -q factory/jobs/x && git check-ignore -q .worktrees/x) || fail "the .git/info/exclude entries aren't effective"
if (( FIRST )); then
  if [[ "$ORIGIN" == *github.com* ]]; then
    (cd "$TARGET" &&
      gh label create factory --color 5319E7 --description "Build this with the software factory" --force >/dev/null &&
      gh label create factory:needs-info --color FBCA04 --description "The factory asked the author a question" --force >/dev/null &&
      gh label create factory:needs-human --color D93F0B --description "The factory needs a human decision" --force >/dev/null) \
      || warn "could not create the factory labels (token needs Issues: write)"
  fi
  if [[ "$LANG_" == python ]]; then
    echo "attach: first time here, installing the Python dependencies into .venv once..."
    (cd "$TARGET" && { [[ -x .venv/bin/python ]] || python3 -m venv .venv; } &&
      .venv/bin/pip install -q --disable-pip-version-check -e ".[dev]" >/dev/null 2>&1) \
      || warn "pip install -e .[dev] failed; factory/checks.sh retries it on every run"
  else
    echo "attach: first time here, downloading the Maven dependencies once..."
    (cd "$TARGET" && mvn -B -ntp -q dependency:go-offline >/dev/null 2>&1) \
      || warn "mvn dependency:go-offline failed; the offline gate may fail until 'mvn verify' ran once here"
  fi
fi
if grep -qE '^COPY .*target/[^ ]*\.jar' "$TARGET/Dockerfile" 2>/dev/null && ! grep -qiE '^FROM .+ AS build' "$TARGET/Dockerfile"; then
  warn "Dockerfile copies a prebuilt target/*.jar: 'docker compose --build' packs whatever jar is there,
  not the checkout. Take the multi-stage Dockerfile and .dockerignore from
  ~/.config/software-factory/templates/java/skeleton/ (dev-rebuild runs mvn package first until then)"
fi
echo "$STAMP" > "$TARGET/factory/.stamp"
echo "factory $([[ $FIRST == 1 ]] && echo attached to || echo upgraded in) $TARGET ($LANG_, base $BASE; nothing to commit)"
