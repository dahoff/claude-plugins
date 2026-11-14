"""Parse Claude Code JSONL transcripts and condense them for the summarizer."""

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import config

COMMIT_RE = re.compile(r"^\[(\S+) ([0-9a-f]{7,40})\] (.+)$", re.MULTILINE)
ONELINE_RE = re.compile(r"^([0-9a-f]{7,40}) (.+)$", re.MULTILINE)
# Absolute directory a commit command runs in: `cd /x && …` or `git -C /x …`.
CMD_DIR_RE = re.compile(r"(?:\bcd\s+|\bgit\s+-C\s+)[\"']?(/[^\s\"'&;|]+)")
NOISE_PREFIXES = ("<system-reminder>", "<local-command", "<command-", "Caveat:",
                  "[Request interrupted", "<bash-stdout>", "<bash-stderr>", "<bash-input>")
INJECTED_PREFIXES = ("<task-notification", "<agent-message")
LABELS = {"user": "USER", "assistant": "CLAUDE", "agent": "AGENT REPORT"}
WORKTREE_RE = re.compile(r"/(\.worktrees|\.claude/worktrees)/[^/]+/?$")


@dataclass
class Transcript:
    session_id: str
    path: str
    entrypoint: str = ""
    started_at: str = ""
    ended_at: str = ""
    cwds: list = field(default_factory=list)
    branch: str = ""
    ai_title: str = ""
    messages: list = field(default_factory=list)
    commits: list = field(default_factory=list)
    size: int = 0


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def parse(path, offset: int = 0, end: int = None) -> Transcript:
    """Parse bytes [offset, end) of a transcript (end defaults to the current size).

    Only complete lines count: `size` is the offset just past the last newline read, so a line
    still being written is read in full on the next pass.
    """
    path = Path(path)
    if end is None:
        end = path.stat().st_size
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read(max(end - offset, 0))
    last_nl = data.rfind(b"\n")
    data = data[:last_nl + 1]
    t = Transcript(session_id=path.stem, path=str(path), size=offset + last_nl + 1)
    commit_tools = {}
    seen_shas = set()
    for raw in data.splitlines():
        try:
            e = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(e, dict) or e.get("isSidechain"):
            continue
        kind = e.get("type")
        if kind == "ai-title":
            t.ai_title = e.get("aiTitle") or t.ai_title
            continue
        if kind not in ("user", "assistant"):
            continue
        t.entrypoint = t.entrypoint or e.get("entrypoint", "")
        ts = e.get("timestamp", "")
        if ts:
            t.started_at = t.started_at or ts
            t.ended_at = ts
        cwd = e.get("cwd")
        if cwd and cwd not in t.cwds:
            t.cwds.append(cwd)
        t.branch = t.branch or e.get("gitBranch", "")
        content = (e.get("message") or {}).get("content")
        if kind == "assistant":
            if isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use":
                        cmd = (b.get("input") or {}).get("command", "")
                        if isinstance(cmd, str) and "git" in cmd and "commit" in cmd:
                            m = CMD_DIR_RE.search(cmd)
                            commit_tools[b.get("id")] = m.group(1) if m else cwd
            text = _text_of(content).strip()
            if text:
                t.messages.append(("assistant", text))
            continue
        # user entry
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result" \
                        and b.get("tool_use_id") in commit_tools:
                    out = _text_of(b.get("content"))
                    found = [(sha, subj) for _br, sha, subj in COMMIT_RE.findall(out)]
                    if not found:
                        # `git commit -q … && git log --oneline -1`: accept a lone sha line.
                        lone = ONELINE_RE.findall(out)
                        found = lone if len(lone) == 1 else []
                    for sha, subject in found:
                        if sha not in seen_shas:
                            seen_shas.add(sha)
                            repo = project_name(commit_tools[b["tool_use_id"]] or cwd or "")
                            t.commits.append({"repo": repo, "sha": sha, "subject": subject.strip()})
        if e.get("isMeta"):
            continue
        text = _text_of(content).strip()
        if text and not text.startswith(NOISE_PREFIXES):
            t.messages.append(("agent" if _is_injected(e, text) else "user", text))
    return t


def _is_injected(entry: dict, text: str) -> bool:
    """A 'user' entry the harness injected (subagent report, task notification), not typed."""
    kind = (entry.get("origin") or {}).get("kind")
    return (entry.get("promptSource") == "system"
            or (kind is not None and kind != "human")
            or text.startswith(INJECTED_PREFIXES))


def substantive_user_count(t: Transcript) -> int:
    return sum(1 for r, m in t.messages if r == "user" and len("".join(m.split())) >= 15)


def is_trivial(t: Transcript) -> bool:
    return substantive_user_count(t) < 2 and not t.commits


def condense(t: Transcript, cap: int = config.INPUT_CAP) -> str:
    text = "\n".join(f"{LABELS.get(r, 'CLAUDE')}: {m}" for r, m in t.messages)
    if len(text) <= cap:
        return text
    head = int(cap * 0.4)
    tail = cap - head
    omitted = len(text) - head - tail
    return f"{text[:head]}\n[… {omitted} characters omitted …]\n{text[-tail:]}"


@lru_cache(maxsize=None)
def project_name(path: str):
    if not path:
        return None
    p = os.path.normpath(path)
    home = os.path.normpath(str(Path.home()))
    if p in ("/", home) or p == "/tmp" or p.startswith(("/tmp/", "/var/tmp/")):
        return None
    if os.path.isdir(p):
        try:
            out = subprocess.run(
                ["git", "-C", p, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                capture_output=True, text=True, timeout=5)
            if out.returncode == 0:
                common = out.stdout.strip()
                if os.path.basename(common) == ".git":
                    return os.path.basename(os.path.dirname(common))
                top = subprocess.run(["git", "-C", p, "rev-parse", "--show-toplevel"],
                                     capture_output=True, text=True, timeout=5)
                if top.returncode == 0 and top.stdout.strip():
                    return os.path.basename(top.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    stripped = WORKTREE_RE.sub("", p)
    name = os.path.basename(stripped)
    if not name or os.path.normpath(stripped) == home:
        return None
    return name


def project_candidates(t: Transcript) -> list:
    out = []
    for name in [project_name(c) for c in t.cwds] + [c["repo"] for c in t.commits]:
        if name and name not in out:
            out.append(name)
    return out
