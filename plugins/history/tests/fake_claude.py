"""Stand-in for `claude -p` in tests. Behaviour is chosen by env FAKE_CLAUDE_MODE."""

import json
import os
import sys

stdin = sys.stdin.read()
if os.environ.get("FAKE_CLAUDE_ARGV"):
    with open(os.environ["FAKE_CLAUDE_ARGV"], "w") as f:
        json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(),
                   "summarizer": os.environ.get("CLAUDE_HISTORY_SUMMARIZER")}, f)
if os.environ.get("FAKE_CLAUDE_STDIN"):
    with open(os.environ["FAKE_CLAUDE_STDIN"], "w") as f:
        f.write(stdin)

mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if os.environ.get("FAKE_CLAUDE_APPEND"):
    # Simulate the transcript growing while the summarizer runs.
    with open(os.environ["FAKE_CLAUDE_APPEND"], "a") as f:
        f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "late line"}}) + "\n")
if mode == "error":
    print("boom", file=sys.stderr)
    sys.exit(1)
if mode == "is_error":
    print(json.dumps({"is_error": True, "result": "rate limited"}))
    sys.exit(0)

out = {
    "title": "Fix login redirect loop",
    "body": "Traced a redirect loop in auth.py to a stale session cookie and patched it.",
    "outcome": "Committed abc1234",
    "projects": ["app"],
    "categories": ["bug fix / debugging"],
    "decisions": [{"decision": "Clear cookie on logout", "rationale": "stale cookie caused loop"}],
    "followups": [{"text": "Add regression test", "project": "app"}],
    "resolved_followups": [],
}
if mode == "bad_category":
    out["categories"] = ["bugfixing", "refactor", "refactor"]
    out["followups"] = [{"text": "Update docs", "project": "elsewhere"}]
    out["resolved_followups"] = [1, 999]
    out["title"] = "x" * 200
print(json.dumps({"is_error": False, "structured_output": out,
                  "usage": {"input_tokens": 10, "cache_creation_input_tokens": 100}}))
