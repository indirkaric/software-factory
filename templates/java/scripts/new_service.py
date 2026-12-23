#!/usr/bin/env python3
"""Instantiate a new microservice repo from a skeleton and this template's Claude setup.

Two skeletons, one per role: ../skeleton (persistence: own database, reference CRUD module from entity
to controller) and ../proxy-skeleton (proxy/BFF: no database; the reference module forwards {{Domain}}
CRUD to the first --calls service through client -> ClientResponseWrapper -> ResponseUtil).
A persistence service uses Postgres (JPA, Liquibase) by default; --database mongo applies ../mongo
on top of the skeleton: remove.txt drops the JPA/Liquibase parts, overlay/ replaces the persistence
layer with Spring Data MongoDB (MongoTemplate), and the pom, CI and CLAUDE.md are adapted here.

Deterministic on purpose: the infrastructure is copied, never re-generated, so every
service starts from the same verified code. Usage:

    python3 scripts/new_service.py --name invoice --role persistence --domain Invoice \
        [--database postgres|mongo] [--calls identity] [--port 50001] [--package-prefix com.acme | --root-package com.acme.invoice] \
        [--db invoice] [--api-prefix invoice] [--coverage 0.80] [--target ../invoice] \
        [--registry <platform.md>]

Other services are known only through the registry (--registry; default this template's
empty .claude/skills/inter-service-propagation/platform.md). The new repo gets a snapshot of it
there, and the new service is appended to it. The script never reads a sibling repo. Changes needed outside the new repo are written to
<target>/PLATFORM_CHANGES.md, not applied.
"""
import argparse
import re
import shutil
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
SKELETONS = {"persistence": TEMPLATE / "skeleton", "proxy": TEMPLATE / "proxy-skeleton"}
MONGO = TEMPLATE / "mongo"
MONGO_SKILL = ".claude/skills/mongo-conventions"
REGISTRY_REL = ".claude/skills/inter-service-propagation/platform.md"
REGISTRY = TEMPLATE / REGISTRY_REL
FIRST_PORT = 50001
# A proxy without --calls still gets a working reference module; it forwards to this placeholder.
PLACEHOLDER_DOWNSTREAM = "backend"

# Template-only Claude files that must not land in a generated service.
TEMPLATE_ONLY = [
    ".claude/settings.local.json",
]
NAME = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


def package_word(name):
    """A user name as a package segment: lowercase letters and digits, never starting with a digit."""
    import unicodedata
    ascii_name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    word = re.sub(r"[^a-z0-9]", "", ascii_name.lower())
    return ("u" + word if word[:1].isdigit() else word)


def default_prefix(owner=""):
    """com.<user>: the machine's user, else the GitHub account (setup's), else com.example."""
    import getpass
    conf = Path.home() / ".config/software-factory/config.env"
    if not owner and conf.exists():
        owner = next((l.split("=", 1)[1].strip() for l in conf.read_text().splitlines()
                      if l.startswith("GITHUB_OWNER=")), "")
    try:
        machine = getpass.getuser()
    except Exception:  # no user name in the environment
        machine = ""
    generic = {"", "root", "user", "admin", "ubuntu", "runner", "vscode", "codespace", "dev", "developer"}
    for name in (machine, owner):
        word = package_word(name)
        if word not in generic and word not in {"abstract", "class", "package", "import", "new", "default"}:
            return f"com.{word}"
    return "com.example"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", required=True, help="kebab-case service name, e.g. invoice")
    parser.add_argument("--port", type=int, help="default: lowest free port from the registry")
    parser.add_argument("--calls", default="", help="comma-separated downstream services from the registry")
    parser.add_argument("--role", required=True, choices=["persistence", "proxy"])
    parser.add_argument("--domain", required=True, help="PascalCase first domain, e.g. Invoice")
    parser.add_argument("--root-package", help="default: <package-prefix>.<name with underscores>")
    parser.add_argument("--package-prefix", help="default: com.<your user name> (default_prefix)")
    parser.add_argument("--registry", type=Path, help="platform.md to read and append to (default: the template's)")
    parser.add_argument("--database", default="postgres", choices=["postgres", "mongo"],
                        help="persistence only: Postgres (JPA, Liquibase; default) or MongoDB")
    parser.add_argument("--db", help="database and schema name, default: name with underscores")
    parser.add_argument("--api-prefix")
    parser.add_argument("--coverage", default="0.80")
    parser.add_argument("--target")
    parser.add_argument("--no-register", action="store_true", help="don't add the service to the registry (dry runs)")
    args = parser.parse_args()

    if not NAME.match(args.name):
        sys.exit(f"--name must be kebab-case: {args.name}")
    if not re.match(r"^[A-Z][A-Za-z0-9]{0,19}$", args.domain):
        sys.exit(f"--domain must be PascalCase, at most 20 characters: {args.domain}")
    if not re.match(r"^0(\.\d+)?$|^1(\.0+)?$", args.coverage) or float(args.coverage) < 0.80:
        sys.exit(f"--coverage must be between 0.80 and 1: {args.coverage}")
    if args.role == "proxy" and args.database != "postgres":
        sys.exit("--database is for a persistence service; a proxy has no database")
    if args.role == "proxy":
        args.database = None
    snake = args.name.replace("-", "_")
    args.root_package = args.root_package or f"{args.package_prefix or default_prefix()}.{snake}"
    if not re.match(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", args.root_package):
        sys.exit(f"--root-package is not a valid package: {args.root_package}")
    args.db = args.db or snake
    args.api_prefix = args.api_prefix or args.name
    args.target = Path(args.target or TEMPLATE.parent / args.name).resolve()
    args.calls = [c.strip() for c in args.calls.split(",") if c.strip()]
    args.downstream = None
    if args.role == "proxy":
        args.downstream = args.calls[0] if args.calls else PLACEHOLDER_DOWNSTREAM
    return args


def read_registry():
    """Rows of the platform table plus the extra taken alias names."""
    text = REGISTRY.read_text(encoding="utf-8")
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 6 and cells[2].isdigit():
            rows[cells[0]] = {"alias": cells[1], "port": int(cells[2]), "base": cells[3], "unknown": cells[4]}
    taken = re.search(r"Reserved names \(not services\): (.*?)\.\n", text, re.S)
    names = set(rows) | ({n.strip() for n in taken.group(1).replace("\n", " ").split(",")} if taken else set())
    return rows, names


def check_against_registry(args, rows, names):
    if args.name in names:
        sys.exit(f"Name already taken in {REGISTRY.name}: {args.name}")
    used = {row["port"] for row in rows.values()}
    if args.port is None:
        args.port = next(p for p in range(FIRST_PORT, 65536) if p not in used)
    if not 1024 < args.port < 65536 or args.port in used:
        sys.exit(f"Port not available: {args.port}")
    for callee in args.calls:
        if callee not in rows or not rows[callee]["base"].startswith("http"):
            sys.exit(f"--calls: {callee} has no base URI in {REGISTRY.name}")


def label(name):
    return "-".join(part.capitalize() for part in name.split("-"))


def wire_calls(args, values, rows):
    """Base URIs in application.yaml and outbound client ids in Constants."""
    calls = args.calls or ([args.downstream] if args.downstream else [])
    if not calls:
        return
    base = {c: rows[c]["base"] if c in rows else f"http://{c}.factory.local:{FIRST_PORT - 1}/{c}/" for c in calls}
    yaml = args.target / "src/main/resources/application.yaml"
    entries = "".join(f'  {c}:\n    base-uri: "{base[c]}"\n' for c in calls)
    text = yaml.read_text(encoding="utf-8")
    yaml.write_text(re.sub(r"# One entry per downstream.*?client: \{\}\n", "client:\n" + entries, text, flags=re.S),
                    encoding="utf-8")
    constants = args.target / "src/main/java" / values["{{rootPath}}"] / "constants/Constants.java"
    ids = "".join(f'    public static final String {c.upper().replace("-", "_")}_CLIENT = '
                  f'"{values["{{ServiceName}}"]}.{label(c)}";\n\n' for c in calls)
    text = constants.read_text(encoding="utf-8")
    anchor = "    /** Inbound caller ids"
    constants.write_text(text.replace(anchor, "    /** Outbound caller ids, one per downstream. */\n" + ids + anchor, 1),
                         encoding="utf-8")


def register(args, values):
    base = f"http://{args.name}.factory.local:{args.port}/{args.api_prefix}/"
    row = f"| {args.name} | {args.name}.factory.local | {args.port} | {base} | nothing | {role_note(args)} |"
    text = REGISTRY.read_text(encoding="utf-8")
    last = [line for line in text.splitlines() if line.startswith("|") and line.rstrip().endswith("|")][-1]
    REGISTRY.write_text(text.replace(last, last + "\n" + row, 1), encoding="utf-8")


def role_note(args):
    """The registry's Notes column: the role, plus the database when it isn't Postgres."""
    return f"{args.role} (mongo)" if args.database == "mongo" else args.role


# CLAUDE.md lines that differ in a MongoDB service (shared CLAUDE.md -> MongoDB wording).
MONGO_CLAUDE = [
    ("entity/<Entity>  entity/common/(Internal|Audit|External)Entity  entity/listener/BaseEntityListener",
     "entity/<Document> (@Document)  entity/common/(Internal|Audit|External)Entity\n"
     "entity/listener/BaseEntityListener (Mongo BeforeConvertEvent: audit fields)"),
    ("impl/<Domain>Repository (Criteria API + <Entity>_ metamodel)",
     "impl/<Domain>Repository (MongoTemplate + Query/Criteria)"),
    ("util/SortHelper (orders, LIKE escaping)", "util/SortHelper (Mongo Sort, regex quoting)"),
    ("config/  security/  exception/  constants/  db/config|model|constants", "config/  security/  exception/  constants/"),
    ("Repository (Criteria: count + page)", "Repository (MongoTemplate: count + page)"),
    ("validator → set fields → 204", "validator → set fields → save → 204"),
    ("| `entity-and-liquibase-conventions` | entities, audit fields, Liquibase, datasource routing |",
     "| `mongo-conventions` | documents, embedded objects, indexes, audit fields, no transactions |"),
    ("provides Postgres, Keycloak", "provides MongoDB (`dev-mongo`), Keycloak"),
    ("(`@PreAuthorize`) and `@Transactional`\n  classes are CGLIB-proxied",
     "(`@PreAuthorize`) and other proxied\n  beans are CGLIB-proxied"),
]

MONGO_SECTION = """
## Database: MongoDB

This service stores its data in MongoDB with Spring Data MongoDB (`MongoTemplate`), not Postgres:
no JPA, no Liquibase, no `@Transactional`. Documents extend `entity/common/ExternalEntity`
(internal `id`, public unique `entityId`, audit fields); indexes are annotations on the documents
(`auto-index-creation`); a modify service ends with `repository.save` (no dirty checking).
Everything about documents, indexes and data changes is in `mongo-conventions`; the repository
shape in `repository-conventions`.
"""


def apply_mongo(target):
    """Turn the copied Postgres skeleton into a MongoDB service (before placeholders are filled)."""
    for line in (MONGO / "remove.txt").read_text(encoding="utf-8").splitlines():
        rel = line.strip()
        if rel and not rel.startswith("#"):
            path = target / rel
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    shutil.copytree(MONGO / "overlay", target, dirs_exist_ok=True)

    pom = target / "pom.xml"
    text = pom.read_text(encoding="utf-8")
    for artifact in ("spring-boot-starter-data-jpa", "postgresql", "liquibase-core"):
        text, n = re.subn(rf"\n        <dependency>\n            <groupId>[^<]+</groupId>\n"
                          rf"            <artifactId>{artifact}</artifactId>\n        </dependency>", "", text)
        assert n == 1, artifact
    text = text.replace("""        <dependency>
            <groupId>org.mapstruct</groupId>
            <artifactId>mapstruct</artifactId>""", """        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-data-mongodb</artifactId>
        </dependency>
        <dependency>
            <groupId>org.mapstruct</groupId>
            <artifactId>mapstruct</artifactId>""", 1)
    text, n1 = re.subn(r"\n            <plugin>\n                <groupId>org.liquibase</groupId>.*?</plugin>", "", text, flags=re.S)
    text, n2 = re.subn(r"\n                        <path>\n                            <!-- Criteria API metamodel.*?</path>",
                       "", text, flags=re.S)
    text, n3 = re.subn(r"\n                    <systemPropertyVariables>.*?</systemPropertyVariables>", "", text, flags=re.S)
    assert (n1, n2, n3) == (1, 1, 1), (n1, n2, n3)
    pom.write_text(text, encoding="utf-8")

    ci = target / ".github/workflows/ci.yml"
    text = ci.read_text(encoding="utf-8")
    ci.write_text(re.sub(r"\n  migrations:\n.*", "\n", text, flags=re.S).rstrip() + "\n", encoding="utf-8")

    claude = target / "CLAUDE.md"
    text = claude.read_text(encoding="utf-8")
    for old, new in MONGO_CLAUDE:
        assert old in text, old
        text = text.replace(old, new)
    claude.write_text(text.replace("\n## Non-negotiable\n", MONGO_SECTION + "\n## Non-negotiable\n", 1),
                      encoding="utf-8")


def platform_changes(args, values, rows):
    """Changes other repos need, as issues to open there; the development repo is wired by new-service.sh."""
    svc = values["{{ServiceName}}"]
    out = [f"# Changes outside `{args.name}`\n",
           "The development repo (compose entry, database, host alias) is registered by",
           "`software-factory new`. What is left needs an issue in each named repo.\n"]
    for callee in args.calls:
        if rows[callee]["unknown"] == "nothing":
            out.append(f"""## {callee}: trust `{svc}.{label(callee)}`, otherwise every call is a 403

`constants/Constants.java`: add `"{svc}.{label(callee)}"` to `TRUSTED_CLIENTS` (or grant it
only the authorities the called endpoints need in `ServiceCommunicationIdFilter`).
""")
    out.append(f"""## A proxy that will call `{args.name}`

`client.{args.name}.base-uri: "http://{args.name}.factory.local:{args.port}/{args.api_prefix}/"` and a
client id `<Caller>.{svc}`; add it to `{args.name}`'s `Constants.TRUSTED_CLIENTS`.
""")
    (args.target / "PLATFORM_CHANGES.md").write_text("\n".join(out), encoding="utf-8")


def placeholders(args):
    pascal = "".join(part.capitalize() for part in args.name.split("-"))
    down = args.downstream or ""
    return {
        "{{downstream}}": down,
        "{{Downstream}}": label(down),
        "{{downstream_package}}": down.replace("-", "_"),
        "{{DOWNSTREAM}}": down.upper().replace("-", "_"),
        "{{rootPackage}}": args.root_package,
        "{{rootPath}}": args.root_package.replace(".", "/"),
        "{{service-name}}": args.name,
        "{{ServiceName}}": pascal,
        "{{db}}": args.db,
        "{{schema}}": args.db,
        "{{port}}": str(args.port),
        "{{api-prefix}}": args.api_prefix,
        "{{coverage}}": args.coverage,
        "{{Domain}}": args.domain,
        "{{domain}}": args.domain[0].lower() + args.domain[1:],
        "{{domain_table}}": snake_case(args.domain),
        "{{domain_package}}": snake_case(args.domain),
        "{{domain-path}}": plural(snake_case(args.domain).replace("_", "-")),
    }


def snake_case(pascal):
    """PurchaseOrder -> purchase_order."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", pascal).lower()


def plural(word):
    """purchase-order -> purchase-orders, category -> categories, box -> boxes."""
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    return word + "s"


def fill(text, values):
    for key, value in values.items():
        text = text.replace(key, value)
    return text


def database_fact(args):
    if args.database == "mongo":
        return f"MongoDB `{args.db}` (user `{args.db}_app`, `spring.data.mongodb.uri`); see `mongo-conventions`"
    if args.database == "postgres":
        return f"Postgres `{args.db}`, schema `{args.db}` (role `{args.db}_app`)"
    return "none (proxy)"


def service_facts(args, values):
    skeleton_name = SKELETONS[args.role].name
    proxy_note = "" if args.role != "proxy" else f"""
The reference module `modules/{values["{{downstream_package}}"]}/{values["{{domain_package}}"]}/` forwards
`{args.domain}` CRUD to `{args.downstream}`: `client/{values["{{downstream_package}}"]}/{args.domain}Client` (extends
`BaseClient`, returns `ClientResponseWrapper`) → `service/{values["{{downstream_package}}"]}/{values["{{domain_package}}"]}/`
(one service per verb, `ResponseUtil.handleResponse`) → controller. Every new proxied endpoint copies it
(`new-proxy-module`).
""" + (f"""
**`{args.downstream}` is a placeholder** (no `--calls` given): point `client.{args.downstream}.base-uri` and the
reference module at a real service, or delete the module once a real one exists.
""" if args.downstream == PLACEHOLDER_DOWNSTREAM and args.downstream not in args.calls else "")
    return f"""
## Service facts

| | |
|---|---|
| Port | `{args.port}` |
| API prefix | `/{args.api_prefix}/v1` |
| Host alias | `{args.name}.factory.local` |
| Root package | `{args.root_package}` |
| Role | `{args.role}` |
| Database | {database_fact(args)} |
| Inbound filters | service-communication-id → correlation-id → user-id → Keycloak JWT (realm `factory`) |
| Inbound callers | `{values["{{ServiceName}}"]}` accepts `Constants.TRUSTED_CLIENTS` only (`UI.{values["{{ServiceName}}"]}`) |
| Outbound clients | {', '.join('`' + c + '`' for c in args.calls) or 'none'} — base URIs in `application.yaml`, ids in `Constants`; each wrapper extends `client/BaseClient` |
| Coverage gate | `{args.coverage}` instruction and line coverage (never below 0.80) |
| Permissions | `permissions.txt` (the factory adds them to the development realm) |
| CI | `.github/workflows/ci.yml`: `mvn verify` on pushes to main and on PRs{" + Liquibase update/rollback test" if args.database == "postgres" else ""} |
| Local run | `development` repo: `dev-up`, then `mvn spring-boot:run` (see README.md) |

Infrastructure comes from the software factory's {skeleton_name}
(`~/.config/software-factory/templates/java/{skeleton_name}`); copy shapes from there, not from other services.
{proxy_note}"""


def main():
    global REGISTRY
    args = parse_args()
    if args.registry:
        REGISTRY = args.registry.expanduser().resolve()
        if not REGISTRY.exists():
            sys.exit(f"--registry {REGISTRY} doesn't exist")
    if args.target.exists() and any(args.target.iterdir()):
        sys.exit(f"Target is not empty, refusing to overwrite: {args.target}")
    rows, names = read_registry()
    check_against_registry(args, rows, names)
    values = placeholders(args)

    shutil.copytree(SKELETONS[args.role], args.target, dirs_exist_ok=True)
    if not (SKELETONS[args.role] / "CLAUDE.md").exists():  # the proxy skeleton has its own
        shutil.copy2(TEMPLATE / "CLAUDE.md", args.target / "CLAUDE.md")
    shutil.copytree(TEMPLATE / ".claude", args.target / ".claude", dirs_exist_ok=True)
    shutil.copy2(REGISTRY, args.target / REGISTRY_REL)  # the registry as it is now

    if args.database == "mongo":
        apply_mongo(args.target)
    else:
        shutil.rmtree(args.target / MONGO_SKILL, ignore_errors=True)

    for rel in TEMPLATE_ONLY:
        path = args.target / rel
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()

    for path in [p for p in args.target.rglob("*") if p.is_file()]:
        text = path.read_text(encoding="utf-8")
        text = fill(text, values)
        if path.name == "CLAUDE.md" and path.parent == args.target:
            text = re.sub(r"\n> \*\*Fill these in.*?\n\n", "\n", text, count=1, flags=re.S)
            text = text.rstrip() + "\n" + service_facts(args, values)
        path.write_text(text, encoding="utf-8")

    for root in ("src/main/java", "src/test/java"):
        src = args.target / root / "ROOT"
        if src.exists():
            dest = args.target / root / values["{{rootPath}}"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.rename(dest)
    for path in sorted(args.target.rglob("*{{*"), key=lambda p: len(p.parts), reverse=True):
        path.rename(path.with_name(fill(path.name, values)))

    wire_calls(args, values, rows)

    left = [str(p.relative_to(args.target)) for p in args.target.rglob("*")
            if "{{" in p.name or (p.is_file() and re.search(r"(?<!\$)\{\{", p.read_text(encoding="utf-8")))]
    if left:
        sys.exit("Unfilled placeholders in: " + ", ".join(left))

    platform_changes(args, values, rows)
    if not args.no_register:
        register(args, values)
    print(f"Created {args.target} ({role_note(args)}, port {args.port}, package {args.root_package})")
    if args.downstream == PLACEHOLDER_DOWNSTREAM and not args.calls:
        print(f"Note: no --calls, so the reference module forwards to the placeholder '{args.downstream}'")
    print(f"Registry: {'skipped' if args.no_register else REGISTRY}; outside changes: {args.target / 'PLATFORM_CHANGES.md'}")
    print(f"Next: cd {args.target} && mvn verify")


if __name__ == "__main__":
    main()
