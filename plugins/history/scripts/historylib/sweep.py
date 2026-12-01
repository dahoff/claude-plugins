"""Find transcripts that need summarizing, summarize them, and run the hooks."""

import fcntl
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from . import config, db
from . import transcript as tr
from .summarize import MODEL, SummarizeError, summarize

HISTORY_PY = Path(__file__).resolve().parent.parent / "history.py"
LOG_MAX_BYTES = 1_000_000
SPAWN_ARGS = ["sweep", "--background"]
HOOK_DB_TIMEOUT = 2  # seconds; hooks must not stall session start/exit


def log(msg: str):
    try:
        path = config.log_path()
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            lines = path.read_text(errors="replace").splitlines()[-1000:]
            path.write_text("\n".join(lines) + "\n")
        with open(path, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def _eligible(row, size, mtime, now, backfill) -> bool:
    ready = backfill or (row is not None and row["ended_cleanly"]) \
        or now - mtime >= config.IDLE_SECONDS
    if not ready:
        return False
    if row is None or row["status"] is None:
        return True
    seen = row["seen_size"] if row["seen_size"] is not None else row["processed_size"]
    if size != seen:
        return True
    # Unchanged since the last look: only retry a failed attempt, up to the cap.
    return 0 < row["attempts"] < config.MAX_ATTEMPTS


def candidates(conn, now: float, backfill: bool) -> list:
    root = config.projects_root()
    files = []
    for p in root.glob("*/*.jsonl"):
        try:
            st = p.stat()
        except OSError:
            continue
        if _eligible(db.get_session(conn, p.stem), st.st_size, st.st_mtime, now, backfill):
            files.append((st.st_mtime, p))
    return [p for _, p in sorted(files)]


def _previous(conn, sid) -> dict:
    row = db.get_session(conn, sid)
    decisions = conn.execute("select decision, rationale from decisions where session_id = ?",
                             (sid,)).fetchall()
    followups = conn.execute(
        "select text, project from followups where session_id = ? and status = 'open'",
        (sid,)).fetchall()
    return {"title": row["title"], "body": row["body"], "outcome": row["outcome"],
            "decisions": [dict(d) for d in decisions], "followups": [dict(f) for f in followups]}


def process(conn, path: Path) -> str:
    full = tr.parse(path)
    sid = full.session_id
    if full.entrypoint != "cli" or tr.is_trivial(full):
        db.record_status(conn, sid, str(path), "skipped", full.size)
        return "skipped"
    row = db.get_session(conn, sid)
    work, previous = full, None
    if row is not None and row["title"] is not None and 0 < row["processed_size"] < full.size:
        work = tr.parse(path, offset=row["processed_size"], end=full.size)
        if not work.messages:
            db.set_processed(conn, sid, full.size)
            return "unchanged"
        # Keep the full session's metadata; send only the new messages.
        work.cwds, work.commits, work.ai_title = full.cwds, full.commits, full.ai_title
        work.started_at, work.branch = full.started_at, full.branch
        previous = _previous(conn, sid)
    try:
        summary = summarize(work, db.open_followups(conn, tr.project_candidates(full)), previous)
    except SummarizeError as e:
        db.record_status(conn, sid, str(path), "failed", full.size, error=str(e))
        log(f"failed {sid}: {e}")
        return "failed"
    meta = {"session_id": sid, "transcript_path": str(path), "started_at": full.started_at,
            "ended_at": full.ended_at, "start_dir": full.cwds[0] if full.cwds else None,
            "branch": full.branch, "commits": full.commits}
    db.save_summary(conn, meta, summary, size=full.size, model=MODEL)
    log(f"summarized {sid}: {summary['title']}")
    return "summarized"


def sweep(limit=config.SWEEP_LIMIT, backfill: bool = False, verbose: bool = False,
          wait: bool = False) -> int:
    """Summarize due transcripts. Returns how many were processed.

    Only one sweep runs at a time. Without `wait`, a sweep that finds another one running
    exits at once (hooks); with it, it waits for that one to finish (manual runs).
    A sweep with no limit that gets through every candidate marks the backfill complete.
    """
    lock = open(config.lock_path(), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        if not wait:
            lock.close()
            return 0
        if verbose:
            print("waiting for the running sweep to finish…", flush=True)
        fcntl.flock(lock, fcntl.LOCK_EX)
    try:
        conn = db.connect()
        todo = candidates(conn, time.time(), backfill)
        if limit is not None:
            todo = todo[:limit]
        done = 0
        for i, path in enumerate(todo, 1):
            seen = None
            try:
                seen = path.stat().st_size
                status = process(conn, path)
                db.set_seen(conn, path.stem, seen)
            except Exception as e:  # one bad transcript must not stop the sweep
                log(f"error {path}: {e}\n{traceback.format_exc()}")
                try:
                    db.record_status(conn, path.stem, str(path), "failed",
                                     seen or 0, error=repr(e))
                    if seen is not None:
                        db.set_seen(conn, path.stem, seen)
                except Exception:
                    pass
                status = "failed"
            done += 1
            if verbose:
                print(f"[{i}/{len(todo)}] {status:10} {path.stem}", flush=True)
        if limit is None and not db.backfill_complete(conn):
            db.set_backfill_complete(conn)
        return done
    finally:
        lock.close()


def _refresh_bin_link() -> bool:
    """Point bin/cc-history at this copy of history.py. True if it didn't exist before."""
    link = config.bin_link()
    created = not link.is_symlink()
    link.parent.mkdir(parents=True, exist_ok=True)
    for name in config.OLD_BIN_NAMES:
        old = link.parent / name
        if old.is_symlink():
            old.unlink()
    if link.is_symlink() and os.readlink(link) == str(HISTORY_PY):
        return False
    tmp = link.with_name(link.name + ".tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(HISTORY_PY)
    os.replace(tmp, link)
    return created


def _installed_message() -> str:
    link = config.bin_link()
    home = str(Path.home())

    def short(p: Path) -> str:
        s = str(p)
        return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s

    msg = f"cc-history installed to {short(link)}."
    path_dirs = [os.path.realpath(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    if os.path.realpath(link.parent) not in path_dirs:
        msg += f" Add {short(link.parent)} to your PATH to run it as cc-history."
    return msg


def _spawn_sweep():
    subprocess.Popen([sys.executable, str(HISTORY_PY)] + SPAWN_ARGS, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, cwd=config.data_dir())


def hook(event: str, payload: dict, spawn: bool = True) -> str | None:
    """Run a hook event. Returns a message to show the user, if any."""
    if config.is_summarizer():
        return None
    message = None
    try:
        sid = payload.get("session_id") if isinstance(payload, dict) else None
        if event == "SessionEnd" and sid:
            db.mark_ended(db.connect(timeout=HOOK_DB_TIMEOUT), sid, payload.get("transcript_path"))
        elif event == "SessionStart":
            if sid and payload.get("source") == "resume":
                db.clear_ended(db.connect(timeout=HOOK_DB_TIMEOUT), sid)
            if _refresh_bin_link():
                message = _installed_message()
    except Exception as e:
        log(f"hook {event} error: {e!r}")
    if spawn:
        try:
            _spawn_sweep()
        except Exception as e:
            log(f"spawn error: {e!r}")
    return message
