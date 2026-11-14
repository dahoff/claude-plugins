"""Jinja environment, filters and Markdown rendering."""

import html
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markdown_it import MarkdownIt
from markupsafe import Markup

from historylib import config

from . import queries, timefmt

HERE = Path(__file__).resolve().parent

_md = MarkdownIt("commonmark", {"html": False, "linkify": False, "breaks": False}).enable(
    ["table", "strikethrough"])


def _link_open(self, tokens, idx, options, env):
    href = tokens[idx].attrGet("href") or ""
    if re.match(r"https?://", href):
        tokens[idx].attrSet("target", "_blank")
        tokens[idx].attrSet("rel", "noopener noreferrer")
    return _md.renderer.renderToken(tokens, idx, options, env)


_md.add_render_rule("link_open", _link_open)


def markdown(text):
    return Markup(_md.render(text or ""))


def marked(text):
    """Escape a snippet and turn the FTS highlight markers into <mark>."""
    s = html.escape(text or "")
    return Markup(s.replace(queries.MARK_OPEN, "<mark>").replace(queries.MARK_CLOSE, "</mark>"))


_CODE_RE = re.compile(r"`([^`\n]+)`")


def inline(text):
    """Escape plain text but keep `code` spans, which summaries use a lot."""
    return Markup(_CODE_RE.sub(r"<code>\1</code>", html.escape(text or "")))


CATEGORY_SLOTS = {c: i + 1 for i, c in enumerate(config.CATEGORIES)}
CATEGORY_SHORT = {
    "feature development": "Feature",
    "bug fix / debugging": "Bug fix",
    "refactor": "Refactor",
    "design / technical discussion": "Design",
    "research / learning": "Research",
    "integration / setup / config": "Setup",
    "tooling / infrastructure": "Tooling",
    "docs": "Docs",
    "review": "Review",
    "other": "Other",
}


def category_slot(c):
    return CATEGORY_SLOTS.get(c, 10)


def category_label(c):
    return CATEGORY_SHORT.get(c, c.capitalize() if c else "")


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def delta(cur, prev):
    if prev is None:
        return None
    return cur - prev


def money(v):
    try:
        return f"${float(v):,.2f}"
    except (TypeError, ValueError):
        return ""


def compact(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 10_000:
        return f"{n / 1000:.0f}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def build_env():
    env = Environment(loader=FileSystemLoader(str(HERE / "templates")),
                      autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)
    env.filters.update({
        "markdown": markdown, "marked": marked, "inline": inline, "short_date": timefmt.short_date,
        "clock": timefmt.clock, "relative": timefmt.relative, "cat_slot": category_slot,
        "cat_label": category_label, "money": money, "compact": compact,
        "day_label": timefmt.day_label,
    })
    env.globals.update({"plural": plural, "delta": delta, "duration": timefmt.duration,
                        "categories": config.CATEGORIES, "range_labels": timefmt.RANGE_LABELS})
    return env
