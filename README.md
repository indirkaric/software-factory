# Software Factory for Java and Python backends

> 🇧🇦 Bosanski: [README.bs.md](README.bs.md) · step by step: [GUIDE.md](GUIDE.md) ·
> korak po korak: [VODIC.md](VODIC.md)

A software factory for [Claude Code](https://claude.com/claude-code). You file a GitHub issue;
agents decide whether it's worth building, write a spec, write the code and the unit tests,
run `mvn verify`, review the change, **boot it locally against Postgres, Keycloak and
LocalStack and call the endpoints**, and merge the pull request once GitHub Actions is green.
You decide only what the agents escalate.

Every ticket is tested, never skipped: unit tests for every class with logic and a green
`mvn verify` are the gate, and the local check runs the spec's **scenario matrix** (happy path,
every failure path caused for real, edge cases, forbidden transitions, 401/403, side effects)
and writes a **proof** per scenario — the trigger, the requests, the responses and each side
effect — which the factory posts on the pull request; no merge until every scenario is ✅.

It also **creates new projects** with one command:

```
/software-factory new identity java           Spring Boot service with its own Postgres database
/software-factory new ui-service java proxy --calls identity   proxy/BFF from the proxy skeleton: no database, forwards to identity
/software-factory new pricing python          Python/FastAPI service: a small starter + CLAUDE.md, no skeleton
/software-factory new development dev         local stack: docker compose, Keycloak, LocalStack, Postgres, aliases
```

Every new project gets a `CLAUDE.md`, a private GitHub repo under your token's account, and
(java) a GitHub Actions pipeline that runs the unit tests on every push. Package
`<base package>.<name>` (setup asks; default `com.<your user name>`).

## Install (once per machine)

You need `git`, `gh`, `python3` ≥ 3.10, Java 17, Maven, Docker and Claude Code.

```bash
git clone https://github.com/indirkaric/software-factory.git
cd software-factory
```

```bash
./software-factory setup
```

Setup checks the tools, keeps the GitHub token you cloned with (or asks for a new one),
checks its permissions ([GITHUB-PERMISSIONS.md](GITHUB-PERMISSIONS.md)), asks for your projects
folder (default `~/Desktop/projects`) and the base package of new services, and installs `/software-factory`, `/software-factory-run`
and the `sf-*` agents into Claude Code for every folder, plus the `github` MCP server. Restart
Claude Code. Later: `software-factory update` pulls and reinstalls.

Nothing is installed per service: the first `/software-factory` in a repo attaches it
(`factory/` is kept out of git) and writes a `CLAUDE.md` if the repo has none.

Anyone can use it: clone, `setup` with their own GitHub token. Everything personal stays on
their side: repos go to their account, the registry of services lives in their development
repo (`platform.md`; in `~/.config/software-factory/` until it exists), and the factory repo
is never written to, so `update` always fast-forwards. Linux or WSL (macOS: untested).

## Use

```
/software-factory new development dev   once: the local stack (then: dev-up)
/software-factory new invoice java      a service on Postgres, registered in the development repo
/software-factory new profile java --db mongo   … the same on MongoDB
/software-factory new pricing python    a Python/FastAPI service (ruff + pytest, coverage >= 80 %)
/software-factory add a status to invoices: DRAFT, SENT, PAID   → opens an issue and builds it
/software-factory run                   every open issue labeled `factory`
/software-factory run 1                 issue #1 now (same as /software-factory-run 1)
/software-factory run 1 --ref ~/old/billing   … with a local project as the example
/software-factory issues                open issues and their jobs
/software-factory context               (re)write CLAUDE.md from the code
/software-factory retro                 learn from ended jobs (also after every run)
/software-factory lessons               accept or drop the proposed lessons
/software-factory stats                 first-pass rate, rounds, who sends jobs back, trend
/software-factory waiting               everything that waits on you, in every service; answer here
```

**Reference project** (optional): a local project where the work is already done, which every
agent of the job (intake, spec writer, builder, reviewers, verifier, approver) may read but never
change. Name it with `--ref <path>` (`new … --ref`: default for every job of that service; `run <n>
--ref`: that job; `--ref none`: none), or in the issue itself: `Reference: <path>` or `Koristi
referentni projekat <path>` in the body or the author's comments. `--ref` wins. A path from the
issue is untrusted: it must be a git project under `reference_roots` in `factory/config.json`
(default: the folder the service sits in), not the service itself. The spec writer cites its
files as `reference <path> (flow|rules|shape)` and maps every flow step and rule to an acceptance
criterion or a reasoned exemption; reviewers and the approver check the diff against that. The
build doesn't start until every cited file is copied. Read access is granted by the agents'
`ref-hook` only while the job runs. Names, packages, headers and URLs are never copied from it.

Open several Claude Code sessions in the same repo and run different issues in each: every
job has its own git worktree and branch, and a session claims a job before it works on it.

## Pipeline

```
issue ─► intake ─► spec ─► build ─► gate ─► review ─► verify ─► approve ─► merge
         (opus)   (opus)  (opus)   mvn     code + api/db/  boots the   (opus)   waits for
                                   verify  integration/    branch on            GitHub Actions,
                                           security        the dev stack        squash-merges
```

Before the gate the factory merges a moved base into the branch (a conflict goes back to the
builder first); a round that changes only docs gets a light gate, and a round whose only review
blockers are docs doesn't count. At most 3 such rounds; anything that fails the last round, or that the approver won't merge on
its own (security, non-additive migrations, new plugins, CI changes, breaking API), waits for
you as `factory:needs-human` with a precise question on the PR. An authorization or schema
change the issue explicitly asks for is the work itself, so it merges. You can approve an
escalated job (`job approve`), merge it yourself, or give feedback at any stage up to it.

## What a new Java service has

Spring Boot 3.2, Java 17: layered packages (controller → response creator → operation service
→ validator → repository), `Check` guards, global exception handler, Keycloak JWT (realm roles
become `SCOPE_` authorities), service-to-service headers `service-communication-id`,
`correlation-id`, `user-id`, `BaseClient` over WebClient, read/write datasource routing,
audit entities, Liquibase, checkstyle, JaCoCo ≥ 80 % (instruction and line; the gate refuses
less), `Dockerfile`, `docker-compose.yml` + `docker-compose.override.yml`, `permissions.txt`
and `.github/workflows/ci.yml`
(`mvn verify`, plus a Liquibase update → rollback → update test for persistence services).
The conventions live in `templates/java/CLAUDE.md` and `.claude/skills/*`, including S3/Azure
storage and users/groups/permissions/personal access tokens.

## Permissions

A service lists the Keycloak permissions it checks in `permissions.txt` (`READ-USER
Manager,Employee`; a unit test fails when the code checks one that isn't listed). The factory
adds them to the development repo's realm (`factory-realm.json`: realm role + client scope +
group, like a real realm) during the local check, and commits that realm after the merge.
Projects live side by side in one folder (`~/Desktop/projects/<service>`, `.../development`).

## Features across services

When a feature needs another service to change too (`portal` needs a new endpoint in `users`),
the spec names it under `## Other services` and the factory **asks you**. On yes it opens an
issue and a job in `../users` on its own branch `factory/<id>`, and both jobs form one task.
The task is tested as a whole: when every job has passed its reviews, `verify` boots each
service from its branch, wires them to each other, also boots the services that call them
(from their `main`, so a breaking change shows), runs the feature's flow and a smoke pass of
every GET endpoint. A failure goes back only to the service at fault. Merges follow the task
order: the called service first, the caller last.

## Across services: waiting and the brief

`software-factory waiting` lists, for every repo with a `factory/` (the projects dir, `config.json`
`services`, the development repo's `platform.md`, `~/.cache/software-factory/repos/`, every repo
`attach` saw), what waits on you: `needs-human` (with the escalation's reason), `needs-info`,
`DECIDE` questions, skipped local checks, proposed lessons, pending retros. Each item has the
factory's recommendation and the exact commands; `/software-factory waiting` asks them and runs
your answer in the right repo. `software-factory brief` adds stuck jobs, PRs with red CI or
conflicts, leftover worktrees and `sfv-*` containers, the trend per service, the last day's three
most expensive jobs, and writes `~/.cache/software-factory/brief/latest.html` (+ `.json`). The
factory schedules nothing: run it daily from cron (`0 8 * * 1-5 ~/.local/bin/software-factory brief`)
or a Claude desktop scheduled task. Merging stays automatic; these only read.

A factory lesson seen in 3+ jobs (not `done`) is proposed as a software-factory issue (lesson,
jobs with evidence, suggested change): `job lessons issue <id> --dry-run` shows it, and on your
yes in `/software-factory lessons` it is filed and the lesson records the issue URL.

## Knowledge base (optional)

With rag-service running (`docker compose --profile dev up -d` in its repo), accepted
lessons are also indexed there (`config.json` `rag`: url, `enabled: auto|off`, collection, `top_k`,
timeout). Before each spawn `job next` writes `<job folder>/context-<agent>.md` with the few lessons
for that job and agent, instead of the agent reading all of `factory/lessons.md`. `job rag status`
shows it; `job rag sync` (and every `job queue`) catches up lessons accepted while it was down.
Everything works without it: on any failure the agents read `factory/lessons.md`, as before.

## Parallel sessions and ports

Every session can run its own job. Each job has its own worktree, branch, port (51000-51999,
passed as `--server.port`, never written into code) and database `sfv_<service>_<job>`; all
share one Postgres/Keycloak/LocalStack. Leases in `~/.cache/software-factory/run` make the
choice race-free. `verify down` (and `job advance`, and `verify gc` at the end of a run) stop
the app, free the port and drop the database; if the factory started the infra, the last one
stops it again. A foreign program on an infra port is never killed: move the stack with
`DB_PORT`/`AUTH_PORT`/`AWS_PORT` in `development/.env`. `factory/bin/verify ps` shows what runs.

## Repository layout

```
software-factory          the command: setup, update, new, doctor, attach, waiting, brief
setup.sh new-service.sh   what it runs; lib/attach.sh, lib/doctor.sh, lib/fleet.py (waiting, brief)
kit/.claude/              /software-factory skills and sf-* agents (installed into ~/.claude)
kit/factory/              runtime copied into a service: bin/job gate route verify, checks.sh, config.json, dashboard
kit/hooks/gate-hook       the builder's Stop hook
templates/java/           skeleton (persistence), proxy-skeleton, CLAUDE.md, skills, empty registry, generator
templates/dev/            development repo: compose, realm, LocalStack hooks, dev-* aliases
```

More: [DESIGN.md](DESIGN.md) (how it works, migrations advice, MCP), and the dashboard:
`cd factory && python3 -m http.server`, then http://localhost:8000/dashboard.html.

## License

[GPLv3](LICENSE). Based on zazencodes' software-factory-claude-code-v2.
