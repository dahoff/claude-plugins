"""Subagent reports and other injected messages must not be read as the user's words."""

import contextlib
import io
import os
import time

import fixtures as fx
from helpers import TempEnvCase

import history
from historylib import db, summarize, transcript as tr


class InjectedMessagesTest(TempEnvCase):
    def test_agent_reports_labelled_not_counted_as_user(self):
        report = ("<task-notification>\n<summary>Agent \"Review Task 1\" finished</summary>\n"
                  "Minor: the test name says defaulting_false but only checks nullable.")
        entries = [
            fx.user("Please implement task one of the plan now"),
            fx.user(report, promptSource="system",
                    origin={"kind": "task-notification"}, turnOrigin="task_notification"),
            fx.user("[Request interrupted by user]"),
            fx.user("<bash-stdout>ok</bash-stdout>"),
        ]
        t = tr.parse(fx.write(self.projects / "-p" / "s.jsonl", entries))
        self.assertEqual([r for r, _ in t.messages], ["user", "agent"])
        self.assertEqual(tr.substantive_user_count(t), 1)
        out = tr.condense(t)
        self.assertIn("AGENT REPORT: <task-notification>", out)
        self.assertNotIn("USER: <task-notification>", out)

    def test_agent_message_prefix_labelled(self):
        t = tr.parse(fx.write(self.projects / "-p" / "s.jsonl", [
            fx.user('<agent-message from="abc">\nreport text here\n</agent-message>')]))
        self.assertEqual([r for r, _ in t.messages], ["agent"])

    def test_prompt_rules_for_agent_reports_and_plain_followups(self):
        p = summarize.SYSTEM_PROMPT
        self.assertIn("AGENT REPORT", p)
        self.assertIn("plain", p)


class ResummarizeTest(TempEnvCase):
    def run_cli(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(history.main(list(argv)), 0)
        return buf.getvalue()

    def test_resummarize_reprocesses_everything_from_scratch(self):
        for name in ("a", "b"):
            p = fx.write(self.projects / "-nonexistent-app" / f"{name}.jsonl", fx.interactive())
            t = time.time() - 3 * 3600
            os.utime(p, (t, t))
        self.run_cli("sweep", "--background")
        stdin_file = self.tmp / "stdin.txt"
        os.environ["FAKE_CLAUDE_STDIN"] = str(stdin_file)
        out = self.run_cli("resummarize")
        self.assertIn("processed 2 transcript(s)", out)
        self.assertNotIn("Previous record", stdin_file.read_text())
        n = db.connect().execute("select count(*) from sessions where status='summarized'").fetchone()[0]
        self.assertEqual(n, 2)
        self.assertEqual(self.run_cli("sweep"), "processed 0 transcript(s)\n")
