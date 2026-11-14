# History plugin: design

Date: 2026-11-13
Status: draft, awaiting approval

## Intent

Keep a short, searchable record of every Claude Code session. Each record says what the session was about, what came out of it, and what was decided, so that:

- the user can find a past conversation ("which session did we fix X in?", "why did we pick Y?") and reopen it with `claude --resume <id>`;
- Claude can search past sessions when the user says "look up the conversation where we discussed …";
- the user can produce a report of what they worked on over a period, grouped by project and category.

The full transcript stays the source of truth. A record is a pointer to it with enough summary to decide whether to open it.

## Goals

- Save reliably, including when a session crashes or is killed. Nothing depends on a clean exit.
- Keep records high-level and terse: a one-line title, a short body, the outcome.
- Make every text field searchable, with decisions searchable on their own.
- Tag sessions with the projects actually worked on (possibly several) and with categories from a fixed list.
- Track follow-ups and mark them resolved when a later session finishes them.
- Backfill records for transcripts that already exist.
- Use a plain SQLite schema that Datasette can browse, search and export without extra work.
- Stay cheap: small Haiku calls with no interactive overhead, incremental updates, and compact search output.

## Non-goals (v1)

- A custom browser UI. The user will try Datasette first.
- Semantic or vector search. FTS5 keyword search only.
- Injecting past context into sessions automatically.
- Showing open follow-ups at session start. This may come later.
- Recording files touched. The transcript has them.
- Sync or sharing across machines.
- Scheduled digests. `history-report` covers "last week" when asked.

## Anti-goals (failure even if it works)

- Vague, generic summaries that nobody would search. Summary quality matters more than infrastructure.
- Slowing down session start or exit. Hooks must return at once and do all work in a detached background process.
- The summarizer summarizing its own runs, or hooks triggering themselves in a loop.
- Losing or duplicating records: two sweeps running at once, or one failed summary blocking the rest.

## Constraints and facts found

- Transcripts are at `~/.claude/projects/<dir-slug>/<session-id>.jsonl`, one JSON object per line. Entry types include `user`, `assistant`, `system`, `attachment`, `ai-title` and others. Entries carry `cwd`, `gitBranch`, `sessionId`, `timestamp`, `isSidechain` and `isMeta`. Message content is a string or a list of blocks (`text`, `thinking`, `tool_use`, `tool_result`).
- Subagent transcripts are at `<dir-slug>/<session-id>/subagents/*.jsonl`. They are ignored; the parent session covers them.
- Commits appear in Bash tool results as `[<branch> <sha>] <subject>`. The entry's `cwd`, plus any `cd`/`git -C` in the matching `tool_use` command, identifies the repo.
- There are about 110 top-level transcripts today. Claude Code deletes transcripts older than `cleanupPeriodDays` (default 30). The user is raising this setting; it is outside the plugin.
- Headless `claude` supports `-p`, `--model haiku`, `--json-schema`, `--output-format json` and `--no-session-persistence`.
- Python 3 stdlib `sqlite3` on this machine supports FTS5 (SQLite 3.45). Use no third-party dependencies.
- Plugins install by copy into `~/.claude/plugins/cache/...`. Scripts must be addressed through `${CLAUDE_PLUGIN_ROOT}`, not repo paths.

## Approaches considered

- **A. Hooks + Python script calling `claude -p --model haiku` (chosen).** Runs on the user's existing subscription, with no API key or separate billing. Startup is a few seconds slower per call, which doesn't matter in a background job.
- **B. Hooks + direct Anthropic API.** Faster and cleaner, but needs an API key and separate billing. Not worth it for single-user use.
- **C. In-session `/history-save` skill where Claude writes the summary.** Best quality, but depends on someone remembering to run it, so it fails the reliability goal. It could later be added on top of A as an optional "enrich this record".

## Design

### Plugin layout

New plugin `plugins/history/`, registered in `marketplace.json`:

- `.claude-plugin/plugin.json`
- `hooks/hooks.json`: SessionStart and SessionEnd hooks
- `scripts/history.py`: the single CLI holding all logic
- `skills/history-search/SKILL.md`
- `skills/history-report/SKILL.md`
- tests (stdlib `unittest`) with small fixture transcripts

### Data location

`~/.claude/history/`, overridable with the `CLAUDE_HISTORY_DIR` env var:

- `history.db` with mode 600
- `sweep.lock`
- `history.log`, kept small and rotated

### Triggers

- **SessionEnd:** records that the session ended cleanly (from the hook input's `session_id`/`transcript_path`), then starts a detached sweep.
- **SessionStart:** if the session is a resume of a known session, clears its `ended_cleanly` flag so it isn't summarized while still active. Then starts a detached sweep. This catches sessions that crashed or were killed.
- Both hooks exit 0 right away; any error in the hook is swallowed. If `CLAUDE_HISTORY_SUMMARIZER=1` is set, the hooks exit immediately and do nothing.
- A sweep takes an exclusive non-blocking `flock` on `sweep.lock`. If another sweep holds it, the new one exits.

### Which sessions a sweep processes

A top-level transcript is eligible when:

- it is an interactive session: entries have `"entrypoint":"cli"`. Headless runs (`sdk-cli`, i.e. `claude -p`/SDK) are skipped and recorded as `skipped`; **and**
- it has ended cleanly, or its mtime is at least 2 hours old; **and**
- its current size differs from the size stored when it was last processed. This covers new sessions and resumed sessions that grew; a resumed session is re-summarized.

Before summarizing, trivial sessions are skipped: fewer than 2 substantive user messages and no commits. They are recorded as `skipped` with their size, so they aren't reconsidered unless they grow.

Summarizer failures are recorded with an attempt count. A failed session is retried on later sweeps, up to 3 attempts, then left as `failed` until it grows again.

Each sweep processes at most N sessions (default 10) so it stays bounded. Backfill removes the cap.

### Condensing a transcript

The summarizer receives:

- metadata: session id, start and end timestamps, the `cwd` and branch values seen, and the `ai-title` if present;
- user text messages, excluding `isMeta`, tool results, system reminders and command caveats;
- assistant `text` blocks (no thinking, no tool inputs or outputs);
- commits extracted from tool results, as repo + sha + subject;
- candidate project names (see Project names below);
- open follow-ups for those candidate projects, with ids.

The condensed text is capped at about 40k characters (about 10k tokens). If longer, keep the start and the end and mark the cut.

**Incremental updates:** when a summarized session grows, send the existing record (title, body, outcome, decisions, follow-ups) plus only the transcript entries added since `processed_size`, and ask for the updated record. Re-summarize from scratch only for backfill or when no record exists.

### Project names

A project is the **main repo's name**, not the worktree's: use the basename of the directory containing `git rev-parse --git-common-dir`. A session in `.../claude-plugins/.worktrees/feature-x` is tagged `claude-plugins`.

When the path no longer exists (deleted worktrees and temp dirs, common in backfill), infer the name from the path: strip a trailing `/.worktrees/<name>` or `/.claude/worktrees/<name>` segment and take the basename of what remains.

A directory that isn't a repo gets its basename as a candidate, except the home directory and `/tmp`-style paths, which give no candidate. The summarizer may still add a project it can see was clearly worked on. A session may end up with no projects. *(Builder-check call.)*

### Summarizer call

```
cd ~/.claude/history && CLAUDE_HISTORY_SUMMARIZER=1 claude -p --model haiku \
  --no-session-persistence --output-format json --json-schema <schema> \
  --system-prompt "<summarizer prompt>" --tools "" --strict-mcp-config \
  --disable-slash-commands
```

The flags strip the interactive overhead (default system prompt, tool definitions, MCP servers, skill listings). Running from `~/.claude/history` keeps project CLAUDE.md files out. The builder should:

- test whether `--bare` works with the user's subscription login and, if so, prefer it;
- check the `usage` in the JSON output to confirm that per-call overhead is small relative to the transcript.

The transcript is sent on stdin, with a timeout of a few minutes. Output schema:

| Field | Content |
|---|---|
| `title` | ≤ 80 chars, terse; may list several topics |
| `body` | 2–5 sentences: what was discussed or done |
| `outcome` | what came out: commits, an agreement, something learned, or "nothing concluded" |
| `projects` | list; prefer the candidate names, add others only if clearly worked on |
| `categories` | 1–3 from the fixed list |
| `decisions` | list of `{decision, rationale}`; only real choices made, may be empty |
| `followups` | list of `{text, project}`; work explicitly left open, may be empty. `project` is one of this session's `projects`, or null *(builder-check call)* |
| `resolved_followups` | ids from the provided open list that this session finished |

The prompt must push for specific nouns (names of features, tools, files and errors) over generic phrasing. It should also tell the model to write nothing rather than pad.

**Categories (fixed):** feature development, bug fix / debugging, refactor, design / technical discussion, research / learning, integration / setup / config, tooling / infrastructure, docs, review, other.

### Schema

```
sessions(id PK, transcript_path, started_at, ended_at, start_dir, branch,
         title, body, outcome, status [summarized|skipped|failed],
         processed_size, ended_cleanly, attempts, error, summarized_at, model)
session_projects(session_id, project)
session_categories(session_id, category)
commits(session_id, repo, sha, subject)
decisions(id PK, session_id, decision, rationale)
followups(id PK, session_id, project, text, status [open|done|dropped],
          resolved_by_session, created_at, resolved_at)
```

- FTS5 indexes: one over sessions (title, body, outcome) and one over decisions (decision, rationale). Keep them in sync with triggers, external-content style, so Datasette detects them.
- Re-summarizing a session replaces its summary fields, projects, categories, commits and decisions. Its follow-ups that are still `open` are replaced. Follow-ups already resolved are kept.
- `ended_at` is the timestamp of the last entry.

### CLI (`history.py`)

- `sweep [--backfill] [--limit N]`
- `search <query> [--project P] [--category C] [--since D] [--until D] [--decisions] [--limit N]`: prints compact results, one line each: date, title, projects, session id. Default limit 5, to keep in-session token use low; full records come only from `show`.
- `show <session-id>`: the full record.
- `report --since D [--until D] [--project P]`: structured data (JSON or markdown) for the report skill to write from.
- `followups [--project P] [--all]` and `followups close <id> [--dropped]`

### Skills

- **`history-search`**, model-invocable. Triggers when the user asks to find or recall a past conversation or decision. It runs `search`, reads the top hits with `show`, and opens the raw transcript only when the summary isn't enough. It reports matches with dates and `claude --resume <id>`.
- **`history-report`**, user-invoked. Takes a date range and optional project. It runs `report` and writes a readable summary grouped by category and project, with commits and decisions. Output goes in chat, or to a file if asked.

### Backfill

`history.py sweep --backfill` runs in the foreground, prints progress and processes every eligible transcript. The user runs it once after install, via a note in the plugin README or a skill instruction.

## Left to the builder

- Exact prompt wording, within the rules above. Iterate on real transcripts.
- How skills locate `history.py` inside the installed plugin.
- Log rotation details, detaching mechanism, and timeouts.
- Exact rules for detecting a "substantive" user message.
- Test layout.
