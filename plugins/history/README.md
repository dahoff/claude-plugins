# history

A searchable history of your Claude Code sessions. Each interactive session is summarized in the background into a short record: a one-line title, a few sentences of description, the outcome, projects, categories, commits, decisions and follow-ups. Records go into SQLite with full-text search.

## How it works

- **Hooks:** SessionStart and SessionEnd start a background sweep and return at once.
- **Sweep:** finds transcripts in `~/.claude/projects/` that ended cleanly or have been idle for 2 hours, and summarizes them with a stripped-down `claude -p --model haiku` call (about 3k tokens of overhead per call). This uses your existing Claude login. A crashed session is picked up by the next session's sweep. A session that grows later (for example after `--resume`) gets an incremental update.
- **Skipped:** headless `claude -p`/SDK runs, and trivial sessions (fewer than 2 real messages and no commits).

## Install

```
/plugin install history@dahoff
```

Start a new session. Its start hook installs the CLI at `~/.claude/history/bin/cc-history` (and says so the first time) and begins indexing your existing transcripts in the background. The first sweep has no cap and covers every transcript idle for 2 hours or more. It resumes at the next session start if it's interrupted. After that, background sweeps handle at most 10 transcripts each. Check progress with `~/.claude/history/bin/cc-history stats`.

To also force sessions that aren't idle yet, run `~/.claude/history/bin/cc-history sweep --backfill`. A manual sweep waits for any running sweep to finish first.

**Keep your transcripts.** Claude Code deletes transcripts older than `cleanupPeriodDays` (default 30). Set it high in `~/.claude/settings.json`, e.g. `"cleanupPeriodDays": 36500`. Don't set it to 0, which disables transcripts.

## Use

- Ask Claude: "find the session where we set up X" (the `history-search` skill).
- `/history-report last month` writes a report grouped by category and project.
- CLI (`cc-history`): `search`, `show <id>`, `report`, `followups`, `followups close <id>`, `stats`, `sweep`, `resummarize` (re-run every summary after summarizer changes; transcripts Claude Code has already deleted keep their old record).
- Browse in a browser: `cc-history serve` (see below).

Put `~/.claude/history/bin` on your `PATH` to run `cc-history` directly.

## Web app

`cc-history serve` runs a web app at <http://127.0.0.1:8001/>:

- **Overview:** sessions, commits, decisions and projects for 7/30/90 days or all time, activity per day, recent sessions by day, open follow-ups, and work by project and kind.
- **Sessions:** full-text search with project, kind and date filters. Sessions not summarized yet are listed too.
- **Session:** the summary, decisions, commits and follow-ups beside the real conversation, read live from the transcript. Tool calls are folded, and noise is hidden. Copy `claude --resume <id>` or download the `.jsonl`.
- **Projects:** each project's sessions, follow-ups, decisions and commits.
- **Follow-ups:** mark them Done or Drop them (with Undo). Ones older than 30 days are hidden unless you switch them on.
- **Decisions, Commits, Report** (copy as Markdown or print), **Indexing** (summarizer progress and errors).
- **Raw data** at `/data/`: Datasette over the same database, with full-text search set up.

The app needs a few packages that the rest of the plugin doesn't. The first time, install them into `~/.claude/history/app-lib` (pinned in `app-requirements.txt`):

```
cc-history serve --install
```

After that, run `cc-history serve` (`--port`, default 8001). There's no login, so it binds 127.0.0.1 only. To browse from another machine, use an SSH tunnel:

```
ssh -N -L 8001:127.0.0.1:8001 you@host
```

`--host 0.0.0.0` (plus `--allow-host <name>` for the hostname you browse to) exposes it on the network. Anyone who can reach the port can then read your history.

## Data

`~/.claude/history/`: `history.db` (mode 600), `history.log`, `sweep.lock`, `bin/cc-history`.

Environment overrides:

| Variable | Purpose |
|---|---|
| `CLAUDE_HISTORY_DIR` | data directory |
| `CLAUDE_HISTORY_PROJECTS` | transcripts root (default `~/.claude/projects`) |
| `CLAUDE_HISTORY_CLAUDE_CMD` | `claude` executable used for summaries |

## Tests

```
cd plugins/history && python3 -m unittest discover -s tests -t tests
```

The web app tests run when its packages are importable (on `PYTHONPATH` or in `~/.claude/history/app-lib`), and are skipped otherwise.
