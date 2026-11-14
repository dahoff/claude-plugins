---
name: history-search
description: Search the user's history of past Claude Code sessions. Use when the user asks to find, recall or look up an earlier conversation, a past decision and its reasoning, or open follow-ups ("the chat where we…", "what did we decide about…", "when did I fix…").
argument-hint: "<what to look for>"
---

# History: Search

Find past sessions in the history database and answer from them. Records are short summaries; the full transcript is the source of truth.

The CLI is `~/.claude/history/bin/cc-history`. If it doesn't exist, the plugin's SessionStart hook hasn't run yet: tell the user to start a new session, then stop.

## 1. Search

Turn the request into a few keywords (specific nouns work best: tool, feature, file or error names). Add filters when the user names them:

```bash
~/.claude/history/bin/cc-history search <keywords> [--project NAME] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--category CAT] [--limit N]
```

- For "what did we decide / why", search decisions: add `--decisions`.
- For open follow-ups: `~/.claude/history/bin/cc-history followups [--project NAME]`.
- No hits: try once or twice with fewer or different keywords, or only filters (an empty query lists newest first). Then say nothing matched.

Each hit is one line: date, title, projects, session id.

## 2. Read the best matches

Run `~/.claude/history/bin/cc-history show <session-id>` for the top 1-3 hits. Open the raw transcript (path printed by `show`) only when the record doesn't answer the question, and then search it with grep for the relevant part rather than reading it whole.

## 3. Answer

Answer the question directly. Cite each session you used with its date, title and `claude --resume <session-id>`. If the records disagree or look stale, say so.
