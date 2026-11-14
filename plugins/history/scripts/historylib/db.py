"""SQLite schema, writes and queries."""

import os
import sqlite3
from datetime import datetime, timezone

from . import config

SCHEMA = """
create table if not exists sessions (
  id text primary key,
  transcript_path text,
  started_at text,
  ended_at text,
  start_dir text,
  branch text,
  title text,
  body text,
  outcome text,
  status text,
  processed_size integer default 0,
  ended_cleanly integer default 0,
  attempts integer default 0,
  error text,
  summarized_at text,
  model text
);
create table if not exists session_projects (
  session_id text not null references sessions(id) on delete cascade,
  project text not null,
  primary key (session_id, project)
);
create table if not exists session_categories (
  session_id text not null references sessions(id) on delete cascade,
  category text not null,
  primary key (session_id, category)
);
create table if not exists commits (
  session_id text not null references sessions(id) on delete cascade,
  repo text,
  sha text,
  subject text
);
create table if not exists decisions (
  id integer primary key,
  session_id text not null references sessions(id) on delete cascade,
  decision text,
  rationale text
);
create table if not exists followups (
  id integer primary key,
  session_id text not null references sessions(id) on delete cascade,
  project text,
  text text,
  status text default 'open',
  resolved_by_session text,
  created_at text,
  resolved_at text
);
create index if not exists idx_followups_open on followups(status, project);
create index if not exists idx_sessions_started on sessions(started_at);

create virtual table if not exists sessions_fts using fts5(
  title, body, outcome, content='sessions', content_rowid='rowid');
create trigger if not exists sessions_ai after insert on sessions begin
  insert into sessions_fts(rowid, title, body, outcome)
  values (new.rowid, new.title, new.body, new.outcome);
end;
create trigger if not exists sessions_ad after delete on sessions begin
  insert into sessions_fts(sessions_fts, rowid, title, body, outcome)
  values ('delete', old.rowid, old.title, old.body, old.outcome);
end;
create trigger if not exists sessions_au after update on sessions begin
  insert into sessions_fts(sessions_fts, rowid, title, body, outcome)
  values ('delete', old.rowid, old.title, old.body, old.outcome);
  insert into sessions_fts(rowid, title, body, outcome)
  values (new.rowid, new.title, new.body, new.outcome);
end;

create virtual table if not exists decisions_fts using fts5(
  decision, rationale, content='decisions', content_rowid='id');
create trigger if not exists decisions_ai after insert on decisions begin
  insert into decisions_fts(rowid, decision, rationale)
  values (new.id, new.decision, new.rationale);
end;
create trigger if not exists decisions_ad after delete on decisions begin
  insert into decisions_fts(decisions_fts, rowid, decision, rationale)
  values ('delete', old.id, old.decision, old.rationale);
end;
create trigger if not exists decisions_au after update on decisions begin
  insert into decisions_fts(decisions_fts, rowid, decision, rationale)
  values ('delete', old.id, old.decision, old.rationale);
  insert into decisions_fts(rowid, decision, rationale)
  values (new.id, new.decision, new.rationale);
end;
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path=None) -> sqlite3.Connection:
    path = path or config.db_path()
    new = not os.path.exists(path)
    if new:
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys = on")
    conn.execute("pragma journal_mode = wal")
    conn.executescript(SCHEMA)
    return conn


def get_session(conn, sid):
    return conn.execute("select * from sessions where id = ?", (sid,)).fetchone()


def _ensure_row(conn, sid, transcript_path):
    conn.execute(
        "insert into sessions (id, transcript_path) values (?, ?) "
        "on conflict(id) do update set transcript_path = coalesce(excluded.transcript_path, transcript_path)",
        (sid, transcript_path))


def mark_ended(conn, sid, transcript_path):
    with conn:
        _ensure_row(conn, sid, transcript_path)
        conn.execute("update sessions set ended_cleanly = 1 where id = ?", (sid,))


def clear_ended(conn, sid):
    with conn:
        conn.execute("update sessions set ended_cleanly = 0 where id = ?", (sid,))


def record_status(conn, sid, transcript_path, status, size, error=None):
    with conn:
        _ensure_row(conn, sid, transcript_path)
        if status == "failed":
            conn.execute(
                "update sessions set status = 'failed', attempts = attempts + 1, error = ?, "
                "processed_size = ? where id = ?", (error, size, sid))
        else:
            conn.execute(
                "update sessions set status = ?, attempts = 0, error = null, processed_size = ? "
                "where id = ?", (status, size, sid))


def save_summary(conn, meta: dict, summary: dict, size: int, model: str):
    sid = meta["session_id"]
    now = now_iso()
    with conn:
        _ensure_row(conn, sid, meta.get("transcript_path"))
        conn.execute(
            """update sessions set started_at = ?, ended_at = ?, start_dir = ?, branch = ?,
               title = ?, body = ?, outcome = ?, status = 'summarized', processed_size = ?,
               attempts = 0, error = null, summarized_at = ?, model = ? where id = ?""",
            (meta.get("started_at"), meta.get("ended_at"), meta.get("start_dir"),
             meta.get("branch"), summary["title"], summary["body"], summary["outcome"],
             size, now, model, sid))
        for table in ("session_projects", "session_categories", "commits", "decisions"):
            conn.execute(f"delete from {table} where session_id = ?", (sid,))
        conn.executemany("insert or ignore into session_projects values (?, ?)",
                         [(sid, p) for p in summary["projects"]])
        conn.executemany("insert or ignore into session_categories values (?, ?)",
                         [(sid, c) for c in summary["categories"]])
        conn.executemany("insert into commits values (?, ?, ?, ?)",
                         [(sid, c["repo"], c["sha"], c["subject"]) for c in meta.get("commits", [])])
        conn.executemany("insert into decisions (session_id, decision, rationale) values (?, ?, ?)",
                         [(sid, d["decision"], d.get("rationale", "")) for d in summary["decisions"]])
        conn.execute("delete from followups where session_id = ? and status = 'open'", (sid,))
        conn.executemany(
            "insert into followups (session_id, project, text, status, created_at) "
            "values (?, ?, ?, 'open', ?)",
            [(sid, f.get("project"), f["text"], meta.get("ended_at") or now)
             for f in summary["followups"]])
        for fid in summary.get("resolved_followups", []):
            conn.execute(
                "update followups set status = 'done', resolved_by_session = ?, resolved_at = ? "
                "where id = ? and status = 'open' and session_id != ?", (sid, now, fid, sid))


def open_followups(conn, projects):
    if not projects:
        return []
    marks = ",".join("?" * len(projects))
    return conn.execute(
        f"select * from followups where status = 'open' and project in ({marks}) order by id",
        list(projects)).fetchall()
