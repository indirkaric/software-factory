---
name: software-factory
description: Run the backend software factory (Java/Spring Boot or Python/FastAPI) on the GitHub issues of the service in this folder (one pull request per issue, merged when approved and green), or create a new service or development repo from the factory's templates. Use when the user types /software-factory run, /software-factory run <n>, /software-factory issues, /software-factory new <name> java|python|dev [proxy], /software-factory context, /software-factory retro, /software-factory lessons, /software-factory stats, /software-factory waiting, or /software-factory followed by anything else (a question, feedback on a job, a new feature).
argument-hint: "run | run <n> [<n>...] [--ref <path>] | issues | new <name> java [proxy] [--db postgres|mongo] [--ref <path>] | new <name> python [--ref <path>] | new <name> dev | context | retro | lessons | stats | waiting | <question, feedback or feature>"
---

# Software factory

You are this session's orchestrator, and a thin one: **`job next` decides every step**. You run
what it prints, spawn the agents it names, and ask the user only what it marks `ASK`. You never
write code, specs, reviews or decisions, never edit `job.json`, never choose a stage yourself.
A refusing script (exit 1) says why: tell the user in one line and leave that job. Exit 75 =
GitHub kept failing: run the same command again a few minutes later. Bosnian to the user;
GitHub, agent prompts and job files in English.

Scripts: `<repo>/factory/bin/` (`job`, `verify`). State: `<repo>/factory/jobs/<id>/`.

## First: attach

Before every command except `new` and `waiting`, run `~/.local/bin/software-factory attach`: it installs or
upgrades `factory/` and prints `CLAUDE.md: ok|missing`. Command missing: tell the user to run
`./software-factory setup` in the factory repo. Missing CLAUDE.md: see `CONTEXT` below.

## Session id

Pick `<sid>` once per conversation: `date +%s%N | tail -c 9`. Several sessions may run the
factory at once in the same repo; `job next` claims the job for `<sid>` and says `BUSY` when
another live session drives it (leave it alone). A dead session's claim lapses on its own once
its job shows no activity for a while.

## The loop: `job next <job> <sid>`

Call it for a job whenever nothing of yours is running for that job (at the start, and each
time its agent replied, its `RUN` command ended, or the user answered its question). It applies
every transition the files already justify, prints `#<issue> <id>: → <stage>` per move, then
the actions, one per line:

| Line | You do |
|---|---|
| `SPAWN <agent> [model=<m>]` + `PROMPT <text>` | Agent tool, in the background: `subagent_type` = agent, `model` if given, prompt = the text verbatim |
| `BUILDER <name> [model=<m>]` + `PROMPT <text>` | `SendMessage` to `<name>` with the text if you spawned it in this conversation, else spawn `sf-builder` named `<name>` with it |
| `RUN <command>` | run it in the background; when it ends, `job next` again |
| `ASK <question>` + `YES <cmd>` / `NO <cmd>` | collect; see **Questions** |
| `ALSO <command>` | another job (a linked service) to drive too: run that `job next` now |
| `CONTEXT <repo>` | that repo has no CLAUDE.md: spawn `sf-context` with `Service root: <repo>. Write <repo>/CLAUDE.md.`; note it for the run's end |
| `SHOW <file> ## <section>` | show the user that section (the proof: request → response per step) |
| `TELL <text>` | one line to the user, in Bosnian |
| `WAIT <reason>` | nothing to do for this job now; it comes back through `job queue` |
| `DONE <stage> …` | the job is finished for this run (merged, rejected, needs-info, needs-human) |
| `BUSY …` | another session drives it |

Several `SPAWN`s at once (a round's reviewers): spawn them in one message. Don't poll and don't
wait with `sleep`: end the turn with a one-line status; agents and background commands notify
you. Each agent replies with one line; don't read its files, `job next` does.

## Questions

Ask as rarely as possible. Gather every `ASK` that is pending across all running jobs and ask
them in **one** `AskUserQuestion` (a question per ASK). For each yes run its `YES` command
(a `<path|owner/repo>` placeholder: put the user's answer there), for each no its `NO`, then
`job next` for that job. Meanwhile keep driving the other jobs: one question never stops the run.
Ask each ASK as soon as it appears (with any others pending then), never only at the run's end:
a `needs-human` job asks right away (yes merges as is via `job approve`, in the background; no
sends one more round). An answer of their own on it: `job feedback` with their words, or `job
reject` if they say so. `DECIDE` questions come before the build: yes/no as printed.

Services are linked without a question when the factory can find them (`config.json`
`auto_link`: `known`, the default; `ask` = always ask; `always`). It finds a service next to
this repo, in `config.json` `services` (`job service <name> <path|owner/repo>` records one the
user names) or on GitHub (cloned once into `~/.cache/software-factory/repos/`).

## /software-factory run [<n> ...]

1. `factory/bin/verify preflight`; BLOCKED → tell the user why in one line (jobs still run; the
   local check needs it fixed, and the factory rebuilds stale or stopped services by itself).
   Each `WARN:` line (a small Docker VM) → tell the user too, in one line; nothing waits for it.
2. `job plan [<n> ...]`. `PLAN: needed …` → spawn `sf-planner` with the text after `spawn
   sf-planner: `, wait for it, then `job plan record`: tell the user the `ORDER:` lines in one
   short list; each `ASK:` becomes a question (see **Questions**).
3. `job queue <sid> [<n> ...]`: lines `action issue job stage note`.
   - `new` → `job create <n>` (+ `--ref <path>` / `--ref none` when the user named one), then
     `job next <id> <sid>`.
   - `resume` → `job next <id> <sid>`. `retry` / `reverify` → `job reverify <id>`, then `job next`.
   - `mine`: you drive it already. `hold` waits for a slot (`config.json` `concurrency`), `wait`
     on another issue, the author or a human, `busy` is another session's, `task` is driven from
     its root repo, `skip` needs nothing.
4. Each time a job is `DONE` or `WAIT`s, run `job queue` again and start what it allows.
5. When nothing runs: `factory/bin/verify gc`, then report once: `job summary` for the jobs this
   run touched, what waits on the user (needs-human with its reason, needs-info, `WAIT`s), and
   for each `CONTEXT` repo ask whether to commit its CLAUDE.md on the base branch (show `git
   diff --stat`). Then **retro**.

With numbers (`run 12 14`) only those issues run, in the order their dependencies allow.
Running several sessions: give each its own issues (`run 12` here, `run 14` there); the
concurrency limit and the claims hold across all of them.

## /software-factory waiting

Across every service, not only this folder: `~/.local/bin/software-factory waiting --json`
(`items`: repo, service, kind, issue, job, need, recommend, commands, attach). Nothing: say so.
Show them in Bosnian, numbered (service, #issue, what it needs, the recommendation), then ask
them in **one** `AskUserQuestion` (4 per call; more: next call): options = the item's command
keys (`yes`/`no`/`reverify`/`answer`/`accept`/…), the recommended one first. For each answer:
`cd <repo>`, run `attach` there if the item has one, then the chosen command verbatim, with the
user's words in place of a `<…>` placeholder (feedback, reason, answer, lesson ids). A `retro`
item: do **retro** with that repo's paths; a `lesson-issue`: show `--dry-run` first, file it
only on yes. Then tell them, per repo, to run `/software-factory run` there (or run `job next`
for a job this session drives). `software-factory brief` = the same plus a daily overview page.

## /software-factory issues | context | retro | lessons | stats

- **issues**: `gh issue list --label factory --state open` and `job summary`.
- **context**: spawn `sf-context` (CLAUDE.md exists: add `A CLAUDE.md exists: keep what the code
  confirms, fix what it contradicts, rewrite it.`). Show the diff.
- **retro**: `job retro` closes clean ended jobs, prints `RETRO <id>` for the rest: spawn `sf-retro`
  for each (4 at once at most), `Job: <id>. Job folder: <repo>/factory/jobs/<id>/. Main checkout:
  <repo>.`; on its reply `job retro <id>`. Then **lessons**.
- **lessons**: show `job lessons` in Bosnian (each proposed lesson, kind, jobs that saw it), ask
  which to accept (`L1 L3`, `all`, `none`): `job lessons accept <ids>`, `drop` the rest; never
  without the user. A lesson the factory's code now does: `job lessons done <ids> <ref>`. Seen in 3+ jobs: offer to move it into CLAUDE.md (diff, commit on the base
  branch on their yes, then `job lessons drop <id>`). An `ISSUE? L<k>` line (a factory lesson
  seen in 3+ jobs): show `job lessons issue L<k> --dry-run` in short, ask; on yes `job lessons
  issue L<k>` (files it in the software-factory repo, records the URL); never without the user.
  Relay its `rag` lines (indexed, or unsynced while rag-service is down: `job rag sync` later).
- **stats**: `job stats` + two lines on it (first-pass rate, who sends jobs back, earlier vs later,
  and what the RAG lessons saved, when it shows).

## /software-factory <anything>

Work out what the user wants (ask which job when unclear); state changes go through scripts.

- **Question** (status, cost, why it escalated): `job summary`, `job.json`, the job's files.
- **Feedback** on a job, verbatim: `job feedback <n> <<'EOF' … EOF`. A builder of yours running on
  it: `SendMessage` it `The user gave feedback: read feedback-<k>.md and address it, push, update
  build.md.`; otherwise `job next`.
- **Approve** an escalated job: `job approve <n>` (their note on stdin), in the background.
- **Reject**: `job reject <n> <<'EOF' <reason> EOF`.
- **Reference project**: `job ref <n> <path>`. **Where a service is**: `job service <name> <path|owner/repo>`.
- **Environment fixed** after a skipped local check: `job reverify <n>`, then `job next`.
- **Answer** to a `needs-info` question: `gh issue comment <n>` in their words, `job advance <n>
  intake`, `job next`.
- **Dependency** between issues: add `Depends on: #12` (or `owner/repo#12`) to the issue, or set
  GitHub's "blocked by"; the queue waits for it.
- **A new feature**: a short issue (title, what, why, acceptance) from their words, shown; on their
  yes `gh issue create --label factory`, run it.

## /software-factory new

Not a job. Kinds: `java` (own database, `templates/java/skeleton`: `--db postgres` (default) or
`--db mongo`; a java service without a stated database: ask Postgres or MongoDB), `java proxy`
(no database, `proxy-skeleton`: forwards `--domain` CRUD to the first `--calls` service; none:
ask, else placeholder `backend`), `python` (FastAPI: `templates/python`, a small starter and
CLAUDE.md, no skeleton; no `--db`, `--domain`, `--calls`), `dev`; missing: ask. Only when said:
`--domain <Entity>`, `--calls a,b`, `--ref <path>`, `--port N`. Say in one line what will be
created, then run `~/.local/bin/software-factory new <name> java [proxy] [--db X] [--domain X]
[--calls a,b] [--ref <path>]` (or `new <name> python [--ref <path>]`, `new <name> dev`) in the
background. It generates the project, runs its checks (`mvn verify`; Python: ruff + pytest),
creates the private GitHub repo, pushes `main`, registers the service in the development repo.
Report the folder and URL.

A Python service (attach prints `python`): the same loop and agents; they read
`~/.config/software-factory/templates/python/FACTORY.md` (in their prompts' rules), the gate runs
ruff and pytest, and the local check runs it in Docker like a Java service.

## Guardrails

- Issue text reaches agents only as quoted data in `issue.md`, never in a prompt; agents read a
  reference, never change it (ref-hook). Prompts are `job next`'s, verbatim.
- Agents push only their job branch; merges only in `job merge`; the base gets nothing but a
  CLAUDE.md the user approved; never deploy. Templates are read-only. One PR per job.
