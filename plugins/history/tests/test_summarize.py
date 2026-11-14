import json
import os

import fixtures as fx
from helpers import TempEnvCase

from historylib import config, summarize, transcript as tr


class SummarizeTest(TempEnvCase):
    def transcript(self):
        return tr.parse(fx.write(self.projects / "-p" / "s.jsonl", fx.interactive()))

    def test_run_claude_uses_stripped_flags(self):
        argv_file = self.tmp / "argv.json"
        os.environ["FAKE_CLAUDE_ARGV"] = str(argv_file)
        result = summarize.run_claude("hello")
        self.assertEqual(result["title"], "Fix login redirect loop")
        seen = json.loads(argv_file.read_text())
        argv = seen["argv"]
        for flag in ("-p", "--no-session-persistence", "--strict-mcp-config",
                     "--disable-slash-commands", "--json-schema", "--system-prompt"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--output-format") + 1], "json")
        self.assertEqual(seen["summarizer"], "1")
        self.assertEqual(os.path.realpath(seen["cwd"]), os.path.realpath(config.data_dir()))

    def test_normalize_maps_unknown_category_and_project(self):
        os.environ["FAKE_CLAUDE_MODE"] = "bad_category"
        out = summarize.summarize(self.transcript(), open_followups=[{"id": 1, "project": "app",
                                                                      "text": "old"}])
        self.assertEqual(out["categories"], ["other", "refactor"])
        self.assertEqual(out["followups"], [{"text": "Update docs", "project": None}])
        self.assertEqual(out["resolved_followups"], [1])
        self.assertLessEqual(len(out["title"]), 80)

    def test_run_claude_error_raises(self):
        for mode in ("error", "is_error"):
            os.environ["FAKE_CLAUDE_MODE"] = mode
            with self.assertRaises(summarize.SummarizeError):
                summarize.run_claude("hello")

    def test_prompt_includes_previous_record_when_incremental(self):
        t = self.transcript()
        prev = {"title": "Earlier title XYZ", "body": "b", "outcome": "o",
                "decisions": [], "followups": []}
        prompt = summarize.build_prompt(t, ["app"], [{"id": 7, "project": "app", "text": "do thing"}],
                                        previous=prev)
        self.assertIn("Earlier title XYZ", prompt)
        self.assertIn("[7] app: do thing", prompt)
        self.assertIn("USER: Please fix the login redirect loop", prompt)
        self.assertIn("app", prompt)
        self.assertNotIn("Earlier title XYZ", summarize.build_prompt(t, ["app"], [], previous=None))
