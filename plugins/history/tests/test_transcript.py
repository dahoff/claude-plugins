import os
from pathlib import Path

import fixtures as fx
from helpers import TempEnvCase

from historylib import transcript as tr


class TranscriptTest(TempEnvCase):
    def path(self, name="s.jsonl"):
        return self.projects / "-p" / name

    def test_parse_extracts_messages_and_commits(self):
        p = fx.write(self.path(), fx.interactive())
        t = tr.parse(p)
        self.assertEqual(t.session_id, "s")  # the file name is the session id
        self.assertEqual(t.entrypoint, "cli")
        self.assertEqual(t.ai_title, "Fix login redirect loop")
        self.assertEqual(t.started_at, "2026-11-01T10:00:00Z")
        self.assertEqual(t.ended_at, "2026-11-01T10:31:00Z")
        roles = [r for r, _ in t.messages]
        self.assertEqual(roles, ["user", "assistant", "assistant", "user", "assistant"])
        self.assertNotIn("secret musing", " ".join(m for _, m in t.messages))
        self.assertEqual(t.commits, [{"repo": "app", "sha": "abc1234", "subject": "Fix login redirect"}])
        self.assertEqual(t.cwds, ["/nonexistent/app"])
        self.assertEqual(t.size, p.stat().st_size)

    def test_truncated_line_skipped(self):
        p = fx.write(self.path(), fx.interactive(), truncated_tail=True)
        t = tr.parse(p)
        self.assertEqual(len(t.messages), 5)

    def test_parse_from_offset_returns_only_new_messages(self):
        p = fx.write(self.path(), fx.interactive())
        size = p.stat().st_size
        fx.append(p, [fx.user("Now rename the helper function please", ts="2026-11-02T09:00:00Z")])
        t = tr.parse(p, offset=size)
        self.assertEqual(t.messages, [("user", "Now rename the helper function please")])

    def test_trivial_and_headless_detection(self):
        t = tr.parse(fx.write(self.path("a.jsonl"), [fx.user("hi"), fx.assistant("Hello!")]))
        self.assertTrue(tr.is_trivial(t))
        self.assertFalse(tr.is_trivial(tr.parse(fx.write(self.path("b.jsonl"), fx.interactive()))))
        h = tr.parse(fx.write(self.path("c.jsonl"), [fx.user("summarize this", entrypoint="sdk-cli")]))
        self.assertEqual(h.entrypoint, "sdk-cli")

    def test_condense_caps_head_and_tail(self):
        entries = [fx.user(f"message number {i} " + "x" * 200) for i in range(400)]
        t = tr.parse(fx.write(self.path(), entries))
        out = tr.condense(t, cap=5000)
        self.assertLess(len(out), 5000 + 100)
        self.assertIn("characters omitted", out)
        self.assertTrue(out.startswith("USER: message number 0 "))
        self.assertIn("message number 399 ", out[-300:])

    def test_project_name_worktree_paths(self):
        self.assertEqual(tr.project_name("/nonexistent/repo/.worktrees/feat-x"), "repo")
        self.assertEqual(tr.project_name("/x/y/.claude/worktrees/z"), "y")
        self.assertIsNone(tr.project_name(str(Path.home())))
        self.assertIsNone(tr.project_name("/tmp/abc"))
        self.assertIsNone(tr.project_name("/"))

    def test_project_name_real_worktree(self):
        here = Path(__file__).resolve().parent
        self.assertEqual(tr.project_name(str(here)), "claude-plugins")

    def test_quiet_commit_with_oneline_log_detected(self):
        entries = [
            fx.assistant("Committing.", tool=("q1", "git commit -qm 'Add x' && git log --oneline -1")),
            fx.tool_result("q1", "M  a.py\n0573cf3 Add focus skills"),
            fx.assistant("Listing history.", tool=("q2", "git commit -qm y && git log --oneline -3")),
            fx.tool_result("q2", "aaaaaaa one\nbbbbbbb two\nccccccc three"),
        ]
        t = tr.parse(fx.write(self.path(), entries))
        self.assertEqual(t.commits, [{"repo": "app", "sha": "0573cf3", "subject": "Add focus skills"}])

    def test_commit_repo_from_cd_or_git_c(self):
        entries = [
            fx.assistant("a", tool=("c1", "cd /nonexistent/dotfiles && git commit -m x")),
            fx.tool_result("c1", "[main 1111111] In dotfiles"),
            fx.assistant("b", tool=("c2", "git -C /nonexistent/other/.worktrees/f commit -m y")),
            fx.tool_result("c2", "[f 2222222] In other"),
        ]
        t = tr.parse(fx.write(self.path(), entries))
        self.assertEqual([c["repo"] for c in t.commits], ["dotfiles", "other"])

    def test_project_candidates(self):
        entries = fx.interactive() + [fx.user("check other repo", cwd="/nonexistent/repo/.worktrees/f")]
        t = tr.parse(fx.write(self.path(), entries))
        self.assertEqual(tr.project_candidates(t), ["app", "repo"])
