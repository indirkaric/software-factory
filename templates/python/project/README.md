# {{name}}

FastAPI service, port {{port}}, API under `/{{name}}` (docs: `/{{name}}/docs`).

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/uvicorn app.main:app --reload --port {{port}}
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest --cov=app
```

Conventions: `CLAUDE.md`. Built with the software factory: `/software-factory run`.
