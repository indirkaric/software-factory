// MongoDB init scripts: every *.js here runs once, on an empty data volume (the official image's
// docker-entrypoint-initdb.d), authenticated as root. scripts/add-service.sh <name> <port> --mongo <db>
// adds <name>.js (user <db>_app with readWrite on <db>) and runs it in a running MongoDB too.
print("mongodb init: scripts in docker-mounts/mongodb");
