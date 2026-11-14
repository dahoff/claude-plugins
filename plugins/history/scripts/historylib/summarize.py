"""Build the summarizer prompt, call a stripped-down `claude -p`, validate the result."""

import json
import os
import re
import subprocess
import time

from . import config
from .transcript import Transcript, condense, project_candidates

MODEL = "haiku"
# Pause before the single retry of a failed call (transient API errors, schema-check flakes).
RETRY_DELAY = float(os.environ.get("CLAUDE_HISTORY_RETRY_DELAY", "10"))


class SummarizeError(Exception):
    pass


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    # Only the core fields are required; normalize() defaults the lists. Fewer required
    # fields means fewer structured-output validation failures on Haiku's side.
    "required": ["title", "body", "outcome", "categories"],
    "properties": {
        "title": {"type": "string", "description": "Terse one-line title, at most 80 characters"},
        "body": {"type": "string", "description": "2-5 sentences: what was discussed or done"},
        "outcome": {"type": "string", "description": "What came out of it"},
        "projects": {"type": "array", "items": {"type": "string"}},
        "categories": {"type": "array", "items": {"type": "string", "enum": config.CATEGORIES},
                       "minItems": 1, "maxItems": 3},
        "decisions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["decision", "rationale"],
            "properties": {"decision": {"type": "string"}, "rationale": {"type": "string"}}}},
        "followups": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["text", "project"],
            "properties": {"text": {"type": "string"},
                           "project": {"type": ["string", "null"]}}}},
        "resolved_followups": {"type": "array", "items": {"type": "integer"}},
    },
}

SYSTEM_PROMPT = """You write terse records of Claude Code sessions (a user working with an AI coding \
assistant) so the user can find them later by keyword search and build reports of their work.

The conversation has three kinds of lines: USER (the user's own words), CLAUDE (the assistant's \
replies) and AGENT REPORT (reports from helper agents, such as implementers and reviewers, that the \
assistant ran). Agent reports tell you what work got done, but they are not the user speaking: \
take decisions and follow-ups only from USER and CLAUDE lines, and never turn an agent's minor \
notes or nits into follow-ups.

Rules:
- title: at most 80 characters. Name the concrete subject(s), e.g. "Add SQLite FTS search to history \
plugin; fix hook timeout". No filler words like "Session about" or "Discussion of".
- body: 2-5 plain sentences on what was discussed or done. Use specific nouns: names of features, \
tools, files, commands, errors, libraries. Never write generic phrases like "various improvements".
- outcome: what came out of it: commits (with short sha), an agreement, something learned, or \
"nothing concluded".
- projects: the repositories or products actually worked on, never subdirectories or components \
of one. Use names from the candidate list; add another only if a different repository or product \
was clearly worked on. May be empty.
- categories: 1-3 from the allowed list.
- decisions: only real choices that were made, each with its reason. Empty if none.
- followups: at most 3, only significant work explicitly left open that the user would want to \
pick up later (not review nits, optional polish or reminders already covered by a plan). Write \
each as one short, plain sentence the user would understand weeks later at a glance: say what is \
left to do and why it matters, without file paths, line numbers, test names or code identifiers. \
Each gets one project from your projects list, or null. Empty if none.
- resolved_followups: ids of the provided open follow-ups that this session finished, or made \
obsolete, for example by doing part of the work and leaving a narrower follow-up for the rest. When \
continuing a multi-step plan, the earlier "continue the plan" follow-ups are obsolete.
- If a previous record is given, the conversation shown is only what was added since; return the \
updated record for the whole session, keeping what still holds.
- Leave a field empty rather than pad it. Do not invent details."""


def build_prompt(t: Transcript, candidates, open_followups, previous=None) -> str:
    parts = [
        f"Session: {t.session_id}",
        f"Time: {t.started_at} to {t.ended_at}",
        f"Directories: {', '.join(t.cwds) or 'unknown'}",
        f"Branch: {t.branch or 'unknown'}",
    ]
    if t.ai_title:
        parts.append(f"Auto title: {t.ai_title}")
    parts.append(f"Candidate projects: {', '.join(candidates) or 'none'}")
    if t.commits:
        parts.append("Commits:\n" + "\n".join(
            f"- {c['repo']} {c['sha']} {c['subject']}" for c in t.commits))
    if open_followups:
        parts.append("Open follow-ups from earlier sessions:\n" + "\n".join(
            f"[{f['id']}] {f['project']}: {f['text']}" for f in open_followups))
    if previous:
        parts.append("Previous record for this session:\n" + json.dumps(previous, indent=1))
        parts.append("New conversation since the previous record:")
    else:
        parts.append("Conversation:")
    parts.append(condense(t))
    return "\n\n".join(parts)


def _call_once(prompt: str, timeout: int) -> dict:
    cmd = config.claude_cmd() + [
        "-p", "--model", MODEL, "--no-session-persistence",
        "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
        "--system-prompt", SYSTEM_PROMPT,
        "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
    ]
    env = dict(os.environ, **{config.SUMMARIZER_ENV: "1"})
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                              timeout=timeout, cwd=config.data_dir(), env=env)
    except (OSError, subprocess.SubprocessError) as e:
        raise SummarizeError(f"claude call failed: {e}") from e
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = None
    if proc.returncode != 0:
        if proc.stderr.strip():
            detail = proc.stderr.strip()
        elif isinstance(data, dict):
            detail = str(data.get("result"))
        else:
            detail = proc.stdout.strip()[-300:]
        raise SummarizeError(f"claude exited {proc.returncode}: {detail[:300]}")
    if not isinstance(data, dict):
        raise SummarizeError(f"unparseable claude output: {proc.stdout[:300]}")
    out = data.get("structured_output")
    if data.get("is_error") or not isinstance(out, dict):
        raise SummarizeError(f"claude returned no structured output: {str(data.get('result'))[:300]}")
    return out


def run_claude(prompt: str, timeout: int = 300) -> dict:
    """Call the summarizer, retrying once after RETRY_DELAY seconds on failure."""
    try:
        return _call_once(prompt, timeout)
    except SummarizeError:
        time.sleep(RETRY_DELAY)
        return _call_once(prompt, timeout)


LEAK_RE = re.compile(r'<parameter name="(\w+)">(.*?)(?=</parameter>|<parameter name=|$)', re.S)


def _unleak(summary: dict) -> dict:
    """Haiku sometimes writes the remaining tool parameters into a string field, e.g.
    outcome = 'Did X.</outcome>\\n<parameter name="projects">["app"]'. Cut the field at the
    leak and recover the leaked parameters that are otherwise missing."""
    summary = dict(summary)
    for key in ("title", "body", "outcome"):
        text = summary.get(key)
        if not isinstance(text, str) or "<parameter name=" not in text:
            continue
        cut = min(i for i in (text.find(f"</{key}>"), text.find("<parameter name=")) if i >= 0)
        summary[key] = text[:cut]
        for name, raw in LEAK_RE.findall(text[cut:]):
            if summary.get(name):
                continue
            raw = re.sub(r"</\w+>\s*$", "", raw.strip())
            try:
                summary[name] = json.loads(raw)
            except ValueError:
                summary[name] = raw
    return summary


def normalize(summary: dict, candidates, open_ids) -> dict:
    summary = _unleak(summary)
    cats = []
    for c in summary.get("categories") or []:
        c = c if c in config.CATEGORIES else "other"
        if c not in cats:
            cats.append(c)
    projects = []
    for p in summary.get("projects") or []:
        if isinstance(p, str) and p.strip() and p.strip() not in projects:
            projects.append(p.strip())
    followups = []
    for f in summary.get("followups") or []:
        if isinstance(f, dict) and f.get("text"):
            proj = f.get("project")
            followups.append({"text": f["text"], "project": proj if proj in projects else None})
    title = (summary.get("title") or "").strip()
    if len(title) > 80:
        title = title[:79].rstrip() + "…"
    return {
        "title": title,
        "body": (summary.get("body") or "").strip(),
        "outcome": (summary.get("outcome") or "").strip(),
        "projects": projects,
        "categories": cats[:3] or ["other"],
        "decisions": [{"decision": d["decision"], "rationale": d.get("rationale", "")}
                      for d in summary.get("decisions") or []
                      if isinstance(d, dict) and d.get("decision")],
        "followups": followups,
        "resolved_followups": [i for i in summary.get("resolved_followups") or [] if i in open_ids],
    }


def summarize(t: Transcript, open_followups, previous=None) -> dict:
    candidates = project_candidates(t)
    prompt = build_prompt(t, candidates, open_followups, previous)
    raw = run_claude(prompt)
    return normalize(raw, candidates, {f["id"] for f in open_followups})
