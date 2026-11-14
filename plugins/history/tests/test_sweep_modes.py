import contextlib
import fcntl
import io
import threading
import time

import fixtures as fx
from helpers import TempEnvCase

import history
from historylib import config, db, sweep


class SweepModesTest(TempEnvCase):
    def make_idle(self, n, prefix="s"):
        for i in range(n):
            p = fx.write(self.projects / "-nonexistent-app" / f"{prefix}{i}.jsonl", fx.interactive())
            t = time.time() - 3 * 3600
            import os
            os.utime(p, (t, t))

    def run_cli(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = history.main(list(argv))
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def summarized(self):
        return db.connect().execute(
            "select count(*) from sessions where status = 'summarized'").fetchone()[0]

    def test_first_background_sweep_is_unlimited_then_capped(self):
        self.make_idle(config.SWEEP_LIMIT + 2)
        self.assertFalse(db.backfill_complete(db.connect()))
        self.run_cli("sweep", "--background")
        self.assertEqual(self.summarized(), config.SWEEP_LIMIT + 2)
        self.assertTrue(db.backfill_complete(db.connect()))
        self.make_idle(config.SWEEP_LIMIT + 2, prefix="t")
        self.run_cli("sweep", "--background")
        self.assertEqual(self.summarized(), 2 * config.SWEEP_LIMIT + 2)

    def test_first_background_sweep_skips_recent_sessions(self):
        fx.write(self.projects / "-nonexistent-app" / "live.jsonl", fx.interactive())
        self.run_cli("sweep", "--background")
        self.assertIsNone(db.get_session(db.connect(), "live"))
        self.assertTrue(db.backfill_complete(db.connect()))

    def test_limited_sweep_does_not_mark_backfill_complete(self):
        self.make_idle(3)
        sweep.sweep(limit=2)
        self.assertFalse(db.backfill_complete(db.connect()))
        sweep.sweep(limit=None, backfill=True)
        self.assertTrue(db.backfill_complete(db.connect()))

    def test_background_sweep_exits_when_locked(self):
        self.make_idle(1)
        with open(config.lock_path(), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.run_cli("sweep", "--background")
        self.assertEqual(self.summarized(), 0)

    def test_manual_sweep_waits_for_running_sweep(self):
        self.make_idle(2)
        f = open(config.lock_path(), "w")
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        threading.Timer(1.0, f.close).start()
        out = self.run_cli("sweep", "--backfill")
        self.assertIn("waiting for the running sweep", out)
        self.assertIn("processed 2 transcript(s)", out)
        self.assertEqual(self.summarized(), 2)

    def test_hook_spawns_background_sweep(self):
        self.assertIn("--background", sweep.SPAWN_ARGS)
