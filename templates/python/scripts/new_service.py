#!/usr/bin/env python3
"""Create a Python/FastAPI service from ../project (a small starter, not a skeleton).

    python3 scripts/new_service.py --name invoice --target ../invoice [--port 50005]
        [--registry <platform.md>] [--no-register]

Fills {{name}}, {{port}} and {{ENV}} (the name in UPPER_SNAKE, the settings' env prefix), takes the
lowest free port from the registry (platform.md, the same table the Java services use) and appends
the service to it, role `python`. Never reads or changes a sibling repo.
"""
import argparse
import re
import shutil
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent
PROJECT = TEMPLATE / "project"
FIRST_PORT = 50001
NAME = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")


def read_registry(path):
    """(ports in use, names taken) from the platform table."""
    text = path.read_text(encoding="utf-8") if path else ""
    ports, names = set(), set()
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 6 and cells[2].isdigit():
            ports.add(int(cells[2]))
            names.add(cells[0])
    taken = re.search(r"Reserved names \(not services\): (.*?)\.\n", text, re.S)
    if taken:
        names |= {n.strip() for n in taken.group(1).replace("\n", " ").split(",")}
    return ports, names


def register(path, name, port):
    row = f"| {name} | {name}.factory.local | {port} | http://{name}.factory.local:{port}/{name}/ | nothing | python |"
    text = path.read_text(encoding="utf-8")
    last = [line for line in text.splitlines() if line.startswith("|") and line.rstrip().endswith("|")][-1]
    path.write_text(text.replace(last, last + "\n" + row, 1), encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    p.add_argument("--target", required=True, type=Path)
    p.add_argument("--port", type=int)
    p.add_argument("--registry", type=Path)
    p.add_argument("--no-register", action="store_true")
    args = p.parse_args()
    if not NAME.match(args.name):
        sys.exit(f"--name must be kebab-case: {args.name}")
    target = args.target.expanduser().resolve()
    if target.exists() and any(target.iterdir()):
        sys.exit(f"Target is not empty, refusing to overwrite: {target}")
    registry = args.registry.expanduser().resolve() if args.registry else None
    if registry and not registry.exists():
        sys.exit(f"--registry {registry} doesn't exist")
    ports, names = read_registry(registry)
    if args.name in names:
        sys.exit(f"Name already taken in {registry}: {args.name}")
    port = args.port or next(n for n in range(FIRST_PORT, 65536) if n not in ports)
    if not 1024 < port < 65536 or port in ports:
        sys.exit(f"Port not available: {port}")

    values = {"{{name}}": args.name, "{{port}}": str(port), "{{ENV}}": args.name.upper().replace("-", "_")}
    shutil.copytree(PROJECT, target, dirs_exist_ok=True)
    for path in [f for f in target.rglob("*") if f.is_file()]:
        text = path.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace(key, value)
        path.write_text(text, encoding="utf-8")
    if registry and not args.no_register:
        register(registry, args.name, port)
    print(f"Created {target} (python, port {port})")
    print(f"Registry: {'skipped' if args.no_register or not registry else registry}")


if __name__ == "__main__":
    main()
