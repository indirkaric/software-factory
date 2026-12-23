#!/usr/bin/env python3
"""Every service repo with an attached factory/, read together (only reads).

  fleet.py repos [dir ...]                      the repos found
  fleet.py waiting [--json] [dir ...]           what waits on the user, across them
  fleet.py brief [--json] [--no-github] [--out <dir>] [dir ...]
                                                the daily brief: JSON + an HTML page

A repo is found in: the projects dir (config.env PROJECTS_DIR), each found repo's config.json
`services`, the development repo's platform.md, ~/.cache/software-factory/repos/<owner>/<repo>,
~/.config/software-factory/repos (every repo `software-factory attach` saw) and the dirs given.
Each repo is read by this checkout's kit/factory/bin/job (SF_REPO=<repo>), so an older factory/
in a repo is read with the newest code; the commands printed are the repo's own.
"""

import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
JOB = HERE / "kit/factory/bin/job"
CONF = Path(os.environ.get("SF_CONF", Path.home() / ".config/software-factory"))
CACHE = Path(os.environ.get("SF_REPO_CACHE", Path.home() / ".cache/software-factory/repos"))
RUN = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "software-factory" / "run"
OWNER_REPO = re.compile(r"^(?:github:|https://github\.com/|git@github\.com:)?([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def cfg(key):
    f = CONF / "config.env"
    if not f.exists():
        return None
    vals = [l.split("=", 1)[1].strip() for l in f.read_text().splitlines() if l.startswith(f"{key}=")]
    return vals[-1] if vals else None


def projects_dir():
    return Path(os.path.expanduser(cfg("PROJECTS_DIR") or "~/Desktop/projects"))


def attached(p):
    return (p / "factory/bin/job").exists() and (p / "factory/config.json").exists()


def service_path(value, repo):
    """A config.json `services` value as a local path (a GitHub one: its cached clone)."""
    m = OWNER_REPO.match(value)
    if m and not value.startswith(("/", "~", ".")):
        return CACHE / m.group(1) / m.group(2)
    p = Path(os.path.expanduser(value))
    return p if p.is_absolute() else repo / p


def find_repos(extra=()):
    found, seen = [], set()

    def add(p):
        try:
            p = Path(p).expanduser().resolve()
        except OSError:
            return
        if p in seen or not p.is_dir():
            return
        seen.add(p)
        if attached(p):
            found.append(p)

    proj = projects_dir()
    for d in sorted(proj.iterdir()) if proj.is_dir() else []:
        add(d)
    for d in sorted(CACHE.glob("*/*")) if CACHE.is_dir() else []:
        add(d)
    reg = CONF / "repos"
    for line in reg.read_text().splitlines() if reg.exists() else []:
        if line.strip():
            add(line.strip())
    dev = proj / (cfg("DEV_REPO") or "development") / "platform.md"
    if dev.exists():
        for name in re.findall(r"^\|\s*([a-z0-9][a-z0-9-]*)\s*\|", dev.read_text(), re.M):
            add(proj / name)
            for d in CACHE.glob(f"*/{name}") if CACHE.is_dir() else []:
                add(d)
    for e in extra:
        add(e)
    for repo in list(found):  # config.json services of each found repo (may add more)
        try:
            services = json.loads((repo / "factory/config.json").read_text()).get("services") or {}
        except ValueError:
            services = {}
        for value in services.values():
            add(service_path(value, repo))
    return found


def stamp():
    """The same hash `software-factory` writes to factory/.stamp."""
    h, root = hashlib.sha1(), HERE / "kit/factory"
    for f in sorted(p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        h.update(str(f.relative_to(root)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def job_json(repo, *args):
    """Run this checkout's job script on <repo>: (parsed JSON, None) or (None, why)."""
    res = subprocess.run([sys.executable, str(JOB), *args], cwd=repo, capture_output=True, text=True,
                         env={**os.environ, "SF_REPO": str(repo)}, timeout=300)
    if res.returncode != 0:
        return None, (res.stderr or res.stdout).strip()[-300:]
    try:
        return json.loads(res.stdout), None
    except ValueError:
        return None, res.stdout.strip()[-300:]


def collect(repos, *args):
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(zip(repos, pool.map(lambda r: job_json(r, *args), repos)))


def outdated(repo, want):
    f = repo / "factory/.stamp"
    return not f.exists() or f.read_text().strip() != want


# ---- waiting ---------------------------------------------------------------------------


def waiting(repos):
    want, items, errors = stamp(), [], []
    for repo, (data, err) in collect(repos, "waiting", "--json"):
        if err:
            errors.append({"repo": str(repo), "error": err})
            continue
        for it in data:
            if outdated(repo, want):
                it["attach"] = f"software-factory attach {repo}"
            items.append(it)
    return items, errors


def print_waiting(items, errors, repos):
    print(f"{len(items)} item(s) wait on you in {len({i['repo'] for i in items})} of {len(repos)} repo(s)")
    for n, it in enumerate(items, 1):
        ref = f" #{it['issue']} {it['job']}" if it.get("job") else ""
        print(f"\n{n}. [{it['service']}] {it['kind']}{ref}: {it['need']}")
        print(f"   recommend: {it['recommend']}")
        if it.get("attach"):
            print(f"   first (factory/ is older): {it['attach']}")
        for k, v in it["commands"].items():
            print(f"   {k}: {v}")
    for e in errors:
        print(f"\n! {e['repo']}: {e['error']}")


# ---- brief -----------------------------------------------------------------------------


def containers():
    """sfv-* containers (local-check runs) and which of them no verify lease explains."""
    res = subprocess.run(["docker", "ps", "-a", "--filter", "name=sfv-", "--format",
                          '{{.Names}}|{{.State}}|{{.RunningFor}}|{{.Label "com.docker.compose.project"}}'],
                         capture_output=True, text=True)
    if res.returncode != 0:
        return [], (res.stderr or "docker unavailable").strip()[-200:]
    leased = set()
    for f in RUN.glob("*.json") if RUN.is_dir() else []:
        try:
            leased.add(json.loads(f.read_text()).get("project"))
        except (OSError, ValueError):
            pass
    out = []
    for line in res.stdout.splitlines():
        name, state, age, project = (line.split("|") + ["", "", ""])[:4]
        if state != "running" or project not in leased:
            out.append({"name": name, "state": state, "age": age, "project": project,
                        "command": f"docker rm -f {name}"})
    return out, None


def verify_ps(repos):
    for repo in repos:
        try:
            res = subprocess.run([str(repo / "factory/bin/verify"), "ps"], cwd=repo, capture_output=True,
                                 text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if res.returncode == 0:
            return {"repo": str(repo), "lines": res.stdout.strip().splitlines(),
                    "command": f"{repo}/factory/bin/verify gc"}
    return None


def brief(repos, github=True):
    args = ["brief"] + ([] if github else ["--no-github"])
    want, per = stamp(), []
    for repo, (data, err) in collect(repos, *args):
        per.append(data or {"repo": str(repo), "service": repo.name, "error": err})
        if data and outdated(repo, want):
            data["attach"] = f"software-factory attach {repo}"
    ok = [p for p in per if "error" not in p]
    costs = [{**c, "service": p["service"]} for p in ok for c in p["costs"]]
    sfv, docker_err = containers()
    return {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repos": [p["repo"] for p in per],
        "errors": [{"repo": p["repo"], "error": p["error"]} for p in per if "error" in p],
        "waiting": [w for p in ok for w in p["waiting"]],
        "stuck": [{**s, "service": p["service"]} for p in ok for s in p["stuck"]],
        "prs": [{**r, "service": p["service"]} for p in ok for r in p["prs"]],
        "pr_errors": [{"service": p["service"], "error": p["pr_error"]} for p in ok if p.get("pr_error")],
        "leftovers": {"worktrees": [{**w, "service": p["service"]} for p in ok for w in p["worktrees"]],
                      "containers": sfv, "docker_error": docker_err, "verify_ps": verify_ps(repos)},
        "stats": [{"service": p["service"], **p["stats"]} for p in ok],
        "expensive": sorted(costs, key=lambda c: -c["cost_usd"])[:3],
        "lesson_issues": [{**x, "service": p["service"]} for p in ok for x in p["lesson_issues"]],
        "outdated": [p["attach"] for p in ok if p.get("attach")],
    }


CSS = """
:root{--bg:#f7f7f5;--card:#fff;--fg:#1d1d1b;--muted:#6b6b66;--line:#e3e3de;--code:#f0f0ec;--warn:#b3261e;--ok:#2e7d32}
@media (prefers-color-scheme: dark){:root{--bg:#161615;--card:#20201f;--fg:#ececea;--muted:#a3a39e;--line:#33332f;--code:#2a2a28;--warn:#f28b82;--ok:#81c995}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:24px 16px}h1{font-size:22px;margin:0 0 4px}
h2{font-size:16px;margin:28px 0 8px;display:flex;gap:8px;align-items:baseline}h2 small{color:var(--muted);font-weight:400}
.meta{color:var(--muted);font-size:13px}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin:8px 0}
.card b{font-weight:600}.tag{font-size:12px;color:var(--muted);margin-right:6px}.rec{color:var(--ok);font-size:14px;margin:4px 0}
.bad{color:var(--warn)}pre{background:var(--code);border-radius:6px;padding:6px 8px;margin:4px 0;white-space:pre-wrap;word-break:break-all;font-size:12.5px;cursor:copy}
table{border-collapse:collapse;width:100%;font-size:13.5px}td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left}
.empty{color:var(--muted);font-size:14px}
"""


def esc(x):
    return html.escape(str(x))


def cmd_block(commands):
    return "".join(f'<div class="tag">{esc(k)}</div><pre title="click to copy">{esc(v)}</pre>' for k, v in commands.items())


def render(b):
    parts = [f"<h1>Factory brief</h1><div class='meta'>{esc(b['at'])} · {len(b['repos'])} repos: "
             + esc(", ".join(Path(r).name for r in b["repos"])) + "</div>"]

    def sec(title, cards, empty="nothing"):
        parts.append(f"<h2>{esc(title)} <small>{len(cards)}</small></h2>")
        parts.extend(cards or [f"<div class='empty'>{esc(empty)}</div>"])

    sec("Waits on you", [
        f"<div class='card'><span class='tag'>{esc(w['service'])} · {esc(w['kind'])}</span>"
        + (f"<b>#{esc(w['issue'])} {esc(w['job'])}</b>" if w.get("job") else "")
        + f"<div>{esc(w['need'])}</div><div class='rec'>recommend: {esc(w['recommend'])}</div>"
        + cmd_block(w["commands"]) + "</div>" for w in b["waiting"]])
    sec("Stuck jobs", [
        f"<div class='card'><span class='tag'>{esc(s['service'])}</span><b>#{esc(s['issue'])} {esc(s['job'])}</b>"
        f"<div class='bad'>{esc(s['why'])}</div>{cmd_block({'resume': s['command']})}</div>" for s in b["stuck"]])
    sec("Pull requests: red CI or conflicts", [
        f"<div class='card'><span class='tag'>{esc(p['service'])}</span><b><a href='{esc(p['url'])}'>#{esc(p['number'])}</a> "
        f"{esc(p['title'])}</b><div class='bad'>" + esc(", ".join((["conflict"] if p["conflict"] else [])
                                                              + [f"red: {r}" for r in p["red"]]))
        + f"</div>{cmd_block({'act': p['command']})}</div>" for p in b["prs"]]
        + [f"<div class='empty'>{esc(e['service'])}: GitHub not read ({esc(e['error'])})</div>" for e in b["pr_errors"]])
    lo = b["leftovers"]
    sec("Leftovers", [
        f"<div class='card'><span class='tag'>{esc(w['service'])} · worktree</span>{esc(w['path'])}"
        f" ({esc(w['stage'] or 'no job')}){cmd_block({'remove': w['command']})}</div>" for w in lo["worktrees"]]
        + [f"<div class='card'><span class='tag'>container</span>{esc(c['name'])} {esc(c['state'])}, {esc(c['age'])} "
           f"({esc(c['project'])}){cmd_block({'remove': c['command']})}</div>" for c in lo["containers"]]
        + ([f"<div class='card'><span class='tag'>verify ps</span><pre>{esc(chr(10).join(lo['verify_ps']['lines']))}</pre>"
            + cmd_block({"clean up": lo["verify_ps"]["command"]}) + "</div>"] if lo.get("verify_ps") else []))
    def cell(g):
        return f"<td>{int(100 * g['first_pass'])}% · {g['rounds']}</td>" if g and g.get("jobs") else "<td>-</td>"

    rows = "".join(
        f"<tr><td>{esc(s['service'])}</td><td>{s['merged']}/{s['rejected']}</td>"
        + cell(s["all"]) + cell(s["earlier"]) + cell(s["later"])
        + f"<td>{esc(', '.join(f'{k} {v}' for k, v in s['sent_back_by'].items() if v))}</td></tr>" for s in b["stats"])
    parts.append("<h2>Trend per service <small>first-pass · rounds</small></h2><table><tr><th>service</th>"
                 "<th>merged/rejected</th><th>all</th><th>earlier half</th><th>later half</th><th>sent back by</th></tr>"
                 + rows + "</table>")
    sec("Most expensive jobs, last day", [
        f"<div class='card'><span class='tag'>{esc(c['service'])}</span><b>${c['cost_usd']:.2f}</b> #{esc(c['issue'])} "
        f"{esc(c['job'])} · {esc(c['stage'])}, round {esc(c['round'])}, {esc(c['time'])}</div>" for c in b["expensive"]])
    sec("Factory lessons ready to become issues", [
        f"<div class='card'><span class='tag'>{esc(x['service'])} · {esc(x['id'])} · seen {esc(x['seen'])}×</span>"
        f"<div>{esc(x['text'])}</div>{cmd_block({'show': x['show'], 'file it': x['command']})}</div>"
        for x in b["lesson_issues"]])
    if b["outdated"] or b["errors"]:
        sec("Notes", [f"<div class='card'>factory/ older than installed: {cmd_block({'attach': a})}</div>"
                      for a in b["outdated"]]
            + [f"<div class='card bad'>{esc(e['repo'])}: {esc(e['error'])}</div>" for e in b["errors"]])
    script = ("<script>document.querySelectorAll('pre[title]').forEach(p=>p.onclick=()=>"
              "navigator.clipboard&&navigator.clipboard.writeText(p.textContent))</script>")
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
            f"content='width=device-width,initial-scale=1'><title>Factory brief</title><style>{CSS}</style></head>"
            f"<body><main>{''.join(parts)}</main>{script}</body></html>\n")


def print_brief(b, out):
    lo = b["leftovers"]
    print(f"brief of {len(b['repos'])} repo(s): {len(b['waiting'])} waiting, {len(b['stuck'])} stuck, "
          f"{len(b['prs'])} PR(s) red/conflicting, {len(lo['worktrees'])} leftover worktree(s), "
          f"{len(lo['containers'])} stale sfv container(s), {len(b['lesson_issues'])} lesson(s) ready as issues")
    for c in b["expensive"]:
        print(f"  ${c['cost_usd']:.2f}  {c['service']} #{c['issue']} {c['job']} ({c['stage']}, round {c['round']})")
    for e in b["errors"]:
        print(f"  ! {e['repo']}: {e['error']}")
    print(f"page: {out / 'latest.html'}\njson: {out / 'latest.json'}")


def main(argv):
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__.strip())
        return
    cmd, rest = argv[0], argv[1:]
    flags = {a for a in rest if a in {"--json", "--no-github"}}
    out = None
    if "--out" in rest:
        i = rest.index("--out")
        out = Path(rest[i + 1]).expanduser()
        rest = rest[:i] + rest[i + 2:]
    dirs = [a for a in rest if a not in flags]
    repos = find_repos(dirs)
    if cmd == "repos":
        for r in repos:
            print(r)
    elif cmd == "waiting":
        items, errors = waiting(repos)
        if "--json" in flags:
            print(json.dumps({"items": items, "errors": errors}, indent=1))
        else:
            print_waiting(items, errors, repos)
    elif cmd == "brief":
        b = brief(repos, github="--no-github" not in flags)
        out = out or Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "software-factory/brief"
        out.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y-%m-%d")
        for name in (f"brief-{day}", "latest"):
            (out / f"{name}.json").write_text(json.dumps(b, indent=1) + "\n")
            (out / f"{name}.html").write_text(render(b))
        print(json.dumps(b, indent=1)) if "--json" in flags else print_brief(b, out)
    else:
        sys.exit(f"fleet: unknown command {cmd}\n\n{__doc__.strip()}")


if __name__ == "__main__":
    main(sys.argv[1:])
