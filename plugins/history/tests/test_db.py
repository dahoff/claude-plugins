import stat

from helpers import TempEnvCase

from historylib import db


def meta(sid="s1", **kw):
    m = {
        "session_id": sid,
        "transcript_path": f"/x/{sid}.jsonl",
        "started_at": "2026-11-01T10:00:00Z",
        "ended_at": "2026-11-01T11:00:00Z",
        "start_dir": "/home/u/git/app",
        "branch": "main",
        "commits": [{"repo": "app", "sha": "abc1234", "subject": "Fix login"}],
    }
    m.update(kw)
    return m


def summary(**kw):
    s = {
        "title": "Fix login redirect bug",
        "body": "Traced the login redirect loop to a stale cookie.",
        "outcome": "Committed abc1234",
        "projects": ["app"],
        "categories": ["bug fix / debugging"],
        "decisions": [{"decision": "Use SameSite=Lax cookies", "rationale": "Strict broke OAuth"}],
        "followups": [{"text": "Add regression test for redirect", "project": "app"}],
        "resolved_followups": [],
    }
    s.update(kw)
    return s


class DbTest(TempEnvCase):
    def test_schema_created_and_private(self):
        conn = db.connect()
        mode = stat.S_IMODE(db.config.db_path().stat().st_mode)
        self.assertEqual(mode, 0o600)
        names = {r[0] for r in conn.execute("select name from sqlite_master")}
        for t in ("sessions", "session_projects", "session_categories", "commits",
                  "decisions", "followups", "sessions_fts", "decisions_fts"):
            self.assertIn(t, names)

    def test_save_summary_round_trip(self):
        conn = db.connect()
        db.save_summary(conn, meta(), summary(), size=100, model="haiku")
        row = db.get_session(conn, "s1")
        self.assertEqual(row["status"], "summarized")
        self.assertEqual(row["processed_size"], 100)
        hits = conn.execute("select rowid from sessions_fts where sessions_fts match 'login'").fetchall()
        self.assertEqual(len(hits), 1)
        hits = conn.execute("select rowid from decisions_fts where decisions_fts match 'samesite'").fetchall()
        self.assertEqual(len(hits), 1)
        commits = conn.execute("select repo, sha, subject from commits").fetchall()
        self.assertEqual([tuple(c) for c in commits], [("app", "abc1234", "Fix login")])

    def test_resave_replaces_children(self):
        conn = db.connect()
        db.save_summary(conn, meta(), summary(), size=100, model="haiku")
        db.save_summary(conn, meta(), summary(
            title="Refactor auth module", body="Split auth.py.", outcome="none",
            categories=["refactor"],
            decisions=[{"decision": "Keep tokens in memory", "rationale": "simpler"}]),
            size=200, model="haiku")
        cats = [r[0] for r in conn.execute("select category from session_categories")]
        self.assertEqual(cats, ["refactor"])
        decs = [r[0] for r in conn.execute("select decision from decisions")]
        self.assertEqual(decs, ["Keep tokens in memory"])
        self.assertEqual(conn.execute(
            "select count(*) from sessions_fts where sessions_fts match 'login'").fetchone()[0], 0)
        self.assertEqual(conn.execute(
            "select count(*) from decisions_fts where decisions_fts match 'samesite'").fetchone()[0], 0)
        self.assertEqual(conn.execute("select count(*) from followups").fetchone()[0], 1)

    def test_resolved_followup_kept_on_resave(self):
        conn = db.connect()
        db.save_summary(conn, meta("a"), summary(), size=100, model="haiku")
        fid = db.open_followups(conn, ["app"])[0]["id"]
        db.save_summary(conn, meta("b"), summary(followups=[], resolved_followups=[fid]),
                        size=50, model="haiku")
        db.save_summary(conn, meta("a"), summary(followups=[]), size=150, model="haiku")
        row = conn.execute("select status, resolved_by_session from followups where id=?",
                           (fid,)).fetchone()
        self.assertEqual(tuple(row), ("done", "b"))
        self.assertEqual(db.open_followups(conn, ["app"]), [])

    def test_failed_increments_attempts(self):
        conn = db.connect()
        db.record_status(conn, "s1", "/x/s1.jsonl", "failed", 10, error="boom")
        db.record_status(conn, "s1", "/x/s1.jsonl", "failed", 10, error="boom")
        row = db.get_session(conn, "s1")
        self.assertEqual((row["status"], row["attempts"], row["error"]), ("failed", 2, "boom"))
        db.record_status(conn, "s1", "/x/s1.jsonl", "skipped", 20)
        self.assertEqual(db.get_session(conn, "s1")["attempts"], 0)

    def test_mark_and_clear_ended(self):
        conn = db.connect()
        db.mark_ended(conn, "s1", "/x/s1.jsonl")
        self.assertEqual(db.get_session(conn, "s1")["ended_cleanly"], 1)
        db.clear_ended(conn, "s1")
        self.assertEqual(db.get_session(conn, "s1")["ended_cleanly"], 0)
