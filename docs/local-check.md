# The local check

Every feature the factory builds is run for real before it merges: the changed services are
built from their job branches in Docker, next to the real infrastructure and the real services
they call, and the spec's `## Local check` is called over HTTP the way a client would. Unit and
Testcontainers tests stay, but they are not the proof: the run in Docker is.

## Policy

- Every job of every project gets the check, whatever its risk, language or repo layout.
  `intake.risk` never turns it off (`verify.mode_by_risk` is gone; `attach` drops it).
- Every spec's `## Local check` has a `### Scenarios` matrix: `S<k>. [<kind>] <what> → AC <n>`
  rows covering the happy path, every failure path (caused for real), edge and ordering cases,
  allowed and forbidden transitions, 401/403, downstream side effects and neighbours. Every
  acceptance criterion has a scenario or an `EXEMPT: AC <n> — <why>`; `job next` refuses the
  spec before the build otherwise.
- Real triggers, no fakes: publishing an event or writing a row by hand, disabling a listener or
  stopping a service to avoid its effect is a shortcut, allowed only with `SHORTCUT: <why>` on
  the scenario. Slow paths are made fast with `--arg`, outages caused with `verify <job> fault`.
- `sf-verifier` runs every scenario (and any it adds, `ADDED`) and writes a ✅/❌ `### S<k>.`
  block per scenario. `job task-result` and the verify → approve move refuse a PASS with a
  scenario missing, a ❌ block or an unjustified shortcut; `sf-reviewer-code` and `sf-approver`
  check the matrix against the diff.
- A service that can't run in Docker (no Dockerfile or compose block) is the job's to fix: the
  spec says so and the builder adds them. `verify up` exits 4 (`UP: NOT RUNNABLE`) → `FAIL`.
- `SKIP` is only for the environment (docker down, a busy port, a stale `REQUIRES` service):
  the job stays in verify with `NEEDS:` lines; other jobs keep running.
- No mocks: callees are real containers, never WireMock or stubs.
- There is no opt-out: `VERIFY: OFF` is gone (`attach` drops `verify.mode` and `off_reason`).
  A SKIP never merges: the job waits in verify until `job reverify` passes.

## Layouts

| Layout | Stack | A service's block |
|---|---|---|
| service repo + development repo | `<projects>/<DEV_REPO>` (`verify.dev_dir`) | the development repo's `docker-compose.services.yml`, else the service repo's own `docker-compose.yml` |
| repo that is its own stack (a Maven monorepo) | the repo | its compose files: one block per module |
| several services across repos (a task) | as above, per service | each from its own branch, together |

`verify.stack`: `auto` (default: `self` when the repo's compose files define an image-only
service, else `dev`), `self` or `dev`. In an own stack the changed services are the blocks whose
build folder (context, or the Dockerfile's folder) the branch changed; a change outside every
block's folder (the root `pom.xml`, a shared module) changes them all.

## What a run is

`verify <job> up` makes a compose project `sfv-<task>` with its own network:

- **changed** services: built from the job worktree with their block's Dockerfile, environment,
  command and healthcheck; published on a port from `verify.ports`;
- **callers** (services whose configuration names a changed one): from their base branch;
- **callees** (own stack: services the changed ones name, transitively): from the worktree;
- the stack's infrastructure (`verify.infra`, what the blocks `depends_on`, what their
  configuration names) and its running services join the run's network under their aliases.

A caller or callee the branch doesn't change runs the stack's own image when nothing that builds
it differs between that image's revision and the branch (`REUSED:`); image builds hold the Docker
host's lock, like the gate's Testcontainers builds. A stack container of a service the run also
runs that consumes Kafka is stopped for the run (`TWIN:`, it shares the consumer groups) and
started again by `down`/`gc`. `verify <job> logs stack:<service>` reads a stack container's log.

So the services reach each other with their own configuration, as in production. The only
rewrite: each changed service's database URLs (compose environment, `application*.yaml`,
`.properties`, a Python `Settings` default) point at an empty database of its own,
`sfv_<db>_<job>`, created in the stack's Postgres (owned by the service's user) or MongoDB.
Kafka topics, Redis keys and mail are shared with the stack.

## Configuration (`factory/config.json` → `verify`)

| Key | Default | Meaning |
|---|---|---|
| `stack` | `auto` | `auto`, `self` or `dev` |
| `dev_dir` | `<projects>/<DEV_REPO>` | the development repo |
| `infra` | `[]` | stack services the check always needs; preflight checks exactly these |
| `auth` | Keycloak | how the test users log in (below) |
| `ports` | `[51000, 51999]` | host ports for the run's services |
| `boot_seconds` | 300 | how long `up` waits for the healthchecks |
| `max_minutes` | 45 | `verify gc` stops runs older than this |
| `auto_rebuild` | `true` | rebuild a stale `REQUIRES` service from its base |
| `postgres`, `mongo` | `postgres`/`root` | superusers for the run's databases |
| `reuse_stack_images` | `true` | unchanged callers/callees run the stack's image |
| `stop_stack_twins` | `kafka` | `never`: leave the stack's Kafka-consuming twins running |

`software-factory new … java` writes `infra: ["db", "auth"]` (MongoDB: `mongodb`, proxy:
`auth`) and Keycloak; `… python` writes `infra: []` and `none`. Both templates carry a Dockerfile,
a compose block with a healthcheck, and get a block in the development repo.

## Authentication (`verify.auth`)

`verify <job> auth <role>` prints the header for a role; `verify <job> token <role>` only the
credential. Tokens never go into a report.

```json
"auth": {"provider": "keycloak", "realm": "factory", "client_id": "factory-app"}
"auth": {"provider": "token-endpoint", "service": "identity-service", "path": "/v1/auth/token",
         "body": {"email": "{username}", "password": "{password}"}, "token_field": "access_token",
         "users": {"admin": {"username": "admin@relay.local", "password": "env:SEED_ADMIN_PASSWORD"},
                   "user": {"username": "user@relay.local", "password": "env:SEED_USER_PASSWORD"}}}
"auth": {"provider": "api-key", "header": "X-API-Key", "users": {"admin": {"key": "env:ADMIN_KEY"}}}
"auth": {"provider": "none"}
```

Keycloak users default to `admin`, `manager`, `user`, `basic` (password = name). `env:NAME`
is read from the environment, then from the stack's `.env`. A token endpoint's `service` is
called on this task's run while it runs and listens, else on the stack's published port (never
another task's run; `url` overrides both); `format: form` sends a form instead of JSON.

## Commands

`verify preflight [<job>]`, `verify <job> up | auth <role> | token <role> | exec <infra> <cmd> |
fault <service> stop|start|pause|unpause | logs [<service>] | smoke | down`, `verify ps`,
`verify gc`. `fault` takes an app of the run or a stack service (Mailpit, Redis, another
service); `fault stack:<service>` is always the stack's own container of a service the run also
runs (what the stack's Prometheus scrapes). `down` lifts any fault still in place, `gc` lifts
those of a task that is gone and leaves an app stopped by `fault` alone. Exit 3: the
environment; exit 4: not runnable (the job's fault); exit 1: build or boot failed (the job's
fault).

## Infrastructure from the branch

A job of the stack's own repo that adds or changes an infrastructure service (a compose block,
or a file under `infra/`, `docker-mounts/` or anywhere a service bind-mounts) gets those
services started from its worktree in the stack's compose project, same name and networks
(`BRANCH-INFRA: <service> added|changed`, also in `preflight <job>`); one that doesn't come up
is a FAIL. `down` (or `gc` once the task is gone) removes an added service (named volumes kept)
and recreates a changed one from the stack's checkout. Two tasks can't change the same service
at once (exit 3). An environment value an app's compose block leaves blank (`KEY: ${KEY:-}`,
nothing in `.env`; not a path, URL, host or port) gets a generated test value (`GENERATED:`
lines, values in `verify-run.json`); `--arg` overrides it.
