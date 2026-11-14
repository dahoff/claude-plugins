#!/usr/bin/env python3
"""history: summarize Claude Code sessions into a searchable SQLite database."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from historylib import config, sweep  # noqa: E402


def cmd_hook(args):
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    try:
        sweep.hook(args.event, payload)
    except Exception:
        pass
    return 0


def cmd_sweep(args):
    if config.is_summarizer():
        return 0
    limit = args.limit if args.limit is not None else (None if args.backfill else config.SWEEP_LIMIT)
    n = sweep.sweep(limit=limit, backfill=args.backfill, verbose=args.backfill)
    if args.backfill:
        print(f"processed {n} transcript(s)")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="history", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    h = sub.add_parser("hook", help="run from a Claude Code hook (reads JSON on stdin)")
    h.add_argument("event", choices=["SessionStart", "SessionEnd"])
    h.set_defaults(func=cmd_hook)

    s = sub.add_parser("sweep", help="summarize transcripts that are due")
    s.add_argument("--backfill", action="store_true",
                   help="process every unsummarized transcript now, ignoring the idle wait")
    s.add_argument("--limit", type=int, help="max transcripts to process")
    s.set_defaults(func=cmd_sweep)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
