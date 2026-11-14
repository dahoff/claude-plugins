import fcntl
import json
import os
import subprocess
import sys
import time

import fixtures as fx
from helpers import SCRIPTS, TempEnvCase

from historylib import config, db, sweep


class SweepTest(TempEnvCase):
    def make(self, name=fx.SID, entries=None, age=0, ended=False):
        p = fx.write(self.projects / "-nonexistent-app" / f"{name}.jsonl",
                     entries if entries is not None else fx.interactive())
        if age:
            t = time.time() - age
            os.utime(p, (t, t))
        if ended:
            db.mark_ended(db.connect(), p.stem, str(p))
        return p

    def row(self, sid=fx.SID):
        return db.get_session(db.connect(), sid)

    def test_sweep_summarizes_ended_and_idle_skips_recent(self):
        self.make("ended", ended=True)
        self.make("recent")
        self.make("idle", age=3 * 3600)
        self.assertEqual(sweep.sweep(limit=None, backfill=False), 2)
        self.assertEqual(self.row("ended")["status"], "summarized")
        self.assertEqual(self.row("idle")["status"], "summarized")
        self.assertIsNone(self.row("recent"))

    def test_headless_and_trivial_skipped_not_summarized(self):
        self.make("headless", [fx.user("summarize this please now", entrypoint="sdk-cli"),
                               fx.user("and another long message", entrypoint="sdk-cli")], ended=True)
        self.make("trivial", [fx.user("hi"), fx.assistant("Hello")], ended=True)
        sweep.sweep(limit=None, backfill=False)
        self.assertEqual(self.row("headless")["status"], "skipped")
        self.assertEqual(self.row("trivial")["status"], "skipped")
        self.assertIsNone(self.row("headless")["title"])

    def test_unchanged_size_not_reprocessed(self):
        self.make(ended=True)
        self.assertEqual(sweep.sweep(limit=None, backfill=False), 1)
        self.assertEqual(sweep.sweep(limit=None, backfill=False), 0)

    def test_growth_triggers_incremental_with_previous(self):
        p = self.make(ended=True)
        sweep.sweep(limit=None, backfill=False)
        fx.append(p, [fx.user("Now rename the helper function please", ts="2026-11-02T09:00:00Z")])
        stdin_file = self.tmp / "stdin.txt"
        os.environ["FAKE_CLAUDE_STDIN"] = str(stdin_file)
        self.assertEqual(sweep.sweep(limit=None, backfill=False), 1)
        prompt = stdin_file.read_text()
        self.assertIn("Previous record", prompt)
        self.assertIn("Fix login redirect loop", prompt)
        self.assertIn("Now rename the helper function", prompt)
        self.assertNotIn("USER: Please fix the login redirect loop", prompt)
        row = self.row()
        self.assertEqual(row["processed_size"], p.stat().st_size)
        self.assertEqual(row["ended_at"], "2026-11-02T09:00:00Z")
        self.assertEqual(row["started_at"], "2026-11-01T10:00:00Z")
        commits = db.connect().execute("select sha from commits").fetchall()
        self.assertEqual([c[0] for c in commits], ["abc1234"])

    def test_size_recorded_from_parse_not_after(self):
        p = self.make(ended=True)
        size = p.stat().st_size
        os.environ["FAKE_CLAUDE_APPEND"] = str(p)
        sweep.sweep(limit=None, backfill=False)
        self.assertEqual(self.row()["processed_size"], size)
        self.assertGreater(p.stat().st_size, size)

    def test_failure_retries_until_three_attempts(self):
        self.make(ended=True)
        os.environ["FAKE_CLAUDE_MODE"] = "error"
        for _ in range(5):
            sweep.sweep(limit=None, backfill=False)
        row = self.row()
        self.assertEqual((row["status"], row["attempts"]), ("failed", 3))
        os.environ["FAKE_CLAUDE_MODE"] = "ok"
        self.assertEqual(sweep.sweep(limit=None, backfill=False), 0)

    def test_second_sweep_exits_when_locked(self):
        self.make(ended=True)
        with open(config.lock_path(), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(sweep.sweep(limit=None, backfill=False), 0)
        self.assertIsNone(self.row()["status"])

    def test_limit_and_backfill(self):
        for i in range(3):
            self.make(f"s{i}")
        self.assertEqual(sweep.sweep(limit=None, backfill=False), 0)
        self.assertEqual(sweep.sweep(limit=2, backfill=True), 2)
        self.assertEqual(sweep.sweep(limit=None, backfill=True), 1)

    def test_subagent_transcripts_ignored(self):
        fx.write(self.projects / "-nonexistent-app" / fx.SID / "subagents" / "agent-1.jsonl",
                 fx.interactive())
        self.assertEqual(sweep.sweep(limit=None, backfill=True), 0)

    def test_hook_noop_under_summarizer_env(self):
        os.environ["CLAUDE_HISTORY_SUMMARIZER"] = "1"
        sweep.hook("SessionEnd", {"session_id": "x", "transcript_path": "/x.jsonl"}, spawn=False)
        self.assertFalse(config.db_path().exists())

    def test_hook_end_marks_and_resume_clears_ended(self):
        sweep.hook("SessionEnd", {"session_id": "x", "transcript_path": "/x.jsonl"}, spawn=False)
        self.assertEqual(self.row("x")["ended_cleanly"], 1)
        sweep.hook("SessionStart", {"session_id": "x", "source": "resume"}, spawn=False)
        self.assertEqual(self.row("x")["ended_cleanly"], 0)
        self.assertTrue(config.bin_link().is_symlink())
        self.assertTrue(os.access(config.bin_link(), os.X_OK))

    def test_hook_cli_silent_and_zero_on_bad_input(self):
        env = dict(os.environ, CLAUDE_HISTORY_SUMMARIZER="")
        proc = subprocess.run([sys.executable, str(SCRIPTS / "history.py"), "hook", "SessionStart"],
                              input="not json", capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))
