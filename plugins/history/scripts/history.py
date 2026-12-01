#!/usr/bin/env python3
"""cc-history: summarize Claude Code sessions into a searchable SQLite database."""

import argparse
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from historylib import config, db, sweep  # noqa: E402


def cmd_hook(args):
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    try:
        message = sweep.hook(args.event, payload)
    except Exception:
        message = None
    if message:
        # JSON systemMessage is shown to the user; plain stdout would go to Claude instead.
        print(json.dumps({"systemMessage": message}))
    return 0


def cmd_sweep(args):
    if config.is_summarizer():
        return 0
    if args.limit is not None:
        limit = args.limit
    elif args.backfill or not db.backfill_complete(db.connect()):
        limit = None  # first run (or explicit backfill): index everything that's due
    else:
        limit = config.SWEEP_LIMIT
    interactive = not args.background
    n = sweep.sweep(limit=limit, backfill=args.backfill, verbose=interactive, wait=interactive)
    if interactive:
        print(f"processed {n} transcript(s)")
    return 0


def local_date(iso):
    if not iso:
        return "????-??-??"
    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return d.astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return iso[:10]


def cmd_search(args):
    conn = db.connect()
    rows = db.search(conn, " ".join(args.query), project=args.project, category=args.category,
                     since=args.since, until=args.until, decisions=args.decisions, limit=args.limit)
    for r in rows:
        if args.decisions:
            print(f"{local_date(r['started_at'])}  {r['decision']} — {r['rationale']}  {r['id']}")
        else:
            print(f"{local_date(r['started_at'])}  {r['title']}  [{r['projects'] or ''}]  {r['id']}")
    if not rows:
        print("no matches", file=sys.stderr)
    return 0


def render_md(s, heading="#"):
    lines = [f"{heading} {s['title'] or '(untitled)'}", ""]
    lines.append(f"- Date: {local_date(s['started_at'])} to {local_date(s['ended_at'])}")
    lines.append(f"- Projects: {', '.join(s['projects']) or '-'}")
    lines.append(f"- Categories: {', '.join(s['categories']) or '-'}")
    lines.append("")
    if s["body"]:
        lines += [s["body"], ""]
    if s["outcome"]:
        lines += [f"Outcome: {s['outcome']}", ""]
    if s["commits"]:
        lines += ["Commits:"] + [f"- {c['repo']} {c['sha']} {c['subject']}" for c in s["commits"]] + [""]
    if s["decisions"]:
        lines += ["Decisions:"] + [f"- {d['decision']} — {d['rationale']}" for d in s["decisions"]] + [""]
    if s["followups"]:
        lines += ["Follow-ups:"] + [f"- [{f['id']}] {f['status']} {f['project'] or '-'}: {f['text']}"
                                    for f in s["followups"]] + [""]
    return "\n".join(lines)


def cmd_show(args):
    s = db.show(db.connect(), args.session_id)
    if s is None:
        print(f"no session {args.session_id}", file=sys.stderr)
        return 1
    print(render_md(s))
    print(f"Resume: claude --resume {s['id']}")
    print(f"Transcript: {s['transcript_path']}")
    return 0


def cmd_report(args):
    sessions = db.report(db.connect(), since=args.since, until=args.until, project=args.project)
    if args.format == "json":
        keep = ("id", "started_at", "ended_at", "title", "body", "outcome", "projects", "categories",
                "commits", "decisions", "followups")
        print(json.dumps([{k: s[k] for k in keep} for s in sessions], indent=1))
        return 0
    period = f"{args.since or 'start'} to {args.until or 'today'}"
    print(f"# Work report: {period}" + (f" ({args.project})" if args.project else ""))
    print(f"\n{len(sessions)} session(s).\n")
    groups = {}
    for s in sessions:  # group by primary category so each session appears once
        groups.setdefault((s["categories"] or ["other"])[0], []).append(s)
    for cat in [c for c in config.CATEGORIES if c in groups]:
        print(f"## {cat}\n")
        for s in groups[cat]:
            print(render_md(s, heading="###"))
    return 0


def cmd_followups(args):
    conn = db.connect()
    if args.action == "close":
        if not args.id or not db.close_followup(conn, args.id, "dropped" if args.dropped else "done"):
            print("no such follow-up", file=sys.stderr)
            return 1
        return 0
    for f in db.list_followups(conn, project=args.project, include_closed=args.all):
        print(f"[{f['id']}] {f['status']} {f['project'] or '-'}: {f['text']} ({local_date(f['started_at'])})")
    return 0


def cmd_stats(args):
    conn = db.connect()
    for r in db.stats(conn):
        if r["status"] != "pending":  # rows only marked "ended" are counted as waiting below
            print(f"{r['status']}: {r['n']}")
    now = time.time()
    waiting = len(sweep.candidates(conn, now, backfill=True))
    due = len(sweep.candidates(conn, now, backfill=False))
    note = f" ({waiting - due} still active, indexed after 2h idle)" if waiting > due else ""
    print(f"waiting to be indexed: {waiting}{note}")
    return 0


def cmd_resummarize(args):
    n = db.reset_for_resummary(db.connect())
    print(f"re-summarizing {n} session(s) from scratch")
    done = sweep.sweep(limit=None, verbose=True, wait=True)
    print(f"processed {done} transcript(s)")
    return 0


APP_REQUIREMENTS = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))),
                                "app-requirements.txt")


def app_lib_dir():
    return config.data_dir() / "app-lib"


def cmd_serve(args):
    lib = app_lib_dir()
    if args.install:
        import subprocess
        print(f"installing web app packages into {lib}", flush=True)
        rc = subprocess.call([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade",
                              "--target", str(lib), "-r", APP_REQUIREMENTS])
        if rc != 0:
            print("pip failed; see the output above", file=sys.stderr)
            return rc
        print("done")
    sys.path.insert(0, str(lib))
    try:
        from historyapp import server
    except ImportError as e:
        print(f"The web app needs extra packages ({e.name or e}).\n"
              "Install them with:  cc-history serve --install", file=sys.stderr)
        return 1
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"warning: serving on {args.host}; there is no login, so anyone who can reach "
              "this port can read your history", file=sys.stderr)
    server.serve(host=args.host, port=args.port, allow_hosts=args.allow_host)
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="cc-history", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    h = sub.add_parser("hook", help="run from a Claude Code hook (reads JSON on stdin)")
    h.add_argument("event", choices=["SessionStart", "SessionEnd"])
    h.set_defaults(func=cmd_hook)

    s = sub.add_parser("sweep", help="summarize transcripts that are due")
    s.add_argument("--backfill", action="store_true",
                   help="process every unsummarized transcript now, ignoring the idle wait")
    s.add_argument("--limit", type=int, help="max transcripts to process")
    s.add_argument("--background", action="store_true",
                   help="quiet; exit at once if another sweep is running (used by hooks)")
    s.set_defaults(func=cmd_sweep)

    q = sub.add_parser("search", help="full-text search over session records")
    q.add_argument("query", nargs="*")
    q.add_argument("--project")
    q.add_argument("--category", choices=config.CATEGORIES)
    q.add_argument("--since", help="YYYY-MM-DD (local)")
    q.add_argument("--until", help="YYYY-MM-DD (local, inclusive)")
    q.add_argument("--decisions", action="store_true", help="search decisions instead")
    q.add_argument("--limit", type=int, default=5)
    q.set_defaults(func=cmd_search)

    sh = sub.add_parser("show", help="print one session's full record")
    sh.add_argument("session_id")
    sh.set_defaults(func=cmd_show)

    r = sub.add_parser("report", help="sessions in a period, for reports")
    r.add_argument("--since", help="YYYY-MM-DD (local)")
    r.add_argument("--until", help="YYYY-MM-DD (local, inclusive)")
    r.add_argument("--project")
    r.add_argument("--format", choices=["md", "json"], default="md")
    r.set_defaults(func=cmd_report)

    f = sub.add_parser("followups", help="list or close follow-ups")
    f.add_argument("action", nargs="?", choices=["close"])
    f.add_argument("id", nargs="?", type=int)
    f.add_argument("--project")
    f.add_argument("--all", action="store_true", help="include closed ones")
    f.add_argument("--dropped", action="store_true", help="close as dropped instead of done")
    f.set_defaults(func=cmd_followups)

    st = sub.add_parser("stats", help="count sessions by status")
    st.set_defaults(func=cmd_stats)

    rs = sub.add_parser("resummarize",
                        help="re-run every summary from scratch (after summarizer changes)")
    rs.set_defaults(func=cmd_resummarize)

    sv = sub.add_parser("serve", help="run the web app for browsing history")
    sv.add_argument("--host", default="127.0.0.1",
                    help="address to bind (default 127.0.0.1; use an SSH tunnel for remote access)")
    sv.add_argument("--port", type=int, default=8001)
    sv.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="extra Host header to accept, e.g. a hostname you browse to")
    sv.add_argument("--install", action="store_true",
                    help="first install the app's packages into ~/.claude/history/app-lib")
    sv.set_defaults(func=cmd_serve)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
