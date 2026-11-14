# History web app: design

Date: 2026-11-14. Status: built (v1, history plugin 0.2.0).

## Goal

A browser view over the history plugin's SQLite database (`~/.claude/history/history.db`). The main job is finding a recent conversation fast. It also shows rollups, reads full transcripts, and lets you triage follow-ups. Datasette is mounted inside the same app, not run on its own.

## Shape

- **One Python ASGI app.** Starlette serves pages from Jinja templates. Datasette 0.65 is mounted at `/data/` with `base_url=/data/`. A small dispatcher sends `/data/*` to Datasette and everything else to Starlette. Datasette's startup runs from the Starlette lifespan.
- **Code:** `plugins/history/scripts/historyapp/`, which reuses `historylib` (db, config, transcript rules).
  - `queries.py`: read queries.
  - `conversation.py`: JSONL to display items.
  - `render.py`: Jinja filters and Markdown.
  - `server.py`: routes and the Datasette mount.
- **Install:** the plugin core stays stdlib-only. `cc-history serve --install` runs `pip install --target ~/.claude/history/app-lib -r app-requirements.txt` with pinned versions. This machine has no venv, uv or pipx. `cc-history serve` adds that directory to `sys.path`.
- **No build step, no CDN.** Server-rendered HTML with about 250 lines of vanilla JS. IBM Plex fonts are bundled (OFL).

## Screens

| Path | Purpose |
|---|---|
| `/` | Overview: range 7d/30d/90d/all. Totals with change against the previous period, activity bars, recent sessions by day, sessions not summarized yet, open follow-ups, work by project and by kind |
| `/sessions` | FTS search (newest first or best match) with project, kind and range filters, grouped by day, paged |
| `/sessions/{id}` | Summary and conversation. Sidebar: outline of your messages, decisions, commits, follow-ups, details (cost, model, lines changed). Resume command copy, `.jsonl` download, raw record link |
| `/projects`, `/projects/{name}` | Project table with 12-week sparklines. Project page has totals, activity, and tabs for sessions, follow-ups, decisions and commits |
| `/followups` | Open/Done/Dropped/All, project filter, "include older than 30 days" switch. Done / Drop / Reopen with Undo |
| `/decisions` | FTS over decisions, grouped by session |
| `/commits` | Commits with subject/SHA search and repo filter |
| `/report`, `/report.md` | Period report grouped by kind of work. Copy as Markdown (same format as the CLI) or print |
| `/status` | Summarizer state, waiting/skipped/failed counts, errors, recent log |
| `/data/` | Datasette, with the FTS settings found earlier |

## Transcript rendering

- **Shown in full:**
  - Your messages: typed, or queued while Claude was working.
  - Slash and `!` commands.
  - Claude's text, as Markdown with raw HTML disabled.
- **Folded or collapsed:**
  - Consecutive tool calls fold into one row. Each call expands to show its input and output. Edit and Write show as diffs. Output is cut at 12 KB.
  - Subagent reports, skill text and compaction summaries are collapsed and labelled.
  - Compactions, interruptions, background-task notices and scheduled runs show as timeline markers.
- **Hidden:** thinking, system reminders, hook output, attachments, API request records.

Parsing follows `historylib.transcript` (sidechains skipped, `_is_injected` for reports). Results are cached by path, size and mtime.

## Sessions not summarized yet

Transcripts modified in the last 7 days that have no summary appear in a separate box, titled by the custom/AI title or the first prompt. A session counts as active if its last message was under 2 hours ago. Search matches their title and first prompt. Their session page works from the transcript alone.

## Safety

- There is no auth, so the app binds 127.0.0.1. Remote access is through an SSH tunnel.
- A Host allowlist (blocks DNS rebinding) covers both the app and Datasette.
- POSTs need an `X-History: 1` header, which a cross-site form can't send.
- Downloads are limited to files under the projects root.

## Later

- Full-text search over transcript contents, not just summaries.
- Subagent transcripts (`<id>/subagents/*.jsonl`) linked from Agent calls.
- Editing titles and summaries.
- A systemd user unit for always-on serving.
