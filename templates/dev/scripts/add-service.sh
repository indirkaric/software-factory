#!/usr/bin/env bash
# Register a service in this development repo (idempotent).
#
#   scripts/add-service.sh <name> <port> [--db <database> | --mongo <database> | --python]
#
# - docker-compose.services.yml: the service, built from ../<name>, on <port>,
#   alias <name>.factory.local (start it by name)
# - with --db: Postgres database + role <db>_app (password <db>_app) in the init script,
#   and in the running Postgres when it is up
# - with --mongo: MongoDB user <db>_app (password <db>_app, readWrite on <db>) in
#   docker-mounts/mongodb/<name>.js, and in the running MongoDB when it is up
# - with --python: a Python/FastAPI service, healthcheck on /<name>/health (no database here;
#   a Python service that needs one is registered with --db once it has it)
# - scripts/hosts.txt: <name>.factory.local
set -euo pipefail
DEV="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="${1:?name}"; PORT="${2:?port}"; shift 2
DB=""; MONGO=""; PYTHON=""
case "${1:-}" in
  --db) DB="${2:?database}" ;;
  --mongo) MONGO="${2:?database}" ;;
  --python) PYTHON=1 ;;
  "") ;;
  *) echo "add-service: unknown option $1 (--db <db>, --mongo <db> or --python)" >&2; exit 1 ;;
esac
[[ "$NAME" =~ ^[a-z][a-z0-9-]*$ ]] || { echo "add-service: bad name $NAME" >&2; exit 1; }
for d in "$DB" "$MONGO"; do
  [[ -z "$d" || "$d" =~ ^[a-z][a-z0-9_]*$ ]] || { echo "add-service: bad database name $d" >&2; exit 1; }
done

python3 - "$DEV/docker-compose.services.yml" "$NAME" "$PORT" "$DB" "$MONGO" "$PYTHON" <<'PY'
import sys
path, name, port, db, mongo, python = sys.argv[1:7]
text = open(path).read()
if f"\n  {name}:\n" in text:
    sys.exit(0)
var = name.upper().replace("-", "_")
deps = "      db:\n        condition: service_healthy\n" if db else ""
deps += "      mongodb:\n        condition: service_healthy\n" if mongo else ""
health = (f'["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen(\'http://localhost:{port}/{name}/health\')"]'
          if python else f'["CMD-SHELL", "wget -q --spider http://localhost:{port}/actuator/health || exit 1"]')
block = f"""  {name}:
    image: ${{{var}_IMAGE:-factory/{name}:local}}
    build: ${{PROJECTS_DIR:-..}}/{name}
    restart: unless-stopped
    depends_on:
{deps}      auth:
        condition: service_healthy
    ports: ["{port}:{port}"]
    healthcheck:
      test: {health}
      interval: 15s
      retries: 20
    networks:
      factory:
        aliases: [{name}.factory.local]
"""
text = text.replace("services: {}\n", "services:\n")
open(path, "w").write(text.rstrip("\n") + "\n" + block)
PY

if [[ -n "$DB" ]]; then
  SQL="$DEV/docker-mounts/postgres/init-scripts/01_create_databases.sql"
  BLOCK="CREATE DATABASE \"$DB\";
CREATE ROLE ${DB}_app WITH LOGIN PASSWORD '${DB}_app';
ALTER DATABASE \"$DB\" OWNER TO ${DB}_app;"
  grep -q "CREATE DATABASE \"$DB\";" "$SQL" || printf '\n-- %s\n%s\n' "$NAME" "$BLOCK" >> "$SQL"
  if (cd "$DEV" && docker compose ps --status running -q db 2>/dev/null | grep -q .); then
    while IFS= read -r stmt; do
      (cd "$DEV" && docker compose exec -T db psql -U postgres -q -c "$stmt" >/dev/null 2>&1) || true
    done <<<"$BLOCK"
    echo "add-service: database $DB ready in the running Postgres"
  fi
fi
if [[ -n "$MONGO" ]]; then
  mkdir -p "$DEV/docker-mounts/mongodb"
  JS="$DEV/docker-mounts/mongodb/$NAME.js"
  cat > "$JS" <<EOF
// $NAME: runs once, on an empty data volume, as root (written by scripts/add-service.sh).
// The database itself appears on its first write.
db = db.getSiblingDB("$MONGO");
if (!db.getUser("${MONGO}_app")) {
  db.createUser({ user: "${MONGO}_app", pwd: "${MONGO}_app", roles: [{ role: "readWrite", db: "$MONGO" }] });
}
print("$NAME: user ${MONGO}_app on database $MONGO");
EOF
  if (cd "$DEV" && docker compose ps --status running -q mongodb 2>/dev/null | grep -q .); then
    (cd "$DEV" && docker compose exec -T mongodb mongosh --quiet -u root -p root --authenticationDatabase admin \
      --file "/docker-entrypoint-initdb.d/$NAME.js" >/dev/null 2>&1) \
      && echo "add-service: MongoDB user ${MONGO}_app ready in the running MongoDB" \
      || echo "add-service: could not reach the running MongoDB; $JS applies on an empty volume"
  fi
fi
grep -qxF "$NAME.factory.local" "$DEV/scripts/hosts.txt" || echo "$NAME.factory.local" >> "$DEV/scripts/hosts.txt"
[[ -f "$DEV/../$NAME/permissions.txt" ]] && python3 "$DEV/scripts/realm.py" sync "$DEV/../$NAME"
echo "add-service: $NAME on port $PORT${DB:+, database $DB}${MONGO:+, MongoDB $MONGO}${PYTHON:+, Python} (dev-rebuild $NAME; dev-hosts to refresh /etc/hosts)"
