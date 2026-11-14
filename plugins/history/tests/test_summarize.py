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

    def test_normalize_recovers_parameters_leaked_into_a_field(self):
        raw = {"title": "T", "body": "B", "categories": ["refactor"],
               "outcome": 'Pushed d5582f9.</outcome>\n<parameter name="projects">["ripcord"]'
                          '</parameter>\n<parameter name="decisions">[{"decision": "Ship it"}]'}
        out = summarize.normalize(raw, [], set())
        self.assertEqual(out["outcome"], "Pushed d5582f9.")
        self.assertEqual(out["projects"], ["ripcord"])
        self.assertEqual(out["decisions"], [{"decision": "Ship it", "rationale": ""}])
        # A field that is already present is not overwritten by a leaked copy.
        raw2 = dict(raw, projects=["app"])
        self.assertEqual(summarize.normalize(raw2, [], set())["projects"], ["app"])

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


class SummarizeRobustnessTest(TempEnvCase):
    def setUp(self):
        super().setUp()
        self._delay = summarize.RETRY_DELAY
        summarize.RETRY_DELAY = 0

    def tearDown(self):
        summarize.RETRY_DELAY = self._delay
        super().tearDown()

    def test_error_message_uses_stdout_when_stderr_empty(self):
        os.environ["FAKE_CLAUDE_MODE"] = "error_stdout"
        with self.assertRaises(summarize.SummarizeError) as cm:
            summarize.run_claude("hello")
        self.assertIn("529 overloaded", str(cm.exception))

    def test_transient_failure_retried_once(self):
        os.environ["FAKE_CLAUDE_MODE"] = "flaky"
        os.environ["FAKE_CLAUDE_COUNTER"] = str(self.tmp / "count")
        self.assertEqual(summarize.run_claude("hello")["title"], "Fix login redirect loop")
        self.assertEqual((self.tmp / "count").read_text(), "2")

    def test_minimal_output_accepted_with_defaults(self):
        os.environ["FAKE_CLAUDE_MODE"] = "minimal"
        t = tr.parse(fx.write(self.projects / "-p" / "s.jsonl", fx.interactive()))
        out = summarize.summarize(t, open_followups=[])
        self.assertEqual((out["projects"], out["decisions"], out["followups"]), ([], [], []))

    def test_schema_requires_only_core_fields(self):
        self.assertEqual(sorted(summarize.SCHEMA["required"]),
                         ["body", "categories", "outcome", "title"])
