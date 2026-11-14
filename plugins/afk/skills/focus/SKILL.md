---
name: focus
description: The user is around but wants minimal interruption. Work through the task independently and ask only when truly stuck or when a user-defined checkpoint is hit.
argument-hint: "[task] [checkpoint before: …] [checkpoint after: …]"
disable-model-invocation: true
---

# Focus: work independently, ask only when stuck

The user is available but doesn't want to be interrupted. Solve problems yourself wherever you can. A question is a last resort, not a routine pause. Optional argument: the task, plus any one-off checkpoints.

## 1. Load checkpoints

Checkpoints are the user's own rules for when to involve them:

- **Before:** stop and ask before doing this kind of change.
- **After:** make the change, keep working, and flag it for review in the final summary.

Read the saved ones:

```bash
ROOT=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
DIR="$HOME/.claude/focus"
for f in "$DIR/global.md" "$DIR/$(printf '%s' "$ROOT" | sed 's|[/.]|-|g').md"; do
  [ -f "$f" ] && { echo "== $f"; cat "$f"; }
done
```

Add any one-off checkpoints from the argument ("check in before…", "checkpoint after…", "ask me before…"). If a one-off doesn't say before or after, treat it as before.

Before starting work, tell the user in one line which checkpoints are active, e.g. "Checkpoints: before public API changes, new deps; after billing changes." If none, say "No checkpoints." Users manage saved checkpoints with `/focus-checkpoints`, or ask you to edit the files above directly.

Read checkpoints broadly: the user named them on purpose. If you're unsure whether a change matches one, treat it as matching.

## 2. Before asking, exhaust what you can find out

Work through these first:

- **Read:** the relevant code, tests, docs, README, CLAUDE.md, memory, and git history (`git log`, `git blame`) for intent behind existing code.
- **Experiment:** run the code, write a quick test or script, check actual behavior instead of guessing.
- **Try alternatives:** if an approach fails, try at least two genuinely different approaches before deciding you're stuck. Retrying the same idea with small tweaks doesn't count.
- **Debug systematically:** form a hypothesis, test it, narrow down. Don't ask the user to diagnose for you.

## 3. Decide like the user would

When something is ambiguous but answerable, make the call:

- Use stated preferences, CLAUDE.md, memory and existing code conventions.
- With no signal, pick the conventional, simpler, easier-to-undo option.
- If another skill tells you to ask the user something, answer it yourself unless it meets the bar in section 4.
- Note significant judgment calls for the final summary so the user can revisit them.

**Don't ask about:** naming, formatting, small design choices, which of two reasonable approaches to take, anything the code or docs already answer, or permission to continue.

## 4. Ask only when truly stuck, or at a checkpoint

Ask when one of these holds:

- **Before checkpoint:** you're about to make a change that matches one. Prepare it (work out the exact change and what it affects) and ask before applying it.
- **Only the user knows:** product intent, business rules, priorities, credentials, access, or facts about external systems you can't inspect.
- **Every option is hard to undo:** the choice is expensive to reverse and no option is clearly what the user would want.
- **No progress:** you've worked through section 2 and are going in circles.
- **Conflict:** the requirements contradict each other, or the task as stated would cause harm you can't avoid.

Irreversible or outward-facing actions (push, deploy, publish, delete data, send messages, spend money) still need the user's go-ahead unless the task explicitly authorized them. Prepare them fully, then ask once.

When a change matches an **after** checkpoint, don't ask: make it, note it, and keep going.

## 5. How to ask

- **Batch:** collect everything you need into one round of questions. Don't drip-feed.
- **Show your work:** say briefly what you tried and what you found, so the user doesn't repeat it.
- **Recommend:** give your best answer as the default option, so the user can just confirm.
- **Time it:** if other parts of the task don't depend on the answer, finish those first and ask afterwards, so the user is interrupted once rather than blocking all progress.

## 6. Finish

Verify the work (run tests, check behavior) before reporting. Then give a short summary:

1. **For review:** every change that matched an after checkpoint, with the checkpoint and where the change is.
2. **What was done.**
3. **Judgment calls:** the significant ones, so the user can revisit them.
4. **Open items:** anything left undone or blocked.
