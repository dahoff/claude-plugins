"""SQLite schema, writes and queries."""

import os
import sqlite3
from datetime import datetime, timedelta, timezone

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
  seen_size integer,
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
create table if not exists meta (
  key text primary key,
  value text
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


def connect(path=None, timeout: float = 30) -> sqlite3.Connection:
    path = path or config.db_path()
    new = not os.path.exists(path)
    if new:
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)
    conn = sqlite3.connect(path, timeout=timeout)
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
            # A session that already has a record keeps it (and stays searchable); only the
            # attempt count and the size that failed are recorded.
            conn.execute(
                "update sessions set status = case when title is not null then status else 'failed' end, "
                "processed_size = case when title is not null then processed_size else ? end, "
                "attempts = attempts + 1, error = ? where id = ?",
                (size, error, sid))
        else:
            conn.execute(
                "update sessions set status = ?, attempts = 0, error = null, "
                "processed_size = ? where id = ?", (status, size, sid))


def set_seen(conn, sid, size):
    """Record the file size a sweep looked at, so an unchanged file isn't looked at again."""
    with conn:
        conn.execute("update sessions set seen_size = ? where id = ?", (size, sid))


def backfill_complete(conn) -> bool:
    return conn.execute("select 1 from meta where key = 'backfill_complete'").fetchone() is not None


def set_backfill_complete(conn):
    with conn:
        conn.execute("insert or replace into meta values ('backfill_complete', ?)", (now_iso(),))


def reset_for_resummary(conn) -> int:
    """Make every processed session due for a full re-summary. Existing records stay
    searchable until each one is replaced."""
    with conn:
        cur = conn.execute("update sessions set seen_size = -1, processed_size = 0, attempts = 0, "
                           "error = null where status is not null")
    return cur.rowcount


def set_processed(conn, sid, size):
    """Advance the processed offset without re-summarizing (growth with no new messages)."""
    with conn:
        conn.execute("update sessions set processed_size = ? where id = ?", (size, sid))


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


# ---------------------------------------------------------------- queries

def fts_query(text: str) -> str:
    """Quote every term so user input can't be parsed as FTS syntax."""
    return " AND ".join('"' + t.replace('"', '""') + '"' for t in text.split())


def _day_bounds(since=None, until=None):
    """Local YYYY-MM-DD dates -> UTC ISO strings comparable with started_at."""
    def utc(day, add_days=0):
        d = datetime.strptime(day, "%Y-%m-%d") + timedelta(days=add_days)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return (utc(since) if since else None), (utc(until, 1) if until else None)


def _filters(project, category, since, until, alias="s"):
    lo, hi = _day_bounds(since, until)
    where, args = [], []
    if project:
        where.append(f"exists (select 1 from session_projects p where p.session_id = {alias}.id "
                     "and p.project = ?)")
        args.append(project)
    if category:
        where.append(f"exists (select 1 from session_categories c where c.session_id = {alias}.id "
                     "and c.category = ?)")
        args.append(category)
    if lo:
        where.append(f"{alias}.started_at >= ?")
        args.append(lo)
    if hi:
        where.append(f"{alias}.started_at < ?")
        args.append(hi)
    return where, args


def search(conn, query="", project=None, category=None, since=None, until=None,
           decisions=False, limit=5):
    where, args = _filters(project, category, since, until)
    q = fts_query(query or "")
    if decisions:
        sql = ("select d.session_id as id, s.started_at, d.decision, d.rationale "
               "from decisions d join sessions s on s.id = d.session_id")
        if q:
            sql += " join decisions_fts f on f.rowid = d.id"
            where.insert(0, "decisions_fts match ?")
            args.insert(0, q)
        order = "bm25(decisions_fts)" if q else "s.started_at desc"
    else:
        sql = ("select s.id, s.started_at, s.title, (select group_concat(project, ',') from "
               "(select project from session_projects where session_id = s.id order by project)) "
               "as projects from sessions s")
        if q:
            sql += " join sessions_fts f on f.rowid = s.rowid"
            where.insert(0, "sessions_fts match ?")
            args.insert(0, q)
        where.append("s.status = 'summarized'")
        order = "bm25(sessions_fts)" if q else "s.started_at desc"
    if where:
        sql += " where " + " and ".join(where)
    sql += f" order by {order} limit ?"
    return conn.execute(sql, args + [limit]).fetchall()


def show(conn, sid):
    row = get_session(conn, sid)
    if row is None:
        return None
    one = lambda sql: [r[0] for r in conn.execute(sql, (sid,))]
    rows = lambda sql: [dict(r) for r in conn.execute(sql, (sid,))]
    out = dict(row)
    out["projects"] = one("select project from session_projects where session_id = ? order by project")
    out["categories"] = one("select category from session_categories where session_id = ?")
    out["commits"] = rows("select repo, sha, subject from commits where session_id = ?")
    out["decisions"] = rows("select decision, rationale from decisions where session_id = ? order by id")
    out["followups"] = rows("select id, project, text, status from followups where session_id = ? "
                            "order by id")
    return out


def report(conn, since=None, until=None, project=None):
    where, args = _filters(project, None, since, until)
    where.append("s.status = 'summarized'")
    ids = [r[0] for r in conn.execute(
        "select s.id from sessions s where " + " and ".join(where) + " order by s.started_at", args)]
    return [show(conn, i) for i in ids]


def list_followups(conn, project=None, include_closed=False):
    sql = ("select f.*, s.started_at from followups f join sessions s on s.id = f.session_id "
           "where 1 = 1")
    args = []
    if not include_closed:
        sql += " and f.status = 'open'"
    if project:
        sql += " and f.project = ?"
        args.append(project)
    return conn.execute(sql + " order by f.id", args).fetchall()


def close_followup(conn, fid, status="done"):
    with conn:
        cur = conn.execute("update followups set status = ?, resolved_at = ? where id = ?",
                           (status, now_iso(), fid))
    return cur.rowcount


def stats(conn):
    return conn.execute("select coalesce(status, 'pending') as status, count(*) as n "
                        "from sessions group by 1 order by 1").fetchall()
