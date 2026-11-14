---
name: focus-checkpoints
description: List, add or remove the checkpoints that focus uses to decide when to stop and ask the user (before) or flag work for review (after).
argument-hint: "[add before|after: <description> [--global] | remove <n> | (nothing to list)]"
disable-model-invocation: true
---

# Focus: manage checkpoints

Checkpoints tell `focus` when to involve the user:

- **Before:** stop and ask before doing this kind of change.
- **After:** make the change, keep working, and flag it for review in the final summary.

They live in two files:

```bash
ROOT=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
DIR="$HOME/.claude/focus"
mkdir -p "$DIR"
echo "GLOBAL=$DIR/global.md"
echo "PROJECT=$DIR/$(printf '%s' "$ROOT" | sed 's|[/.]|-|g').md"
echo "ROOT=$ROOT"
```

Each file has this format (create it on first add; leave a section empty rather than deleting it):

```markdown
# Focus checkpoints: <ROOT, or "global">

## Before

- <description>

## After

- <description>
```

## Commands

Parse the argument. Natural phrasing is fine ("add a before checkpoint for schema migrations").

- **No argument, or `list`:** show both files, numbered in one sequence: global Before, global After, project Before, project After. Mark each item with its scope and kind, e.g. `3. [project · before] public API signature changes`. If neither file exists, say there are no checkpoints and show an `add` example.
- **`add before: <description>`** or **`add after: <description>`:** append to the project file. With `--global`, append to the global file instead. If the kind is missing, ask whether it's before or after. Keep the description as the user wrote it, tidied into a short noun phrase if needed. If an equivalent checkpoint already exists, say so instead of adding a duplicate.
- **`remove <n>`:** use the numbering from `list`. Show the item and remove it. Removing by description also works if it matches exactly one item.

After any change, show the updated list.
