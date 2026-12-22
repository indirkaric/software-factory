# Design

Pipeline, state machine, gate and routing come from zazencodes' software-factory-claude-code-v2
(GPLv3). This file records what this factory does differently and why.

## Principles

- **Scripts are the spine.** `factory/bin/job` is the only writer of `job.json` and the only
  thing that talks to GitHub; it refuses illegal moves. Agents write one file each and reply
  with one line, so the orchestrator's context lasts a whole run (token economy).
- **One reference.** `templates/java` is the only example agents copy infrastructure from;
  other services are never read as examples. A sibling is read only for its contract, from
  `origin/main` (`git show`: its CLAUDE.md `## Contract`, controllers, response models,
  `Constants`, seed users), never from its working tree, never edited.
- **Nothing per service to install or commit.** The skill and agents live in `~/.claude`; the
  runtime (`factory/`) is attached on first use and hidden through `.git/info/exclude`.
- **Every feature runs before it merges.** Unit tests (gate), reviews, then the branch is
  booted against the development stack and called over HTTP (verify), then GitHub Actions.

## Changes from the earlier version of this repo

| Area | Before | Now | Why |
|---|---|---|---|
| Install | `install.sh` per service, committed | `software-factory setup` once per machine | simple install; services stay clean |
| Names | `/factory`, agents `intake`, `builder`… | `/software-factory`, `sf-*` agents | no clash with other factories or a service's own agents |
| New projects | separate project-template | `new <name> java [proxy]` / `dev` from `templates/` (skeleton or proxy-skeleton) | one versioned unit |
| CLAUDE.md | assumed present | `sf-context` writes it when missing; every new project has one | agents read one file instead of exploring |
| PR | builder ran `gh pr create` | `job advance … gate` opens the draft PR | fewer tools in an agent's hands |
| Local check | none | `verify` stage: `sf-verifier` + `factory/bin/verify` | "every feature checked locally" |
| Merge | `gh pr merge` right away | waits for GitHub Actions (`ci_wait_minutes`), then squash | free private repos have no branch protection |
| Parallel sessions | one orchestrator | `job next` claims; a claim lives while the job shows activity; only live jobs hold slots | several sessions, a dead one frees its jobs fast |
| Orchestration | ~60 rules in SKILL.md | `job next` prints the next action (SPAWN, RUN, ASK…); the skill only executes | predictable, testable, fewer tokens, fewer questions |
| Other services | cloned next to the repo | `job where`: next to it, config.json `services`, or a cached GitHub clone | services from GitHub or any path |
| Dependencies | `Depends on: #N` | + `owner/repo#N`, GitHub blocked-by and sub-issues, `sf-planner` for a batch | issues run in the right order without asking |
| Cheap path | every job checked locally, builder on Opus | builder on Sonnet for low risk, `handoff.md` for a resumed builder; the local check is never skipped by risk | fewer tokens on small issues, every feature proven |
| Stale dev services | the user ran `dev-rebuild` | `verify preflight` rebuilds from origin/<base> (`verify.auto_rebuild`) | no waiting on the user |
| `run <n>` | issue had to carry the label | the label is added | the operator chose the issue |
| Gate | builds every time | reuses the builder hook's run on the same commit | one `mvn verify` per round |
| Headers | company-prefixed header names | `service-communication-id`, `correlation-id`, `user-id` | no company names |
| Package | company package | `<BASE_PACKAGE>.<x>`, default `com.<user>` | nobody's name is built in |
| Registry | in the factory repo, pushed by `new` | `<development repo>/platform.md` | the factory repo stays read-only for its users |
| CI | GitLab | `.github/workflows/ci.yml` | `mvn verify` on every push; migrations tested |
| Learning | lessons lived only in each job's folder | `sf-retro` + `job retro/lessons/stats` | later jobs get what earlier ones learned |

## The verify stage

`factory/bin/verify <job> up` runs the task in Docker (`docs/local-check.md`): the stack is the
development repo or the repo itself (`verify.stack`); each changed service is built from its
worktree with its own Dockerfile and compose block, in a compose project and network of the run,
with its callers (base branch) and, in an own stack, its callees; the stack's infrastructure and
services join that network under their aliases. Each changed service gets empty databases of its
own (`sfv_<db>_<job>`). `sf-verifier` (Sonnet) calls each spec's `## Local check` as the
`verify.auth` test roles, checks side effects, runs `verify smoke`, writes the report `up` named
(`VERIFY: PASS | FAIL | SKIP`); `job task-result` turns it into each job's
`round-N/verify.md` (the latest of `round-N/verify-attempt-<k>.md`), tied to the commit. `down`
stops the apps and drops the databases. FAIL (a proven defect in a changed service, named in
`FAULT`) goes back to the builder. An environment problem is `VERIFY: SKIP` + `FAULT: environment`
+ `NEEDS:` lines: the job stays in verify on the same commit and round, `job reverify` checks it
again once fixed, and the third SKIP escalates, because nothing merges unchecked. A spec's
`REQUIRES: <service> <commit> [GET <path>]` lines (job.json `requires`) make `verify preflight
<job>` compare that service's container label `org.opencontainers.image.revision` (set by
`dev-rebuild`) with the commit and with its `origin/<base>`, and call the GET with the caller's
`service-communication-id` (no answer = `BLOCKED`; 401/403 is only a note, since the probe
sends no user) before any verifier runs, so a stale or
unreachable callee is `BLOCKED`, not a spent SKIP; a stale or stopped one is rebuilt from a clean
checkout of its `origin/<base>` first (`verify.auto_rebuild`, one rebuild at a time across sessions). A round on an unchanged commit reuses the earlier round's
gate and review PASSes (`REUSED FROM round-<N>`).

## Permissions and the realm

The old development realm modelled a permission as a realm role, a client scope of the same
name (in the token's `scope`), a scope mapping and a default scope of the app client, with
users getting roles through groups. `templates/dev` keeps that model (`factory-realm.json`,
groups Administrator/Manager/Employee, `user_id`/`permission_groups` claims) and adds
`scripts/realm.py` to change it in the json and the running Keycloak at once. A service
declares its permissions in `permissions.txt`, checked against `Constants.ApiScopes` by a unit
test; `verify up` syncs it into the realm, `job merge` → `verify publish` commits it in the
development repo (under the shared lock, `pull --rebase`, push).

## Tasks across services

A feature that needs another service becomes a task: the root job plus one job per other
service (`job link`, only after the user says yes), each in its own repo and branch, with
`task.json`/`task.md` in the root job's folder. Jobs run their own pipeline up to `verify`
and wait there for each other; one `sf-verifier` then checks the task: every branch booted
and wired (`client.<name>.base-uri` → the other app's run port), callers of the changed
services booted from their base branch, the flow, and a smoke pass (parameterless GETs from
`/v3/api-docs`, 5xx = broken). `job task-result` sends only the `FAULT` services back to build.
`job merge` refuses until every job is approved, and merges callees before callers.
Rejected: one job editing several repos (one branch and PR per repo is what reviewers and
GitHub understand), and checking each service alone (it misses contract breaks).

## Reference project

`--ref <path>` (per service on `new`, per job on `run`) names a local project as an example,
for example an older service that already does something similar. It bends "one reference"
only for the feature: the spec writer reads it and lists the relevant files as `reference`
lines; the builder reads only those. Infrastructure still comes from the skeleton, the
service's CLAUDE.md wins, and no name, package, header or URL is carried over.

## Parallel runs

One shared infrastructure, per-job everything else: a compose project and network per task,
ports from a leased range, databases per job, images from the job's worktree. All lease changes
happen under one `flock`, so two sessions never pick the same port or race on the realm json. A
lease whose containers are gone, whose job left `verify`, or that is older than
`verify.max_minutes` is collected by `verify gc` (`compose down`, the network, the databases).
Infrastructure the factory started is stopped when the last lease goes; what the user started is
left alone. Rejected: a whole stack per job (minutes per start, gigabytes of RAM), rewriting URLs
or ports in code (dirty diffs, not what production runs), mocks for callees (they hide the
integration bugs the check exists for), killing whatever holds a port (it may be the user's).

## Liquibase: what we found and what the template does now

Found in identity, artifact and data-storage: changeset ids equal to the version
(`Author:0.0.1-SNAPSHOT`), so uniqueness hangs on file paths; `logicalFilePath` copy-paste
clashes; Windows `\` include paths; rollbacks like `DELETE FROM identity.permission` that wipe
whole tables; `CREATE SCHEMA` without `IF NOT EXISTS`; a `DROP TABLE ... CASCADE` at the top
of a changeset; no preconditions; migrations never run in unit tests.

The template now: `liquibase/changes/NNNN-<what>.sql`, explicit ordered includes, unique ids
`<service>:NNNN-<what>`, one exact rollback per changeset (never deleting more than it added),
idempotent DDL, seed data only with a context, additive-only changes without a human, and two
automated checks: CI runs `liquibase:updateTestingRollback` on an empty Postgres, and the
verify stage migrates an empty database from zero.

Suggestions for the existing services: move to unique changeset ids for new files (old ones
stay as they are, they have run); fix the table-wiping rollbacks; replace `\` in includes;
add the CI rollback test; for renames and drops use expand/contract over two releases.

## Learning loop

Every job used to start from the same prompts and CLAUDE.md, so what a job learned the hard way
(a CHANGES review, a failed local check, the user's feedback, an escalation) stayed in its folder.
Now, after a run, `job retro` closes clean jobs (one round, nothing sent back, no human) without
an agent and lists the rest; `sf-retro` (Sonnet) reads each one's files and writes `retro.md`:
what went wrong, the cause, and at most 5 lessons (`NEW service:`, `NEW factory:`, `SEEN L<k>`),
each tagged with the agent it is for. `job retro <job>` files them in `factory/lessons.json`
as proposed (deduplicated; `SEEN` adds the job as evidence).

Only the user accepts a lesson (`job lessons accept`). Accepted service lessons are rendered to
`factory/lessons.md`, which intake, spec-writer, builder, reviewers and verifier read next to
CLAUDE.md (CLAUDE.md wins; reviewers cite a broken lesson); at most 40, so the file stays a
list of rules, not a diary. A lesson seen in 3+ jobs is offered for CLAUDE.md, where the
whole team gets it (`factory/` is local to the machine). Factory lessons go to
`factory/backlog.md`, for this repo. `job stats` gives the numbers that say whether any of it
helps: first-pass rate, rounds, feedback and escalation rates, who sends jobs back, earlier vs
later half.

Rejected: agents editing their own prompts, `checks.sh` or review rules (a loop without a human
drifts, and a lesson that relaxes a check would let it pass its own gate); lessons applied
without the user; a lesson store per agent (one file is easier to read and prune).

## MCP

`setup` registers one user-scope MCP server, `github` (official image, through
`~/.config/software-factory/mcp-github.sh`, token taken from `gh` at start, never stored in
Claude's config). It is for interactive questions; the pipeline itself uses `gh` so every
state change stays scripted. New projects get **no** `.mcp.json`: user scope already covers
every folder, and a project file would duplicate it and add an approval prompt. Add a project
`.mcp.json` only for something project-specific (e.g. a database MCP for one service).

## Not handled

- GitLab, Jira: GitHub issues and PRs only (`gh`).
- End-to-end test suites: the development repo has none on purpose.
