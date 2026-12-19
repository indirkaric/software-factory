# Python/FastAPI template

`software-factory new <name> python` creates a FastAPI service from `project/`: a small starter
(health endpoint, settings, tests, CI, Dockerfile) and a `CLAUDE.md` with the conventions. Unlike
`templates/java` there is no skeleton with reference modules: the factory builds every feature
from the issues, following `CLAUDE.md`.

```
project/          the files a new service gets ({{name}}, {{port}}, {{ENV}} filled in)
scripts/new_service.py   copies project/, picks the port, registers the service in platform.md
FACTORY.md        how the sf-* agents (written for Java) work in a Python service
```

The factory recognizes a Python service by `pyproject.toml` without `pom.xml`. Then
`factory/checks.sh` runs, in a `.venv` it keeps in the worktree:

- `ruff check .` and `ruff format --check .`
- `pytest --cov=app --cov-fail-under=80`
- every module with logic a branch adds under `app/` has its `tests/test_<module>.py`

The local check (`factory/bin/verify`) boots Java services only: for a Python job it is off.

After changing `project/`, generate a service and run its checks:

```bash
python3 templates/python/scripts/new_service.py --name demo --target /tmp/demo --no-register
cd /tmp/demo && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" \
  && .venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest --cov=app --cov-fail-under=80
```
