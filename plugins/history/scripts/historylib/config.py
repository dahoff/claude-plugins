"""Paths, environment overrides and constants."""

import os
import shlex
from pathlib import Path

CATEGORIES = [
    "feature development",
    "bug fix / debugging",
    "refactor",
    "design / technical discussion",
    "research / learning",
    "integration / setup / config",
    "tooling / infrastructure",
    "docs",
    "review",
    "other",
]

IDLE_SECONDS = 2 * 60 * 60
SWEEP_LIMIT = 10
MAX_ATTEMPTS = 3
INPUT_CAP = 40_000
SUMMARIZER_ENV = "CLAUDE_HISTORY_SUMMARIZER"


def data_dir() -> Path:
    d = Path(os.environ.get("CLAUDE_HISTORY_DIR") or Path.home() / ".claude" / "history")
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "history.db"


def lock_path() -> Path:
    return data_dir() / "sweep.lock"


def log_path() -> Path:
    return data_dir() / "history.log"


OLD_BIN_NAMES = ["history"]  # earlier link names, removed by the hook


def bin_link() -> Path:
    return data_dir() / "bin" / "cc-history"


def projects_root() -> Path:
    return Path(os.environ.get("CLAUDE_HISTORY_PROJECTS") or Path.home() / ".claude" / "projects")


def claude_cmd() -> list[str]:
    return shlex.split(os.environ.get("CLAUDE_HISTORY_CLAUDE_CMD") or "claude")


def is_summarizer() -> bool:
    return os.environ.get(SUMMARIZER_ENV) == "1"
