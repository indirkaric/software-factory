# software-factory

The factory itself: a Claude Code skill + agents that build GitHub issues of Java/Spring Boot
and Python/FastAPI services into merged PRs, and templates for new projects. Talk to the user in Bosnian; code,
docs and commits in English (the Bosnian docs are README.bs.md and VODIC.md).

## Layout

- `software-factory`: the CLI (setup, update, new, doctor, attach). `setup.sh`,
  `new-service.sh`, `lib/attach.sh`, `lib/doctor.sh` do the work.
- `kit/.claude/skills/software-factory/SKILL.md`: the orchestrator. `kit/.claude/agents/sf-*.md`:
  one agent per step. Installed into `~/.claude` by setup/update.
- `kit/factory/`: copied into each service on attach: `bin/job` (state machine, GitHub),
  `bin/gate`, `bin/route`, `bin/verify` (local check), `checks.sh`, `config.json`, dashboard.
- `templates/java/`: two skeletons (placeholders `{{...}}`, `ROOT` = root package): `skeleton/`
  (persistence, Postgres) and `proxy-skeleton/` (proxy/BFF, own CLAUDE.md); `mongo/` turns the
  persistence skeleton into a MongoDB service (`--database mongo`: remove.txt + overlay/); the shared CLAUDE.md, skills,
  `platform.md` registry, `scripts/new_service.py` (picks the skeleton by role).
- `templates/python/`: FastAPI starter (`project/`, no skeleton), its `scripts/new_service.py`, and
  `FACTORY.md` (how the Java-worded agents work in a Python service; `checks.sh` hands a repo with
  `pyproject.toml` and no `pom.xml` to `checks-python.sh`). `templates/dev/`: development repo.

## Rules

- Agents keep their one-file / one-line-reply contracts; scripts parse those first lines.
- Markdown files stay under 200 lines. No former-employer or personal names anywhere: the package is
  `BASE_PACKAGE` (default `com.<user>`).
- After changing `templates/java/skeleton`, `mongo/` or `proxy-skeleton`, generate all three (persistence
  on postgres and on mongo, proxy) and run
  `mvn verify` (`templates/java/README.md`). After changing `templates/python/project`, generate one
  and run its checks (`templates/python/README.md`). Infrastructure both share (security, `WebClientConfig`,
  `Check`, exceptions, checkstyle) is changed in both. After changing `kit/factory/bin/*`, `python3 -m py_compile` and
  `python3 -m unittest discover -s tests`.
- The template `platform.md` stays empty: `new` registers services in the user's development
  repo (`platform.md`), never in this repo, so others can use and `update` the factory.
