"""Web app tests. Skipped unless the app's packages are importable (see app-requirements.txt);
they are looked for on sys.path and in ~/.claude/history/app-lib."""

import json
import os
import re
import sys
import unittest
from pathlib import Path

from helpers import TempEnvCase
from test_db import meta, summary

APP_LIB = Path.home() / ".claude" / "history" / "app-lib"
if APP_LIB.is_dir() and str(APP_LIB) not in sys.path:
    sys.path.insert(0, str(APP_LIB))  # ahead of older system packages, like the CLI does

try:
    from starlette.testclient import TestClient
    from historyapp import conversation, server
    HAVE_APP = True
except ImportError:  # pragma: no cover
    HAVE_APP = False

from historylib import db

SID = "aaaaaaaa-1111-2222-3333-444444444444"
PENDING = "bbbbbbbb-1111-2222-3333-444444444444"


def entry(kind, ts, **kw):
    e = {"type": kind, "timestamp": ts, "sessionId": SID, "cwd": "/home/u/git/app",
         "entrypoint": "cli", "isSidechain": False, "version": "2.1.0"}
    e.update(kw)
    return e


def user(text, ts="2026-11-01T10:00:00Z", **kw):
    kw.setdefault("origin", {"kind": "human"})
    return entry("user", ts, message={"role": "user", "content": text}, **kw)


def assistant(blocks, ts="2026-11-01T10:00:05Z"):
    return entry("assistant", ts, message={"role": "assistant", "model": "claude-opus-5-5",
                                           "content": blocks})


def transcript():
    return [
        {"type": "custom-title", "customTitle": "login-fix", "sessionId": SID},
        user("<command-name>/clear</command-name>\n<command-message>clear</command-message>\n"
             "<command-args></command-args>"),
        user("<system-reminder>hidden</system-reminder>"),
        user("Caveat: meta", isMeta=True),
        user("Please fix the **login** redirect loop"),
        assistant([{"type": "thinking", "thinking": "private musing"},
                   {"type": "text", "text": "Looking at `auth.py` now.\n\n<script>alert(1)</script>"},
                   {"type": "tool_use", "id": "t1", "name": "Bash",
                    "input": {"command": "grep -n redirect auth.py", "description": "Find redirects"}}]),
        entry("user", "2026-11-01T10:00:06Z", message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "12: redirect(next)"}]}),
        assistant([{"type": "tool_use", "id": "t2", "name": "Edit",
                    "input": {"file_path": "/home/u/git/app/auth.py", "old_string": "redirect(next)",
                              "new_string": "redirect(safe(next))"}}]),
        entry("user", "2026-11-01T10:00:07Z", message={"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t2", "content": "boom", "is_error": True}]}),
        assistant([{"type": "text", "text": "Fixed. See [docs](https://example.com)."}], ts="2026-11-01T10:01:00Z"),
        entry("attachment", "2026-11-01T10:01:30Z", attachment={
            "type": "queued_command", "prompt": "also add a test", "humanTurn": True,
            "timestamp": "2026-11-01T10:01:30Z"}),
        user("<task-notification>\n<summary>Tests finished</summary>\n</task-notification>",
             origin={"kind": "task-notification"}, promptSource="system"),
        user("Agent report: all good", origin={"kind": "agent"}, promptSource="system"),
        entry("system", "2026-11-01T10:02:00Z", subtype="compact_boundary", content="compacted"),
        user("Base directory for this skill: /x/skills/tdd\n\n# TDD", isMeta=True),
        {"type": "cost-state", "totalCostUSD": 1.5, "totalLinesAdded": 3, "totalLinesRemoved": 1},
    ]


@unittest.skipUnless(HAVE_APP, "web app packages not installed")
class ConversationTest(TempEnvCase):
    def write(self, sid=SID, rows=None):
        d = self.projects / "-home-u-git-app"
        d.mkdir(exist_ok=True)
        p = d / f"{sid}.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in (rows or transcript())) + "\n")
        return p

    def test_items(self):
        r = conversation.parse(self.write())
        kinds = [i["kind"] for i in r["items"]]
        self.assertEqual(kinds, ["command", "user", "assistant", "tools", "assistant", "user",
                                 "event", "agent", "event", "context"])
        items = r["items"]
        self.assertEqual(items[0]["name"], "clear")
        self.assertNotIn("private musing", json.dumps(items))
        self.assertNotIn("hidden", json.dumps(items))
        calls = items[3]["calls"]
        self.assertEqual([c["name"] for c in calls], ["Bash", "Edit"])
        self.assertEqual(calls[0]["summary"], "Find redirects")
        self.assertEqual(calls[0]["output"], "12: redirect(next)")
        self.assertTrue(calls[1]["is_error"])
        self.assertIn("-redirect(next)", calls[1]["diff"])
        self.assertIn("+redirect(safe(next))", calls[1]["diff"])
        self.assertTrue(items[5]["queued"])
        self.assertEqual(items[6]["label"], "Background task: Tests finished")
        self.assertIn("tdd", items[9]["label"])
        m = r["meta"]
        self.assertEqual((m["turns"], m["tool_calls"], m["compactions"]), (2, 2, 1))
        self.assertEqual(m["custom_title"], "login-fix")
        self.assertEqual(m["cost"]["totalCostUSD"], 1.5)

    def test_find_transcript_stays_inside_projects_root(self):
        p = self.write()
        self.assertEqual(conversation.find_transcript(SID), p.resolve())
        outside = self.tmp / "elsewhere.jsonl"
        outside.write_text("{}\n")
        self.assertIsNone(conversation.find_transcript("../../etc", str(outside)))
        self.assertIsNone(conversation.find_transcript("nope"))

    def test_light_info(self):
        info = conversation.light_info(self.write())
        self.assertEqual(info["title"], "login-fix")
        self.assertEqual(info["first_prompt"], "Please fix the **login** redirect loop")
        self.assertEqual(info["turns"], 1)


@unittest.skipUnless(HAVE_APP, "web app packages not installed")
class AppTest(ConversationTest):
    def setUp(self):
        super().setUp()
        self.conn = db.connect()
        path = self.write()
        db.save_summary(self.conn, meta(SID, transcript_path=str(path)), summary(), size=1,
                        model="haiku")
        db.save_summary(self.conn, meta("gone", started_at="2026-10-01T10:00:00Z", commits=[]),
                        summary(title="Old session about caching", followups=[]), size=1,
                        model="haiku")
        self.fid = self.conn.execute("select id from followups").fetchone()[0]
        self.client = TestClient(server.create_app(with_datasette=False,
                                                   allowed_hosts=["testserver"]))

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def get(self, url, code=200):
        r = self.client.get(url)
        self.assertEqual(r.status_code, code, url)
        return r.text

    def test_pages_render(self):
        for url in ["/", "/?range=all", "/?range=bogus", "/sessions", "/sessions?range=30d",
                    "/projects", "/projects/app", "/followups", "/followups?status=all",
                    "/followups?older=1", "/decisions", "/decisions?q=cookies", "/commits",
                    "/commits?q=abc", "/report", "/report?period=last-month",
                    "/report?period=custom&from=2026-10-01&to=2026-11-30", "/status"]:
            self.get(url)

    def test_overview_lists_sessions_and_followups(self):
        html = self.get("/?range=all")
        self.assertIn("Fix login redirect bug", html)
        self.assertIn("Add regression test for redirect", html)

    def test_search(self):
        html = self.get("/sessions?q=caching")
        self.assertIn("Old session about caching", html)
        self.assertNotIn(f"/sessions/{SID}\"", html)
        self.assertIn("<mark>", self.get("/sessions?q=stale"))

    def test_session_page(self):
        html = self.get(f"/sessions/{SID}")
        self.assertIn("claude --resume " + SID, html)
        self.assertIn("Use SameSite=Lax cookies", html)
        self.assertIn("<code>auth.py</code>", html)  # assistant Markdown rendered
        self.assertNotIn("<script>alert(1)</script>", html)  # raw HTML escaped
        self.assertIn("Please fix the **login** redirect loop", html)  # user text kept literal
        self.assertIn("$1.50", html)
        self.assertIn('href="https://example.com" target="_blank" rel="noopener noreferrer"', html)

    def test_missing_transcript(self):
        html = self.get("/sessions/gone")
        self.assertIn("The transcript file is gone", html)
        self.get("/sessions/gone/raw", 404)
        self.get("/sessions/nope", 404)

    def test_raw_download(self):
        r = self.client.get(f"/sessions/{SID}/raw")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["content-disposition"])

    def test_unsummarized_transcript_is_listed_and_viewable(self):
        rows = transcript()
        for r in rows:
            if "sessionId" in r:
                r["sessionId"] = PENDING
        self.write(PENDING, rows)
        html = self.get("/")
        self.assertIn(f"/sessions/{PENDING}", html)
        self.assertIn("Not summarized yet", self.get(f"/sessions/{PENDING}"))
        self.assertIn(f"/sessions/{PENDING}", self.get("/sessions?q=login"))

    def test_followup_counts_follow_project_filter(self):
        all_counts = re.findall(r'class="seg-n">(\d+)<', self.get("/followups"))
        self.assertEqual(all_counts[0], "1")
        other = re.findall(r'class="seg-n">(\d+)<', self.get("/followups?project=elsewhere"))
        self.assertEqual(other, ["0", "0", "0", "0"])

    def test_project_404(self):
        self.get("/projects/nope", 404)

    def post(self, fid, body, headers=None):
        h = {"X-History": "1"} if headers is None else headers
        return self.client.post(f"/api/followups/{fid}", content=json.dumps(body), headers=h)

    def test_followup_actions(self):
        self.assertEqual(self.post(self.fid, {"status": "done"}, headers={}).status_code, 403)
        self.assertEqual(self.post(self.fid, {"status": "bogus"}).status_code, 400)
        self.assertEqual(self.post(9999, {"status": "done"}).status_code, 404)
        r = self.post(self.fid, {"status": "dropped"})
        self.assertEqual(r.json(), {"id": self.fid, "status": "dropped", "open_total": 0})
        row = self.conn.execute("select status, resolved_at from followups where id = ?",
                                (self.fid,)).fetchone()
        self.assertEqual(row["status"], "dropped")
        self.assertIsNotNone(row["resolved_at"])
        self.assertEqual(self.post(self.fid, {"status": "open"}).json()["open_total"], 1)
        row = self.conn.execute("select status, resolved_at from followups where id = ?",
                                (self.fid,)).fetchone()
        self.assertEqual((row["status"], row["resolved_at"]), ("open", None))

    def test_report_markdown(self):
        r = self.client.get("/report.md?period=custom&from=2026-10-01&to=2026-11-30")
        self.assertIn("# Work report: 2026-10-01 to 2026-11-30", r.text)
        self.assertIn("### Fix login redirect bug", r.text)

    def test_rejects_unknown_host(self):
        r = self.client.get("/", headers={"host": "evil.example"})
        self.assertEqual(r.status_code, 400)


@unittest.skipUnless(HAVE_APP, "web app packages not installed")
class DatasetteMountTest(TempEnvCase):
    def test_data_is_mounted(self):
        db.connect().close()
        app = server.create_app(allowed_hosts=["testserver"])
        with TestClient(app) as client:
            r = client.get("/data/")
            self.assertEqual(r.status_code, 200)
            self.assertIn("history", r.text)
            r = client.get("/data/history/sessions")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(client.get("/data/", headers={"host": "evil.example"}).status_code, 400)
            self.assertEqual(client.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
