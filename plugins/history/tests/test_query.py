import contextlib
import io
import json

from helpers import TempEnvCase
from test_db import meta, summary

import history
from historylib import db


class QueryTest(TempEnvCase):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()
        db.save_summary(self.conn, meta("a", started_at="2026-10-05T10:00:00Z"), summary(),
                        size=1, model="haiku")
        db.save_summary(self.conn, meta("b", started_at="2026-11-02T10:00:00Z", commits=[]), summary(
            title="Set up Datasette for history db", body="Installed datasette via pipx.",
            outcome="Agreed to try Datasette first", projects=["history", "dotfiles"],
            categories=["integration / setup / config"],
            decisions=[{"decision": "Skip custom UI", "rationale": "Datasette covers search and export"}],
            followups=[]), size=1, model="haiku")

    def cli(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = history.main(list(argv))
        self.assertEqual(rc, 0)
        return buf.getvalue()

    def test_search_matches_any_text_field(self):
        self.assertEqual([r["id"] for r in db.search(self.conn, "cookie")], ["a"])   # body
        self.assertEqual([r["id"] for r in db.search(self.conn, "datasette")], ["b"])  # title
        self.assertEqual([r["id"] for r in db.search(self.conn, "abc1234")], ["a"])   # outcome

    def test_search_filters_project_category_dates(self):
        ids = lambda **kw: [r["id"] for r in db.search(self.conn, "", **kw)]
        self.assertEqual(ids(project="dotfiles"), ["b"])
        self.assertEqual(ids(category="bug fix / debugging"), ["a"])
        self.assertEqual(ids(since="2026-11-01"), ["b"])
        self.assertEqual(ids(until="2026-10-31"), ["a"])
        self.assertEqual(ids(), ["b", "a"])  # newest first

    def test_search_survives_fts_syntax(self):
        for q in ('foo-bar', '"unbalanced', 'a:b', 'x*', 'AND', '(', "log in"):
            db.search(self.conn, q)
        self.assertEqual([r["id"] for r in db.search(self.conn, "login redirect")], ["a"])

    def test_search_cli_one_line_per_hit(self):
        out = self.cli("search", "datasette")
        self.assertEqual(out.strip().splitlines(),
                         ["2026-11-02  Set up Datasette for history db  [dotfiles,history]  b"])

    def test_decisions_search(self):
        out = self.cli("search", "--decisions", "custom")
        self.assertIn("Skip custom UI — Datasette covers search and export  b", out)
        self.assertNotIn("SameSite", out)

    def test_show(self):
        out = self.cli("show", "a")
        self.assertIn("Fix login redirect bug", out)
        self.assertIn("claude --resume a", out)
        self.assertIn("abc1234", out)
        self.assertIn("Use SameSite=Lax cookies", out)
        self.assertIn("Add regression test for redirect", out)

    def test_followups_close(self):
        out = self.cli("followups")
        fid = int(out.split("]")[0].strip("["))
        self.assertIn("open app: Add regression test for redirect", out)
        self.cli("followups", "close", str(fid))
        self.assertEqual(self.cli("followups").strip(), "")
        self.assertIn("done", self.cli("followups", "--all"))

    def test_report_md_groups_by_category(self):
        out = self.cli("report", "--since", "2026-10-01")
        self.assertLess(out.index("## bug fix / debugging"), out.index("## integration / setup / config"))
        self.assertIn("Fix login redirect bug", out)
        self.assertIn("Skip custom UI", out)
        data = json.loads(self.cli("report", "--since", "2026-11-01", "--format", "json"))
        self.assertEqual([s["id"] for s in data], ["b"])
        self.assertEqual(data[0]["projects"], ["dotfiles", "history"])

    def test_stats(self):
        self.assertIn("summarized: 2", self.cli("stats"))

    def test_stats_counts_transcripts_not_yet_indexed(self):
        import fixtures as fx
        for name in ("new1", "new2"):
            fx.write(self.projects / "-p" / f"{name}.jsonl", fx.interactive())
        out = self.cli("stats")
        self.assertIn("waiting to be indexed: 2", out)
        self.assertNotIn("pending", out)
