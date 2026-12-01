"""Shared test setup: import path and an isolated data directory."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
FIXTURES = HERE / "fixtures"
FAKE_CLAUDE = HERE / "fake_claude.py"

os.environ["CLAUDE_HISTORY_RETRY_DELAY"] = "0"  # before historylib is imported

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


class TempEnvCase(unittest.TestCase):
    """Points CLAUDE_HISTORY_DIR and CLAUDE_HISTORY_PROJECTS at temp dirs."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.data_dir = self.tmp / "data"
        self.projects = self.tmp / "projects"
        self.projects.mkdir()
        self._saved = {k: os.environ.get(k) for k in (
            "CLAUDE_HISTORY_DIR", "CLAUDE_HISTORY_PROJECTS",
            "CLAUDE_HISTORY_CLAUDE_CMD", "CLAUDE_HISTORY_SUMMARIZER",
            "FAKE_CLAUDE_MODE", "FAKE_CLAUDE_ARGV", "FAKE_CLAUDE_STDIN",
            "FAKE_CLAUDE_APPEND", "FAKE_CLAUDE_COUNTER", "PATH")}
        os.environ["CLAUDE_HISTORY_DIR"] = str(self.data_dir)
        os.environ["CLAUDE_HISTORY_PROJECTS"] = str(self.projects)
        os.environ["CLAUDE_HISTORY_CLAUDE_CMD"] = f"{sys.executable} {FAKE_CLAUDE}"
        for k in ("CLAUDE_HISTORY_SUMMARIZER", "FAKE_CLAUDE_MODE", "FAKE_CLAUDE_ARGV",
                  "FAKE_CLAUDE_STDIN", "FAKE_CLAUDE_APPEND"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()
