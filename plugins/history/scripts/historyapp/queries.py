"""Read queries for the web app. Writes go through historylib.db."""

from collections import Counter, defaultdict
from datetime import timedelta

from historylib import db

from . import timefmt

SEP = "\x1f"
MARK_OPEN, MARK_CLOSE = "\x02", "\x03"  # replaced with <mark> after HTML escaping

SESSION_COLS = f"""s.id, s.started_at, s.ended_at, s.title, s.body, s.outcome, s.status,
  s.transcript_path, s.branch, s.start_dir,
  (select group_concat(project, '{SEP}') from (select project from session_projects
     where session_id = s.id order by project)) as projects,
  (select group_concat(category, '{SEP}') from session_categories where session_id = s.id)
     as categories,
  (select count(*) from commits where session_id = s.id) as n_commits,
  (select count(*) from decisions where session_id = s.id) as n_decisions,
  (select count(*) from followups where session_id = s.id and status = 'open') as n_open"""


def _split(v):
    return v.split(SEP) if v else []


def _session(row, snippet=None):
    d = dict(row)
    d["projects"] = _split(d["projects"])
    d["categories"] = _split(d["categories"])
    d["started"] = timefmt.parse_iso(d["started_at"])
    d["snippet"] = snippet if snippet is not None else d.pop("snippet", None)
    return d


def _bounds(first, last):
    lo = timefmt.to_utc_iso(timefmt.local_midnight(first)) if first else None
    hi = timefmt.to_utc_iso(timefmt.local_midnight(last + timedelta(days=1))) if last else None
    return lo, hi


def _where(project=None, category=None, first=None, last=None, alias="s"):
    where, args = [f"{alias}.status = 'summarized'"], []
    if project:
        where.append(f"exists (select 1 from session_projects p where p.session_id = {alias}.id "
                     "and p.project = ?)")
        args.append(project)
    if category:
        where.append(f"exists (select 1 from session_categories c where c.session_id = {alias}.id "
                     "and c.category = ?)")
        args.append(category)
    lo, hi = _bounds(first, last)
    if lo:
        where.append(f"{alias}.started_at >= ?")
        args.append(lo)
    if hi:
        where.append(f"{alias}.started_at < ?")
        args.append(hi)
    return where, args


def list_sessions(conn, q="", project=None, category=None, first=None, last=None,
                  limit=50, offset=0, order="recent"):
    where, args = _where(project, category, first, last)
    fq = db.fts_query(q or "")
    sql_from = "from sessions s"
    cols = SESSION_COLS
    if fq:
        sql_from += " join sessions_fts f on f.rowid = s.rowid"
        where.insert(0, "sessions_fts match ?")
        args.insert(0, fq)
        cols += (f", snippet(sessions_fts, -1, '{MARK_OPEN}', '{MARK_CLOSE}', '…', 18) "
                 "as snippet")
    w = " where " + " and ".join(where)
    total = conn.execute(f"select count(*) {sql_from}{w}", args).fetchone()[0]
    sort = "bm25(sessions_fts)" if fq and order == "relevance" else "s.started_at desc"
    rows = conn.execute(f"select {cols} {sql_from}{w} order by {sort} limit ? offset ?",
                        args + [limit, offset]).fetchall()
    return [_session(r) for r in rows], total


def group_by_day(sessions):
    groups = []
    for s in sessions:
        d = s["started"].date() if s["started"] else None
        if not groups or groups[-1]["date"] != d:
            groups.append({"date": d, "label": timefmt.day_label(d) if d else "Unknown date",
                           "sessions": []})
        groups[-1]["sessions"].append(s)
    return groups


def get_session(conn, sid):
    s = db.show(conn, sid)
    if s is None:
        return None
    s["started"] = timefmt.parse_iso(s["started_at"])
    s["followups"] = [_followup(r) for r in conn.execute(
        "select f.*, r.title as resolved_title, s.started_at from followups f "
        "join sessions s on s.id = f.session_id "
        "left join sessions r on r.id = f.resolved_by_session where f.session_id = ? order by f.id",
        (sid,))]
    s["resolved_here"] = [dict(r) for r in conn.execute(
        "select f.*, s.title as origin_title from followups f join sessions s on s.id = f.session_id "
        "where f.resolved_by_session = ? order by f.id", (sid,))]
    return s


def neighbours(conn, started_at):
    """Previous (older) and next (newer) summarized sessions."""
    if not started_at:
        return None, None
    prev = conn.execute("select id, title from sessions where status = 'summarized' and "
                        "started_at < ? order by started_at desc limit 1", (started_at,)).fetchone()
    nxt = conn.execute("select id, title from sessions where status = 'summarized' and "
                       "started_at > ? order by started_at limit 1", (started_at,)).fetchone()
    return prev, nxt


# ---------------------------------------------------------------- overview

def _period_counts(conn, first, last, project=None):
    where, args = _where(project, None, first, last)
    w = " and ".join(where)
    ids = f"select s.id from sessions s where {w}"
    one = lambda sql: conn.execute(sql, args).fetchone()[0]
    return {
        "sessions": one(f"select count(*) from ({ids})"),
        "commits": one(f"select count(*) from commits where session_id in ({ids})"),
        "decisions": one(f"select count(*) from decisions where session_id in ({ids})"),
        "projects": one(f"select count(distinct project) from session_projects "
                        f"where session_id in ({ids})"),
    }


def overview(conn, range_key):
    first, last = timefmt.range_bounds(range_key)
    if first is None:
        row = conn.execute("select min(started_at) from sessions where status = 'summarized'"
                           ).fetchone()[0]
        first = timefmt.parse_iso(row).date() if row else last
    days = (last - first).days + 1
    cur = _period_counts(conn, first, last)
    prev = None
    if range_key != "all":
        prev = _period_counts(conn, first - timedelta(days=days), first - timedelta(days=1))
    where, args = _where(None, None, first, last)
    w = " and ".join(where)
    starts = [timefmt.parse_iso(r[0]) for r in conn.execute(
        f"select s.started_at from sessions s where {w}", args)]
    by_project = conn.execute(
        f"select p.project, count(*) n from session_projects p join sessions s on s.id = p.session_id "
        f"where {w} group by 1 order by 2 desc, 1", args).fetchall()
    by_category = conn.execute(
        f"select c.category, count(*) n from session_categories c join sessions s "
        f"on s.id = c.session_id where {w} group by 1 order by 2 desc, 1", args).fetchall()
    lo, hi = _bounds(first, last)
    opened = conn.execute("select count(*) from followups where created_at >= ? and created_at < ?",
                          (lo, hi)).fetchone()[0]
    closed = conn.execute("select count(*) from followups where status != 'open' and "
                          "resolved_at >= ? and resolved_at < ?", (lo, hi)).fetchone()[0]
    return {
        "first": first, "last": last, "days": days, "cur": cur, "prev": prev,
        "activity": activity(starts, first, last),
        "by_project": [dict(r) for r in by_project],
        "by_category": [dict(r) for r in by_category],
        "followups_opened": opened, "followups_closed": closed,
    }


def activity(starts, first, last, max_bars=45):
    """Bucket session start times into days, or weeks when the range is long."""
    counts = Counter(d.date() for d in starts if d)
    days = (last - first).days + 1
    if days <= max_bars:
        bars = []
        for i in range(days):
            d = first + timedelta(days=i)
            bars.append({"label": d.strftime("%a %b ") + str(d.day), "n": counts.get(d, 0),
                         "tick": d.strftime("%a")[0] if days <= 14 else (str(d.day) if d.weekday() == 0 else ""),
                         "today": d == timefmt.today()})
        return {"unit": "day", "bars": bars, "max": max([b["n"] for b in bars] + [1])}
    start = first - timedelta(days=first.weekday())
    bars = []
    while start <= last:
        n = sum(counts.get(start + timedelta(days=i), 0) for i in range(7))
        bars.append({"label": "Week of " + start.strftime("%b ") + str(start.day), "n": n,
                     "tick": start.strftime("%b") if start.day <= 7 else "", "today": False})
        start += timedelta(days=7)
    return {"unit": "week", "bars": bars, "max": max([b["n"] for b in bars] + [1])}


def open_followup_count(conn):
    return conn.execute("select count(*) from followups where status = 'open'").fetchone()[0]


# ---------------------------------------------------------------- projects

def projects(conn, weeks=12):
    rows = conn.execute("""
      select p.project, count(*) as sessions, min(s.started_at) as first, max(s.started_at) as last,
        (select count(*) from commits c join session_projects p2 on p2.session_id = c.session_id
           join sessions s2 on s2.id = c.session_id
           where p2.project = p.project and s2.status = 'summarized') as commits,
        (select count(*) from decisions d join session_projects p3 on p3.session_id = d.session_id
           join sessions s3 on s3.id = d.session_id
           where p3.project = p.project and s3.status = 'summarized') as decisions,
        (select count(*) from followups f where f.project = p.project and f.status = 'open')
           as open_followups
      from session_projects p join sessions s on s.id = p.session_id
      where s.status = 'summarized' group by p.project order by last desc""").fetchall()
    starts = defaultdict(list)
    for r in conn.execute("select p.project, s.started_at from session_projects p join sessions s "
                          "on s.id = p.session_id where s.status = 'summarized'"):
        starts[r[0]].append(timefmt.parse_iso(r[1]))
    last = timefmt.today()
    first = last - timedelta(days=weeks * 7 - 1)
    out = []
    for r in rows:
        d = dict(r)
        d["last_dt"] = timefmt.parse_iso(d["last"])
        d["spark"] = activity(starts[d["project"]], first, last, max_bars=0)
        out.append(d)
    return out


def project(conn, name):
    row = conn.execute("""
      select count(*) n, min(s.started_at) first, max(s.started_at) last
      from session_projects p join sessions s on s.id = p.session_id
      where p.project = ? and s.status = 'summarized'""", (name,)).fetchone()
    has_followups = conn.execute("select 1 from followups where project = ? limit 1",
                                 (name,)).fetchone()
    if not row["n"] and not has_followups:
        return None
    sessions, _ = list_sessions(conn, project=name, limit=10_000)
    decisions = conn.execute("""
      select d.id, d.decision, d.rationale, s.id as session_id, s.started_at, s.title
      from decisions d join sessions s on s.id = d.session_id
      join session_projects p on p.session_id = s.id
      where p.project = ? and s.status = 'summarized' order by s.started_at desc, d.id""",
                             (name,)).fetchall()
    commits = conn.execute("""
      select c.repo, c.sha, c.subject, s.id as session_id, s.started_at, s.title
      from commits c join sessions s on s.id = c.session_id
      join session_projects p on p.session_id = s.id
      where p.project = ? and s.status = 'summarized' order by s.started_at desc, c.rowid""",
                           (name,)).fetchall()
    last = timefmt.today()
    first = last - timedelta(days=12 * 7 - 1)
    return {
        "name": name, "n_sessions": row["n"],
        "first": timefmt.parse_iso(row["first"]), "last": timefmt.parse_iso(row["last"]),
        "sessions": sessions, "days": group_by_day(sessions),
        "decisions": [_dated(r) for r in decisions],
        "commits": [_dated(r) for r in commits],
        "activity": activity([s["started"] for s in sessions], first, last, max_bars=0),
    }


def _dated(row):
    d = dict(row)
    d["started"] = timefmt.parse_iso(d.get("started_at"))
    return d


# ---------------------------------------------------------------- follow-ups

OLD_DAYS = 30


def followups(conn, project=None, status="open", include_older=False):
    sql = ("select f.*, s.title as session_title, s.started_at, "
           "r.title as resolved_title from followups f "
           "join sessions s on s.id = f.session_id "
           "left join sessions r on r.id = f.resolved_by_session where 1 = 1")
    args = []
    if status != "all":
        sql += " and f.status = ?"
        args.append(status)
    if project:
        sql += " and f.project = ?"
        args.append(project)
    rows = [_followup(r) for r in conn.execute(
        sql + " order by coalesce(f.created_at, s.started_at) desc, f.id desc", args)]
    hidden = 0
    if status == "open" and not include_older:
        keep = [r for r in rows if not r["old"]]
        hidden = len(rows) - len(keep)
        rows = keep
    return rows, hidden


def _followup(row):
    d = dict(row)
    d["created"] = timefmt.parse_iso(d.get("created_at") or d.get("started_at"))
    d["resolved"] = timefmt.parse_iso(d.get("resolved_at"))
    age = (timefmt.today() - d["created"].date()).days if d["created"] else 0
    d["age_days"] = age
    d["old"] = age > OLD_DAYS
    return d


def group_followups(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["project"] or "No project"].append(r)
    return sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0].lower()))


def followup_projects(conn):
    return [r[0] for r in conn.execute(
        "select project from followups where project is not null group by 1 order by 1")]


def get_followup(conn, fid):
    row = conn.execute("select * from followups where id = ?", (fid,)).fetchone()
    return dict(row) if row else None


def set_followup_status(conn, fid, status):
    if status == "open":
        with conn:
            cur = conn.execute("update followups set status = 'open', resolved_at = null, "
                               "resolved_by_session = null where id = ?", (fid,))
        return cur.rowcount
    return db.close_followup(conn, fid, status)


# ---------------------------------------------------------------- decisions / commits

def decisions(conn, q="", project=None, limit=200):
    where, args = _where(project, None, None, None)
    sql = ("select d.id, d.decision, d.rationale, s.id as session_id, s.started_at, s.title, "
           f"(select group_concat(project, '{SEP}') from session_projects where session_id = s.id) "
           "as projects from decisions d join sessions s on s.id = d.session_id")
    fq = db.fts_query(q or "")
    if fq:
        sql += " join decisions_fts f on f.rowid = d.id"
        where.insert(0, "decisions_fts match ?")
        args.insert(0, fq)
    sql += " where " + " and ".join(where) + " order by s.started_at desc, d.id limit ?"
    out = []
    for r in conn.execute(sql, args + [limit]):
        d = _dated(r)
        d["projects"] = _split(d["projects"])
        out.append(d)
    return out


def commits(conn, q="", repo=None, limit=300):
    sql = ("select c.repo, c.sha, c.subject, s.id as session_id, s.started_at, s.title "
           "from commits c join sessions s on s.id = c.session_id where s.status = 'summarized'")
    args = []
    if q:
        sql += " and (c.subject like ? or c.sha like ?)"
        args += [f"%{q}%", f"{q}%"]
    if repo:
        sql += " and c.repo = ?"
        args.append(repo)
    sql += " order by s.started_at desc, c.rowid limit ?"
    return [_dated(r) for r in conn.execute(sql, args + [limit])]


def commit_repos(conn):
    return [r[0] for r in conn.execute(
        "select repo from commits where repo is not null group by 1 order by count(*) desc, 1")]


def all_projects(conn):
    return [r[0] for r in conn.execute(
        "select p.project from session_projects p join sessions s on s.id = p.session_id "
        "where s.status = 'summarized' group by 1 order by count(*) desc, 1")]


# ---------------------------------------------------------------- indexing status

def status_counts(conn):
    return {r["status"]: r["n"] for r in db.stats(conn)}


def failed_sessions(conn):
    return [dict(r) for r in conn.execute(
        "select id, transcript_path, attempts, error, started_at, title from sessions "
        "where error is not null order by rowid desc limit 50")]
