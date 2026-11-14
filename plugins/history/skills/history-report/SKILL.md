---
name: history-report
description: Write a report of what the user worked on in Claude Code over a period, grouped by category and project, from the session history database.
argument-hint: "[period, e.g. 'last week', 'october'] [project]"
disable-model-invocation: true
---

# History: Report

Write a readable report of the user's Claude Code sessions for a period. Optional argument: a period (default: the last 7 days) and a project.

The CLI is `~/.claude/history/bin/cc-history`. If it doesn't exist, tell the user to start a new session so the plugin's hook installs it, then stop.

## 1. Get the data

Turn the period into local dates (`date +%F` for today). Then:

```bash
~/.claude/history/bin/cc-history report --since YYYY-MM-DD [--until YYYY-MM-DD] [--project NAME] --format json
```

If nothing comes back, run `~/.claude/history/bin/cc-history stats`. Pending sessions mean summaries haven't caught up: suggest `~/.claude/history/bin/cc-history sweep --backfill`.

## 2. Write the report

- Title with the period (and project, if given), then a 2-3 sentence overview of the main themes.
- Group by category, then by project. One bullet per session: date and a short description from its title and outcome. Mention commits by short sha.
- A short "Key decisions" section with the decisions that matter beyond a single session.
- An "Open follow-ups" section with follow-ups still open.
- Be concise: merge sessions on the same topic and drop trivia.

Output the report in chat, or write it to a file if the user asked for one.
