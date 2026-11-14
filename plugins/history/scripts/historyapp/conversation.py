"""Turn a Claude Code JSONL transcript into a list of display items.

Item kinds:
  user       a message the person typed (text, ts, queued)
  command    a slash command (name, args, output)
  shell      a `!` shell command (command, output)
  assistant  Claude's reply text (text, ts)
  tools      consecutive tool calls (calls: [{name, summary, input, output, is_error, diff}])
  agent      a subagent report or background-task notification (label, text)
  context    text the harness injected, shown collapsed (label, text)
  event      a marker in the timeline: compaction, interruption, scheduled run (label)
  recap      Claude Code's own "while you were away" recap (text)
"""

import difflib
import json
import os
import re
from collections import OrderedDict
from pathlib import Path

from historylib import config
from historylib.transcript import _is_injected

MAX_OUTPUT = 12_000
MAX_INPUT = 12_000
SKIP_PREFIXES = ("<system-reminder>", "<local-command-caveat>", "Caveat:")
COMMAND_RE = re.compile(r"<command-name>/?(.*?)</command-name>", re.S)
ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)
STDOUT_RE = re.compile(r"<local-command-stdout>(.*?)</local-command-stdout>", re.S)
BASH_IN_RE = re.compile(r"<bash-input>(.*?)</bash-input>", re.S)
BASH_OUT_RE = re.compile(r"<bash-(stdout|stderr)>(.*?)</bash-\1>", re.S)
TASK_SUMMARY_RE = re.compile(r"<summary>(.*?)</summary>", re.S)
SKILL_RE = re.compile(r"^Base directory for this skill: (\S+)")
COMPACT_PREFIX = "This session is being continued from a previous conversation"


def find_transcript(sid, recorded_path=None):
    """The transcript file for a session, or None if it is gone. Only files under the
    Claude Code projects directory are returned."""
    root = config.projects_root().resolve()
    candidates = []
    if recorded_path:
        candidates.append(Path(recorded_path))
    if re.fullmatch(r"[0-9a-fA-F-]{8,64}", sid or ""):
        candidates += list(root.glob(f"*/{sid}.jsonl"))
    for p in candidates:
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp.is_file() and rp.is_relative_to(root) and rp.suffix == ".jsonl":
            return rp
    return None


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                parts.append(b.get("text", ""))
            elif b.get("type") == "image":
                parts.append("[image]")
        return "\n".join(parts)
    return ""


def _clip(s, limit):
    if s is None:
        return "", False
    if len(s) <= limit:
        return s, False
    return s[:limit], True


def _short_path(p, cwd):
    if not isinstance(p, str):
        return ""
    if cwd and p.startswith(cwd.rstrip("/") + "/"):
        return p[len(cwd.rstrip("/")) + 1:]
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home + "/") else p


def tool_summary(name, inp, cwd=""):
    inp = inp if isinstance(inp, dict) else {}
    pick = lambda *keys: next((inp[k] for k in keys if isinstance(inp.get(k), str) and inp[k]), "")
    if name == "Bash":
        cmd = pick("command").strip()
        return pick("description") or (cmd.splitlines()[0] if cmd else ""), cmd
    if name in ("Read", "Write", "Edit", "NotebookEdit", "MultiEdit"):
        return _short_path(pick("file_path", "notebook_path"), cwd), ""
    if name in ("Grep", "Glob"):
        where = _short_path(pick("path"), cwd)
        return pick("pattern") + (f"  in {where}" if where else ""), ""
    if name in ("Agent", "Task"):
        return pick("description") or pick("prompt")[:120], ""
    if name == "Skill":
        return pick("skill"), ""
    if name == "WebFetch":
        return pick("url"), ""
    if name == "WebSearch":
        return pick("query"), ""
    if name == "ToolSearch":
        return pick("query"), ""
    first = pick(*inp.keys()) if inp else ""
    return first.splitlines()[0][:160] if first else "", ""


def _edit_diff(name, inp, cwd):
    if not isinstance(inp, dict):
        return None
    if name == "Edit" and isinstance(inp.get("old_string"), str):
        a = inp.get("old_string", "").splitlines()
        b = (inp.get("new_string") or "").splitlines()
        lines = list(difflib.unified_diff(a, b, lineterm="", n=2))[2:]
        return lines[:400] or None
    if name == "Write" and isinstance(inp.get("content"), str):
        return ["+" + line for line in inp["content"].splitlines()[:400]]
    return None


def _pretty_input(name, inp):
    if name == "Bash" and isinstance(inp, dict):
        return inp.get("command", "")
    if name in ("Edit", "Write") and isinstance(inp, dict):
        return ""  # shown as a diff
    try:
        return json.dumps(inp, indent=2, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(inp)


class _Builder:
    def __init__(self):
        self.items = []
        self.calls = {}
        self.tools = None

    def add(self, item):
        if item["kind"] != "tools":
            self.tools = None
        self.items.append(item)
        return item

    def tool_call(self, block, cwd, ts):
        if self.tools is None:
            self.tools = self.add({"kind": "tools", "calls": [], "ts": ts})
        name = block.get("name") or "tool"
        inp = block.get("input")
        summary, _ = tool_summary(name, inp, cwd)
        text, clipped = _clip(_pretty_input(name, inp), MAX_INPUT)
        call = {"name": name, "summary": summary, "input": text, "input_clipped": clipped,
                "diff": _edit_diff(name, inp, cwd), "output": None, "output_clipped": False,
                "is_error": False}
        self.tools["calls"].append(call)
        if block.get("id"):
            self.calls[block["id"]] = call

    def tool_result(self, block):
        call = self.calls.get(block.get("tool_use_id"))
        if call is None:
            return
        out, clipped = _clip(_text(block.get("content")), MAX_OUTPUT)
        call["output"], call["output_clipped"] = out, clipped
        call["is_error"] = bool(block.get("is_error"))


def _user_text(b, e, text, ts):
    """Classify one non-meta user text entry."""
    if text.startswith(SKIP_PREFIXES):
        return
    if "<command-name>" in text:
        m = COMMAND_RE.search(text)
        args = ARGS_RE.search(text)
        b.add({"kind": "command", "name": m.group(1).strip() if m else "?",
               "args": (args.group(1).strip() if args else ""), "output": "", "ts": ts})
        return
    if text.startswith("<local-command-stdout>"):
        m = STDOUT_RE.search(text)
        out = (m.group(1).strip() if m else "")
        if out and b.items and b.items[-1]["kind"] == "command":
            b.items[-1]["output"] = _clip(out, MAX_OUTPUT)[0]
        return
    if text.startswith("<bash-input>"):
        m = BASH_IN_RE.search(text)
        b.add({"kind": "shell", "command": m.group(1) if m else text, "output": "", "ts": ts})
        return
    if text.startswith(("<bash-stdout>", "<bash-stderr>")):
        out = "\n".join(t.strip() for _, t in BASH_OUT_RE.findall(text) if t.strip())
        if b.items and b.items[-1]["kind"] == "shell":
            b.items[-1]["output"] = _clip(out, MAX_OUTPUT)[0]
        return
    if text.startswith("[Request interrupted"):
        b.add({"kind": "event", "label": "Interrupted by you", "ts": ts})
        return
    m = SKILL_RE.match(text)
    if m:
        b.add({"kind": "context", "label": f"Skill instructions loaded: {os.path.basename(m.group(1))}",
               "text": text, "ts": ts})
        return
    if e.get("isCompactSummary") or text.startswith(COMPACT_PREFIX):
        b.add({"kind": "context", "label": "Summary of the earlier conversation", "text": text,
               "ts": ts})
        return
    if _is_injected(e, text):
        kind = (e.get("origin") or {}).get("kind") or ""
        if text.startswith("<task-notification") or kind == "task-notification":
            s = TASK_SUMMARY_RE.search(text)
            label = "Background task: " + (s.group(1).strip() if s else "notification")
            b.add({"kind": "event", "label": label[:200], "ts": ts, "detail": text})
        else:
            b.add({"kind": "agent", "label": "Subagent report", "text": text, "ts": ts})
        return
    b.add({"kind": "user", "text": text, "ts": ts, "queued": False})


def parse(path):
    b = _Builder()
    meta = {"custom_title": "", "ai_title": "", "cost": None, "models": [], "version": "",
            "cwd": "", "entrypoint": "", "first_ts": "", "last_ts": "", "turns": 0, "tool_calls": 0,
            "compactions": 0}
    with open(path, "rb") as f:
        for raw in f:
            if b'"type":"api-request' in raw[:60] or b'"type":"file-history' in raw[:60]:
                continue
            try:
                e = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(e, dict) or e.get("isSidechain"):
                continue
            kind = e.get("type")
            ts = e.get("timestamp", "")
            if kind == "custom-title":
                meta["custom_title"] = e.get("customTitle") or meta["custom_title"]
                continue
            if kind == "ai-title":
                meta["ai_title"] = e.get("aiTitle") or meta["ai_title"]
                continue
            if kind == "cost-state":
                meta["cost"] = e
                continue
            if kind == "system":
                sub = e.get("subtype")
                if sub == "compact_boundary":
                    meta["compactions"] += 1
                    b.add({"kind": "event", "label": "Conversation compacted", "ts": ts})
                elif sub == "away_summary" and e.get("content"):
                    b.add({"kind": "recap", "text": e["content"].replace(
                        "(disable recaps in /config)", "").strip(), "ts": ts})
                elif sub == "scheduled_task_fire":
                    b.add({"kind": "event", "label": e.get("content") or "Scheduled task ran",
                           "ts": ts, "detail": e.get("prompt", "")})
                elif sub == "local_command" and "<command-name>" in (e.get("content") or ""):
                    _user_text(b, e, e["content"], ts)
                continue
            if kind == "attachment":
                a = e.get("attachment") or {}
                if a.get("type") == "queued_command" and a.get("humanTurn") and a.get("prompt"):
                    prompt = a["prompt"] if isinstance(a["prompt"], str) else _text(a["prompt"])
                    b.add({"kind": "user", "text": prompt, "ts": a.get("timestamp") or ts,
                           "queued": True})
                    meta["turns"] += 1
                continue
            if kind not in ("user", "assistant"):
                continue
            if ts:
                meta["first_ts"] = meta["first_ts"] or ts
                meta["last_ts"] = ts
            meta["cwd"] = meta["cwd"] or e.get("cwd", "")
            meta["version"] = e.get("version") or meta["version"]
            meta["entrypoint"] = meta["entrypoint"] or e.get("entrypoint", "")
            msg = e.get("message") or {}
            content = msg.get("content")
            cwd = e.get("cwd", "")
            if kind == "assistant":
                model = msg.get("model")
                if model and model not in meta["models"] and not model.startswith("<"):
                    meta["models"].append(model)
                blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
                for blk in blocks:
                    if not isinstance(blk, dict):
                        continue
                    if blk.get("type") == "text" and (blk.get("text") or "").strip():
                        text = blk["text"].strip()
                        if text == "No response requested.":
                            continue
                        b.add({"kind": "assistant", "text": text, "ts": ts})
                    elif blk.get("type") == "tool_use":
                        meta["tool_calls"] += 1
                        b.tool_call(blk, cwd, ts)
                continue
            # user entry
            if isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict) and blk.get("type") == "tool_result":
                        b.tool_result(blk)
            text = _text(content).strip() if not (
                isinstance(content, list) and all(
                    isinstance(x, dict) and x.get("type") == "tool_result" for x in content)) else ""
            if not text:
                continue
            if e.get("isMeta"):
                if SKILL_RE.match(text):
                    _user_text(b, e, text, ts)
                continue
            before = len(b.items)
            _user_text(b, e, text, ts)
            if len(b.items) > before and b.items[-1]["kind"] == "user":
                meta["turns"] += 1
    items = b.items
    for i, it in enumerate(items):
        it["n"] = i
    return {"items": items, "meta": meta}


_cache = OrderedDict()


def load(path, max_entries=6):
    """parse() with a small cache keyed on path, size and mtime."""
    st = os.stat(path)
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    result = parse(path)
    _cache[key] = result
    while len(_cache) > max_entries:
        _cache.popitem(last=False)
    return result


# ---------------------------------------------------------------- unindexed sessions

_light_cache = {}


def light_info(path):
    """Cheap facts about a transcript the database doesn't have yet: title-ish text, cwd,
    first and last timestamps, entrypoint. Cached by size and mtime."""
    st = os.stat(path)
    key = (str(path), st.st_size, st.st_mtime_ns)
    hit = _light_cache.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    info = {"first_prompt": "", "title": "", "cwd": "", "first_ts": "", "last_ts": "",
            "entrypoint": "", "turns": 0}
    with open(path, "rb") as f:
        for raw in f:
            head = raw[:80]
            if b'"type":"api-request' in head or b'"type":"file-history' in head \
                    or b'"type":"attachment' in head:
                continue
            try:
                e = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(e, dict) or e.get("isSidechain"):
                continue
            t = e.get("type")
            if t == "custom-title" and e.get("customTitle"):
                info["title"] = e["customTitle"]
            elif t == "ai-title" and e.get("aiTitle") and not info["title"]:
                info["title"] = e["aiTitle"]
            elif t in ("user", "assistant"):
                ts = e.get("timestamp", "")
                if ts:
                    info["first_ts"] = info["first_ts"] or ts
                    info["last_ts"] = ts
                info["cwd"] = info["cwd"] or e.get("cwd", "")
                info["entrypoint"] = info["entrypoint"] or e.get("entrypoint", "")
                if t == "user" and not e.get("isMeta"):
                    text = _text((e.get("message") or {}).get("content")).strip()
                    if text and not text.startswith(("<", "Caveat:", "[Request")) \
                            and not _is_injected(e, text) and not text.startswith(COMPACT_PREFIX):
                        info["turns"] += 1
                        if not info["first_prompt"]:
                            info["first_prompt"] = " ".join(text.split())[:200]
    _light_cache[str(path)] = (key, info)
    return info
