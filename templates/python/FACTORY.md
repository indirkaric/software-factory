# Factory agents in a Python/FastAPI service

Read by every `sf-*` agent when the service has a `pyproject.toml` and no `pom.xml`
(`factory/config.json` `"language": "python"`). The agent files are written for Java/Spring
Boot; in a Python service this page maps them. Your reply and file contracts don't change.

## What replaces what

| Agent file says | In a Python service |
|---|---|
| Java/Spring Boot, the skeleton, `templates/java/...` | the service's own `CLAUDE.md` (from `templates/python/project/CLAUDE.md`); there is no skeleton and no skill files: CLAUDE.md is the whole rule set |
| `mvn verify`, `factory/bin/mvn`, JaCoCo, checkstyle | `<main checkout>/factory/bin/checks start` then `… checks wait` from the worktree (runs checks.sh): `ruff check`, `ruff format --check`, `pytest --cov=app --cov-fail-under=80`, plus the added-module-has-a-test check |
| a single test: `mvn -o test -Dtest=<Class>` | `.venv/bin/pytest tests/test_<module>.py -q` (checks.sh creates `.venv` in the worktree) |
| `mvn dependency:go-offline` after a new dependency | add it to `pyproject.toml`; checks.sh reinstalls when pyproject.toml changed |
| controller / service / repository / client / model classes | `app/api/`, `app/services/`, `app/repositories/`, `app/clients/`, `app/schemas/` + `app/models/` modules |
| `<Class>Test` next to the class | `tests/test_<module>.py` |
| entities, Liquibase changesets, `job reserve changeset` | SQLAlchemy models and Alembic migrations (`alembic/versions/`); no changeset numbers to reserve |
| `@PreAuthorize`, `ApiScopes`, `permissions.txt`, security filter chain | the auth dependency in `app/security.py` (Keycloak JWT); routers declare the role through it |
| WebClient, `ClientResponseWrapper`, service-communication-id filter | `httpx` clients in `app/clients/`, base URL from `Settings`; identity headers passed on |
| `GlobalExceptionHandler`, custom exceptions | domain errors and their handlers in `app/errors.py` |
| `application.yaml` | `app/config.py` `Settings` (env prefix in CLAUDE.md) |
| OpenAPI annotations | FastAPI's generated OpenAPI: `response_model`, `status_code`, `summary` on each route |

`sf-context` in a Python service without CLAUDE.md: write it in the shape of
`~/.config/software-factory/templates/python/project/CLAUDE.md`, filled from the code.

## Local check

Exactly as for Java: `factory/bin/verify` builds the service from the job branch with its own
`Dockerfile` and compose block (`docker-compose.yml` here, or the development repo's), runs it
next to the real infrastructure, and `sf-verifier` runs every scenario of the spec's
`### Scenarios` matrix through its real trigger (`verify <job> fault` for outages).
The health check is `/<name>/health`; the OpenAPI document `/<name>/openapi.json`. A database
URL in the compose environment or a `Settings` default (`postgresql+asyncpg://…`) points the
changed service at an empty database of its own.

## Reviews

Each review lens keeps its focus; judge the Python code against CLAUDE.md's non-negotiables
(layers, schemas, status codes, config, typing, tests) instead of the Java skills. A lens with
nothing in its surface (e.g. db without a database) passes with that note.

## Formatting

"Never run a formatter across the repo" still holds; run `ruff format` and `ruff check --fix`
only on the files your change touches (`.venv/bin/ruff format <files>`), since the gate fails
on any file `ruff format --check` would change.
