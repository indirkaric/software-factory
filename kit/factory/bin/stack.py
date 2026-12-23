"""The docker compose stack a local check runs in, for verify (imported, not run).

Two layouts, picked by config.json `verify.stack` (`auto`, `dev` or `self`):
  dev   a development repo next to the services (config.env DEV_REPO): the infrastructure in its
        compose files, each service's block in docker-compose.services.yml, or in the service
        repo's own docker-compose.yml when the development repo has none
  self  the repo is its own development repo: its compose files hold the infrastructure (services
        with an image and no build) and a block per service (a Maven monorepo: one per module)
`auto` is `self` when the repo's compose files define an image-only service, else `dev`.

A check runs the task's apps in a compose project of their own (`sfv-<task>`) on a network of
their own, built from the job branch with the project's own Dockerfile and compose block. Each
app keeps its compose aliases there, so the service's own configuration reaches the run's other
apps, and the stack's running infrastructure and services are connected to that network under
their aliases. Nothing is mocked and no URL is rewritten, except the database names of changed
apps: each gets an empty database of its own (`isolate`).
"""

import json
import re
import subprocess
from pathlib import Path

COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml",
                 "docker-compose.override.yml", "docker-compose.override.yaml", "docker-compose.services.yml")
REVISION = "org.opencontainers.image.revision"
# Changed files that never change what an image runs.
NO_BUILD = re.compile(r"(\.md$|^factory/|^\.github/|^\.claude/|^docs/|^\.gitignore$|^\.worktrees/"
                      r"|(^|/)(docker-)?compose[^/]*\.ya?ml$|(^|/)\.env[^/]*$)")


def norm(name):
    return re.sub(r"[^a-z0-9]", "_", str(name).lower())


def read_env(path):
    """KEY=VALUE lines of a .env file."""
    out = {}
    if Path(path).is_file():
        for line in Path(path).read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def compose_files(d, env_dir=None):
    """The compose files of a folder: COMPOSE_FILE from its .env (or env_dir's), else the usual names."""
    env = read_env(Path(d) / ".env") or (read_env(Path(env_dir) / ".env") if env_dir else {})
    if env.get("COMPOSE_FILE"):
        names = env["COMPOSE_FILE"].split(env.get("COMPOSE_PATH_SEPARATOR", ":"))
    else:
        names = COMPOSE_FILES
    return [n for n in names if (Path(d) / n).is_file()]


def compose(d, *args, env_dir=None, project=None, files=None, check=False):
    """docker compose in folder d with all its files (never a subset: that would drop ports or services)."""
    files = compose_files(d, env_dir) if files is None else files
    cmd = ["docker", "compose"]
    if env_dir and not (Path(d) / ".env").is_file() and (Path(env_dir) / ".env").is_file():
        cmd += ["--env-file", str(Path(env_dir) / ".env")]
    if project:
        cmd += ["-p", project]
    for f in files:
        cmd += ["-f", str(f)]
    res = subprocess.run([*cmd, *args], cwd=d, capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"docker compose {' '.join(args)}: {(res.stderr or res.stdout).strip()[-800:]}")
    return res


def config(d, env_dir=None):
    """`docker compose config` as a dict ({} without compose files or docker), with every profile
    enabled: a project may keep its apps under a profile (`profiles: [services]`) so that a plain
    `docker compose up` starts only the infrastructure, and the check must still find them."""
    if not compose_files(d, env_dir):
        return {}
    res = compose(d, "--profile", "*", "config", "--format", "json", env_dir=env_dir)
    try:
        return json.loads(res.stdout) if res.returncode == 0 else {}
    except ValueError:
        return {}


def is_app(defn):
    return bool(defn.get("build"))


def infra_names(cfg):
    return sorted(n for n, d in (cfg.get("services") or {}).items() if not is_app(d))


def is_self(repo, vcfg):
    mode = vcfg.get("stack", "auto")
    if mode in ("self", "dev"):
        return mode == "self"
    return bool(compose_files(repo)) and bool(infra_names(config(repo)))


def aliases(name, defn):
    out = [name]
    for net in (defn.get("networks") or {}).values():
        out += (net or {}).get("aliases") or []
    return list(dict.fromkeys(out))


def container_port(defn):
    """The port the app listens on in its container: the compose block's ports, else expose."""
    for p in defn.get("ports") or []:
        if isinstance(p, dict) and p.get("target"):
            return int(p["target"])
        m = re.search(r"(\d+)(?:/\w+)?$", str(p))
        if m:
            return int(m.group(1))
    for e in defn.get("expose") or []:
        m = re.match(r"\d+", str(e))
        if m:
            return int(m.group(0))
    return None


def build_paths(defn, root):
    """(context, dockerfile relative to the context) of a block, or (None, None)."""
    b = defn.get("build")
    if not b:
        return None, None
    b = {"context": b} if isinstance(b, str) else b
    ctx = Path(b.get("context") or ".")
    ctx = (ctx if ctx.is_absolute() else Path(root) / ctx).resolve()
    return ctx, b.get("dockerfile") or "Dockerfile"


def owned_dir(defn, root):
    """The repo folder an app's image is built from: its context, or its Dockerfile's folder when
    the context is the repo root; "" for the whole repo; None when it isn't built from root."""
    ctx, dockerfile = build_paths(defn, root)
    if ctx is None:
        return None
    try:
        rel = ctx.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None
    if rel in ("", "."):
        parent = Path(dockerfile).parent.as_posix()
        return "" if parent in ("", ".") else parent
    return rel


def changed_apps(cfg, root, changed):
    """The apps of cfg built from root whose folder the branch changed. A change outside every
    app's folder that can change a build (a root pom.xml, a shared module) changes them all;
    nothing changed (docs only) also boots them all: the check still proves they run."""
    own = {n: owned_dir(d, root) for n, d in (cfg.get("services") or {}).items() if is_app(d)}
    own = {n: o for n, o in own.items() if o is not None}
    if not own:
        return []
    picked, everything = set(), not changed
    for f in changed or []:
        if NO_BUILD.search(f):
            continue
        hits = [n for n, o in own.items() if o == "" or f == o or f.startswith(o + "/")]
        if not hits:
            everything = True
        picked |= set(hits)
    return sorted(own) if everything or not picked else sorted(picked)


# --- which services call which ------------------------------------------------------------------

CONFIG_GLOBS = ("src/main/resources/application*.y*ml", "src/main/resources/application*.properties",
                "app/config.py", "*/config.py", "config.py")


def config_files(ctx):
    out = []
    for g in CONFIG_GLOBS:
        out += [p for p in sorted(Path(ctx).glob(g)) if ".venv" not in p.parts]
    return list(dict.fromkeys(out))


def app_text(defn, ctx):
    """What an app's configuration says: its compose environment and its config files."""
    text = json.dumps(defn.get("environment") or {})
    for f in config_files(ctx) if ctx else []:
        text += "\n" + f.read_text(errors="ignore")
    return text


def mentions(text, names_aliases):
    """The names whose name or an alias appears in text as a host (`//host:`, `host:port`, `"host"`)."""
    out = set()
    for name, als in names_aliases.items():
        for a in als:
            if re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(a) + r"(?=[:/\"'\s,]|$)", text):
                out.add(name)
                break
    return out


def callers_of(targets, texts, apps_aliases):
    """Apps (not in targets) whose configuration names one of targets."""
    want = {t: apps_aliases[t] for t in targets if t in apps_aliases}
    return sorted(n for n, t in texts.items() if n not in targets and mentions(t, want))


def callees_of(names, texts, apps_aliases):
    """Every app the given apps reach, transitively (the given ones not included)."""
    seen, todo = set(names), list(names)
    while todo:
        n = todo.pop()
        for m in mentions(texts.get(n, ""), {k: v for k, v in apps_aliases.items() if k != n}):
            if m not in seen:
                seen.add(m)
                todo.append(m)
    return sorted(seen - set(names))


# --- an empty database per changed app ----------------------------------------------------------

PG_URL = re.compile(r"(?P<pre>(?:jdbc:)?postgres(?:ql)?(?:\+\w+)?://(?:(?P<user>[^:@/\s\"']+)(?::[^@/\s\"']*)?@)?"
                    r"(?P<host>[A-Za-z0-9_.-]+)(?::\d+)?/)(?P<db>[A-Za-z0-9_-]+)")
MONGO_URL = re.compile(r"(?P<pre>mongodb://(?:(?P<user>[^:@/\s\"']+)(?::[^@/\s\"']*)?@)?"
                       r"(?P<host>[A-Za-z0-9_.-]+)(?::\d+)?/)(?P<db>[A-Za-z0-9_-]+)(?P<q>\?[^\s\"']*)?")
PLACEHOLDER = re.compile(r"^\$\{([A-Za-z0-9_.-]+):(.*)\}$")


def yaml_leaves(text):
    """(dotted key, scalar) of a simple YAML file; lists and multi-line values are skipped."""
    out, stack = [], []
    for raw in text.splitlines():
        line = raw.split(" #")[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip() or line.strip() == "---" or line.lstrip().startswith("- "):
            if line.strip() == "---":
                stack = []
            continue
        m = re.match(r"^(\s*)([^:#\s][^:]*?):(?:\s+(.*))?$", line)
        if not m:
            continue
        indent, key, value = len(m.group(1)), m.group(2).strip().strip("\"'"), (m.group(3) or "").strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if value and value not in ("|", ">", "|-", ">-"):
            out.append((".".join([k for _, k in stack] + [key]), value.strip("\"'")))
        else:
            stack.append((indent, key))
    return out


def properties_leaves(text):
    return [tuple(x.strip() for x in line.split("=", 1)) for line in text.splitlines()
            if "=" in line and not line.lstrip().startswith(("#", "!"))]


def python_leaves(text):
    """(ENV var, default) of a pydantic Settings class: env_prefix + field name, upper case."""
    m = re.search(r"env_prefix\s*=\s*[\"']([^\"']*)[\"']", text)
    prefix = m.group(1) if m else ""
    return [((prefix + k).upper(), v) for k, v in
            re.findall(r"^\s+([a-z_][a-z0-9_]*)\s*:\s*[A-Za-z_\[\], |]+=\s*[\"']([^\"']+)[\"']", text, re.M)]


class Isolation:
    """The run's own databases: the URLs of a changed app that point at the stack's Postgres or
    MongoDB get the database `sfv_<db>_<job>` instead; `dbs` says what to create and drop."""

    def __init__(self, key, hosts):
        self.key, self.hosts, self.dbs = key, hosts, {}

    def new_name(self, kind, host, db, user):
        k = (kind, self.hosts[host], db)
        if k not in self.dbs:
            self.dbs[k] = {"kind": kind, "service": self.hosts[host], "db": db, "user": user,
                           "name": f"sfv_{norm(db)}_{norm(self.key)}"[:63]}
        elif user and not self.dbs[k]["user"]:
            self.dbs[k]["user"] = user
        return self.dbs[k]["name"]

    def rewrite(self, value, user=None):
        """value with its database names replaced, or None when it names no database of the stack."""
        hit = False

        def pg(m):
            nonlocal hit
            if m.group("host") not in self.hosts:
                return m.group(0)
            hit = True
            return m.group("pre") + self.new_name("postgres", m.group("host"), m.group("db"), m.group("user") or user)

        def mongo(m):
            nonlocal hit
            if m.group("host") not in self.hosts:
                return m.group(0)
            hit = True
            q = m.group("q") or ""
            if m.group("user") and "authSource=" not in q:
                q += ("&" if q else "?") + f"authSource={m.group('db')}"
            return m.group("pre") + self.new_name("mongo", m.group("host"), m.group("db"), m.group("user") or user) + q

        out = MONGO_URL.sub(mongo, PG_URL.sub(pg, value))
        return out if hit else None


def isolate(defn, ctx, key, hosts, java):
    """(environment overrides, databases) that give a changed app empty databases of its own.
    hosts: {alias: stack service} of the stack's database services. Sources: the compose
    environment, then (Java) application*.yaml / .properties → SPRING_APPLICATION_JSON (or the
    ${VAR:default} variable), (Python) a pydantic Settings default → its env var."""
    iso, env, spring = Isolation(key, hosts), {}, {}
    environment = {k: str(v) for k, v in (defn.get("environment") or {}).items() if v is not None}
    for k, v in environment.items():
        user = next((environment[u] for u in (re.sub(r"URL$", s, k) for s in ("USERNAME", "USER"))
                     if u != k and u in environment), None)
        new = iso.rewrite(v, user)
        if new is not None:
            env[k] = new
    for f in config_files(ctx) if ctx else []:
        text = f.read_text(errors="ignore")
        if f.suffix == ".py":
            for var, default in python_leaves(text):
                new = iso.rewrite(default)
                if new is not None and var not in environment:
                    env[var] = new
            continue
        leaves = properties_leaves(text) if f.suffix == ".properties" else yaml_leaves(text)
        values = dict(leaves)
        for path, value in leaves:
            parent = path.rsplit(".", 1)[0] if "." in path else ""
            user = values.get(f"{parent}.username") or values.get(f"{parent}.user")
            m = PLACEHOLDER.match(value)
            if m:
                var, default = m.groups()
                new = iso.rewrite(default, user)
                if new is not None and var not in environment:
                    env[var] = new
                continue
            new = iso.rewrite(value, user)
            if new is not None:
                spring[path] = new
    if java and spring:
        old = environment.get("SPRING_APPLICATION_JSON")
        merged = {**(json.loads(old) if old else {}), **spring}
        env["SPRING_APPLICATION_JSON"] = json.dumps(merged)
    return env, list(iso.dbs.values())


# --- the run's compose project ------------------------------------------------------------------

def run_service(app, names, network):
    """The compose block of one app of the run: the project's own block (environment, command,
    healthcheck, bind mounts) built from app["context"], on the run's network under its aliases,
    published on app["port"]."""
    d = app["def"]
    out = {"image": app["image"], "labels": {"sf.task": app["task"], REVISION: app["sha"]}}
    if app.get("context") and not app.get("reuse"):  # reuse: the stack's own image, no build
        args = {}
        b = d.get("build")
        if isinstance(b, dict):
            args = dict(b.get("args") or {})
        args["GIT_SHA"] = app["sha"]
        out["build"] = {"context": str(app["context"]), "dockerfile": app["dockerfile"], "args": args,
                        "labels": {REVISION: app["sha"]}}
        for k in ("target", "ssh", "secrets"):
            if isinstance(b, dict) and b.get(k):
                out["build"][k] = b[k]
    env = {k: v for k, v in (d.get("environment") or {}).items() if v is not None}
    env.update(app.get("env") or {})
    if env:
        out["environment"] = env
    for k in ("command", "entrypoint", "working_dir", "user", "healthcheck", "extra_hosts", "tmpfs",
              "stop_grace_period", "init"):
        if d.get(k) is not None:
            out[k] = d[k]
    binds = [v for v in d.get("volumes") or [] if isinstance(v, dict) and v.get("type") == "bind"]
    if binds:
        out["volumes"] = binds
    out["ports"] = [f"{app['port']}:{app['container_port']}"]
    out["networks"] = {"run": {"aliases": app["aliases"]}}
    deps = {}
    for dep in d.get("depends_on") or {}:
        if dep in names and dep != app["name"]:
            healthy = bool((names[dep]["def"].get("healthcheck") or {}).get("test"))
            deps[dep] = {"condition": "service_healthy" if healthy else "service_started"}
    if deps:
        out["depends_on"] = deps
    return out


def run_project(apps, network):
    names = {a["name"]: a for a in apps}
    return {"services": {a["name"]: run_service(a, names, network) for a in apps},
            "networks": {"run": {"name": network, "external": True}}}


def network_aliases(cid):
    """{network: [aliases]} of a running container."""
    r = subprocess.run(["docker", "inspect", "-f", "{{json .NetworkSettings.Networks}}", cid],
                       capture_output=True, text=True)
    try:
        nets = json.loads(r.stdout) if r.returncode == 0 else {}
    except ValueError:
        return {}
    return {n: [a for a in (v or {}).get("Aliases") or [] if not re.fullmatch(r"[0-9a-f]{12}", a)]
            for n, v in nets.items()}
