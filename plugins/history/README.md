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

Start a new session so the hooks run once. That also installs the CLI at `~/.claude/history/bin/history`. Then summarize your existing transcripts in one go:

```
~/.claude/history/bin/history sweep --backfill
```

**Keep your transcripts.** Claude Code deletes transcripts older than `cleanupPeriodDays` (default 30). Set it high in `~/.claude/settings.json`, e.g. `"cleanupPeriodDays": 36500`. Don't set it to 0, which disables transcripts.

## Use

- Ask Claude: "find the session where we set up X" (the `history-search` skill).
- `/history-report last month` writes a report grouped by category and project.
- CLI: `history search`, `show <id>`, `report`, `followups`, `followups close <id>`, `stats`, `sweep`.
- Browse, search and export in a browser: `datasette ~/.claude/history/history.db`.

## Data

`~/.claude/history/`: `history.db` (mode 600), `history.log`, `sweep.lock`, `bin/history`.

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
