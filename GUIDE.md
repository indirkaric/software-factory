# Software Factory — step-by-step guide

From an empty machine to the first PR the factory built and merged. Each step says **what**
you do and **why**. (Bosanski: [VODIC.md](VODIC.md))

## 0. What is what

| Part | Where | What it does |
|---|---|---|
| Claude Code | the `claude` command | runs the agents |
| software-factory | wherever you cloned it (this repo) | the `software-factory` command, templates, agents |
| development | `~/Desktop/projects/development` | local Postgres, Keycloak, LocalStack + `dev-*` aliases |
| a service (e.g. `invoice`) | `~/Desktop/projects/invoice` + its own GitHub repo | where the factory works issues |
| GitHub | github.com | code, issues, PRs, Actions (CI) |

## Phase A — once per machine

### A1. Tools

```bash
sudo apt install git gh maven python3 docker.io docker-compose-v2
```

Java 17 (e.g. `sdk install java 17-tem`) and Claude Code. **Why:** the factory builds with
Maven, talks to GitHub through `gh`, and checks every feature locally in Docker.

### A2. GitHub token

Make a fine-grained token with the table in [GITHUB-PERMISSIONS.md](GITHUB-PERMISSIONS.md)
(Administration, Contents, Pull requests, Issues, Workflows: read/write; Actions: read).
**Why:** the same token creates repos, pushes, opens PRs and merges them.

### A3. Clone and set up

```bash
git clone https://github.com/indirkaric/software-factory.git
cd software-factory
```

```bash
./software-factory setup
```

Answers: "Use it? [Y/n]" (keep the token you cloned with; `n` pastes a new one) and the
projects folder (Enter = `~/Desktop/projects`). Setup installs `/software-factory` and the
agents into Claude Code and the `github` MCP. **Restart Claude Code.** Check:

```bash
software-factory doctor .
```

## Phase B — the development repo (once)

In Claude Code (any folder): `/software-factory new development dev`. Then:

```bash
cd ~/Desktop/projects/development && ./scripts/install-aliases.sh
```

In a new terminal:

```bash
dev-hosts
```

```bash
dev-up
```

`dev-hosts` maps `*.factory.local` to 127.0.0.1 (sudo). `dev-up` starts Postgres (:5432),
Keycloak (:8080, admin/admin) and LocalStack (:4566). `dev-help` lists every command. Stop any
other stack that uses the same ports first, or move this one with `DB_PORT`, `AUTH_PORT`,
`AWS_PORT` in `development/.env`.

## Phase C — a new service

In Claude Code: `/software-factory new invoice java` (`--db mongo` for MongoDB instead of Postgres; or `... java proxy --calls a,b` for a BFF without a
database, generated from the proxy skeleton: client → `ClientResponseWrapper` → `ResponseUtil` →
service → controller, its reference module forwarding to the first `--calls` service; add
`--ref <path>` to give every job a local project as example). It generates the
service (`<base package>.invoice`, port 50001+) with its `CLAUDE.md`,
runs `mvn verify`, creates the private repo and pushes `main` with auto-merge and squash on,
and registers the service in the development repo (compose, database, host alias, registry
`platform.md`). Run it locally with `dev-rebuild invoice`, or `mvn spring-boot:run` from the IDE.

**Python/FastAPI**: `/software-factory new pricing python` (or `software-factory new pricing python`
in a terminal; `--port N`, `--ref <path>`, `--offline` as above). No skeleton: a small starter
(`app/main.py`, settings, `/pricing/health`, tests, CI, Dockerfile) and a `CLAUDE.md` with the
conventions (router → service → repository, Pydantic schemas, errors, tests). It runs `ruff` and
`pytest` (coverage >= 80 %), creates the repo, pushes `main` and registers the service
(`add-service.sh --python`). Jobs then run as for Java: the gate is `ruff` + `pytest` in a
`.venv` per worktree, and the local check runs the service in Docker as for Java.
Locally: `.venv/bin/uvicorn app.main:app --reload --port <port>`, or `dev-rebuild pricing`.

## Phase D — every day

1. `cd ~/Desktop/projects/invoice && claude`
2. Describe the work: `/software-factory add a status to invoices: DRAFT, SENT, PAID`. The
   factory drafts the issue, shows it, opens it on your yes and runs it. Or file the issue on
   GitHub yourself and run `/software-factory run 1` (or `/software-factory-run 1`).
3. Watch one line per step:
   `intake → spec → build → gate (mvn verify) → review → verify (local) → approve → merge`.
   `verify` builds your branch in Docker (its own Dockerfile and compose block), next to the
   real infrastructure and services (empty database, migrations from zero), logs in as the test
   users and calls the endpoints (`docs/local-check.md`). The merge waits for GitHub Actions.
4. When it needs you:
   - `factory:needs-info`: a question on the issue; answer there or with
     `/software-factory answer for #3: ...`, then `/software-factory run`.
   - `factory:needs-human`: a question on the PR; merge it on GitHub to approve, or
     `/software-factory for #3: PAID never goes back, add a test` for another round.
   - Reject: `/software-factory reject #3, we'll do it differently`.
   - Local check skipped (a busy port, docker off): fix it, then `/software-factory run`;
     the job checks the same commit again, no new round.
5. In parallel: open another Claude Code session in the same service and run another issue.
   Each job has its own worktree (`.worktrees/<job>`), branch (`factory/<job>`), and during
   the local check its own port and database; `factory/bin/verify ps` lists them.
   A new permission (`READ-USER`) goes in the service's `permissions.txt`; the factory adds it
   to `development`'s realm and commits it there after the merge (`dev-perm` lists them).
6. Another service has to change too: the factory asks "change `users` too, on a new
   branch?". On yes it opens an issue and a job there, tests both services together (plus
   the services that call them, from `main`) and merges the called one first.
7. Dashboard: `cd factory && python3 -m http.server` → http://localhost:8000/dashboard.html.
8. Learning: after a run, `sf-retro` reads every job that cost a round or a human and proposes
   lessons. You accept or drop them (`/software-factory lessons`); accepted ones go to
   `factory/lessons.md`, which every agent of the service reads, and factory ones to
   `factory/backlog.md`. `/software-factory stats` shows whether it is getting better.

## Knowledge base (optional)

Start rag-service (`docker compose --profile dev up -d` in its repo) and the factory indexes the
accepted lessons there; before each agent `job next` writes `context-<agent>.md` in the job folder
with only the lessons for that job and agent (at most `top_k`, `config.json` `rag`). Without it
(or when it fails or is slow) the agents read `factory/lessons.md`, and `job next` says so once.
`factory/bin/job rag status` shows it; `job rag sync` pushes lessons accepted while it was down.

## An existing project

Open Claude Code in it and run `/software-factory run`. Without a `CLAUDE.md`, the factory
writes one from the code first (and asks before committing it). The repo needs a GitHub
`origin` and a `pom.xml` (or a `pyproject.toml` for a Python service).

## Update

```bash
software-factory update
```

## Troubleshooting

| Symptom | Fix |
|---|---|
| `could not create ... Administration: write` | new token (A2), `software-factory setup`, answer `n` |
| `VERIFY: SKIP` | the environment lacks something (its `NEEDS:` lines): `dev-up` (the factory rebuilds a stale or stopped service by itself); then `/software-factory` → `job reverify` (same commit, no new round) |
| the gate fails "offline" | start the session with `FACTORY_MVN_ONLINE=1 claude` |
| port already in use | stop the other stack or change the port in `docker-compose.override.yml` |
| token about to expire | `software-factory doctor` warns 14 days ahead |
