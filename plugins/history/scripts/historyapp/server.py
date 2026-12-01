"""The web app: Starlette pages plus Datasette mounted at /data/."""

import contextlib
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                                 RedirectResponse)
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from historylib import config, db

from . import conversation, queries, render, timefmt

HERE = Path(__file__).resolve().parent
DATA_PREFIX = "/data"
PAGE_SIZE = 50
RECENT_UNINDEXED_DAYS = 7

env = render.build_env()


def connect():
    return db.connect(timeout=5)


def page(request, template, **ctx):
    ctx.setdefault("nav", "")
    with contextlib.closing(connect()) as conn:
        ctx["open_followups_total"] = queries.open_followup_count(conn)
    ctx["request"] = request
    ctx["data_url"] = DATA_PREFIX + "/"
    ctx["qs"] = lambda **kw: _qs(request, **kw)
    return HTMLResponse(env.get_template(template).render(**ctx))


def _qs(request, **changes):
    """The current query string with some parameters changed (None removes one)."""
    params = dict(request.query_params)
    params.pop("page", None)
    for k, v in changes.items():
        if v is None or v == "":
            params.pop(k, None)
        else:
            params[k] = v
    return ("?" + urlencode(params)) if params else "?"


def data_link(table, **filters):
    q = urlencode({k: v for k, v in filters.items() if v is not None})
    return f"{DATA_PREFIX}/history/{table}" + (f"?{q}" if q else "")


env.globals["data_link"] = data_link


def _range(request, default="7d"):
    key = request.query_params.get("range", default)
    return key if key in timefmt.RANGES else default


def _int(v, default):
    try:
        return max(int(v), 1)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------- unindexed transcripts

def unindexed_recent(conn, days=RECENT_UNINDEXED_DAYS, project=None):
    """Transcripts touched recently that have no summary yet (active, or waiting for the
    background sweep). They would otherwise be invisible until summarized."""
    cutoff = time.time() - days * 86400
    out = []
    for p in config.projects_root().glob("*/*.jsonl"):
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            continue
        row = db.get_session(conn, p.stem)
        if row is not None and (row["title"] or row["status"] == "skipped"):
            continue
        try:
            info = conversation.light_info(p)
        except OSError:
            continue
        if info["entrypoint"] not in ("cli", "") or not info["turns"]:
            continue
        from historylib.transcript import project_name
        proj = project_name(info["cwd"]) if info["cwd"] else None
        if project and proj != project:
            continue
        out.append({"id": p.stem, "title": info["title"] or info["first_prompt"] or "(no prompt)",
                    "first_prompt": info["first_prompt"], "project": proj,
                    "started": timefmt.parse_iso(info["first_ts"]),
                    "last": timefmt.parse_iso(info["last_ts"]), "turns": info["turns"],
                    "active": _recent(info["last_ts"], config.IDLE_SECONDS),
                    "failed": bool(row is not None and row["status"] == "failed")})
    out.sort(key=lambda s: s["last"] or s["started"] or 0, reverse=True)
    return out


def _recent(iso, seconds):
    dt = timefmt.parse_iso(iso)
    return bool(dt) and (time.time() - dt.timestamp()) < seconds


# ---------------------------------------------------------------- pages

def overview(request):
    key = _range(request)
    with contextlib.closing(connect()) as conn:
        ov = queries.overview(conn, key)
        recent, _ = queries.list_sessions(conn, limit=25)
        pending = unindexed_recent(conn)
        fups, hidden = queries.followups(conn)
    return page(request, "overview.html", nav="overview", range_key=key, ov=ov,
                days=queries.group_by_day(recent), pending=pending, followups=fups[:8],
                followups_more=max(len(fups) - 8, 0) + hidden)


def sessions(request):
    qp = request.query_params
    q = qp.get("q", "").strip()
    project = qp.get("project") or None
    category = qp.get("category") or None
    key = _range(request, default="all")
    order = "relevance" if qp.get("sort") == "relevance" else "recent"
    pg = _int(qp.get("page"), 1)
    first, last = timefmt.range_bounds(key)
    with contextlib.closing(connect()) as conn:
        rows, total = queries.list_sessions(conn, q=q, project=project, category=category,
                                            first=first, last=last, limit=PAGE_SIZE,
                                            offset=(pg - 1) * PAGE_SIZE, order=order)
        pending = [] if (category or pg > 1) else unindexed_recent(conn, project=project)
        if q:
            words = q.lower().split()
            pending = [p for p in pending
                       if all(w in (p["title"] + " " + p["first_prompt"]).lower() for w in words)]
        if key != "all" and pending and first:
            pending = [p for p in pending if p["started"] and p["started"].date() >= first]
        projects = queries.all_projects(conn)
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    return page(request, "sessions.html", nav="sessions", q=q, project=project, category=category,
                range_key=key, order=order, total=total, page_no=pg, pages=pages,
                days=queries.group_by_day(rows), flat=(q and order == "relevance"), rows=rows,
                pending=pending, projects=projects)


def session(request):
    sid = request.path_params["sid"]
    with contextlib.closing(connect()) as conn:
        s = queries.get_session(conn, sid)
        prev, nxt = queries.neighbours(conn, s["started_at"]) if s else (None, None)
    path = conversation.find_transcript(sid, s["transcript_path"] if s else None)
    if s is None and path is None:
        raise HTTPException(404, "No session with that id.")
    convo = None
    error = None
    if path is not None:
        try:
            convo = conversation.load(path)
        except OSError as e:
            error = str(e)
    meta = convo["meta"] if convo else {}
    if s is None:  # transcript only: not summarized yet
        info = conversation.light_info(path)
        s = {"id": sid, "title": None, "fallback_title": info["title"] or info["first_prompt"],
             "status": None, "projects": [], "categories": [], "commits": [], "decisions": [],
             "followups": [], "resolved_here": [], "body": None, "outcome": None,
             "started_at": info["first_ts"], "ended_at": info["last_ts"],
             "started": timefmt.parse_iso(info["first_ts"]), "branch": None,
             "start_dir": info["cwd"]}
    outline = [it for it in (convo["items"] if convo else []) if it["kind"] == "user"]
    return page(request, "session.html", nav="sessions", s=s, convo=convo, meta=meta,
                path=path, error=error, outline=outline, prev=prev, next=nxt,
                cost=meta.get("cost"))


def session_raw(request):
    sid = request.path_params["sid"]
    with contextlib.closing(connect()) as conn:
        s = db.get_session(conn, sid)
    path = conversation.find_transcript(sid, s["transcript_path"] if s else None)
    if path is None:
        raise HTTPException(404, "The transcript file no longer exists.")
    return FileResponse(path, media_type="application/x-ndjson", filename=f"{sid}.jsonl")


def projects_page(request):
    with contextlib.closing(connect()) as conn:
        rows = queries.projects(conn)
    return page(request, "projects.html", nav="projects", projects=rows)


def project_page(request):
    name = request.path_params["name"]
    include_older = request.query_params.get("older") == "1"
    with contextlib.closing(connect()) as conn:
        p = queries.project(conn, name)
        if p is None:
            raise HTTPException(404, f"No sessions for project “{name}”.")
        fups, hidden = queries.followups(conn, project=name, include_older=include_older)
        pending = unindexed_recent(conn, project=name)
    p["open_followups"] = len(fups) + hidden
    return page(request, "project.html", nav="projects", p=p, followups=fups, hidden=hidden,
                include_older=include_older, pending=pending)


def followups_page(request):
    qp = request.query_params
    status = qp.get("status", "open")
    if status not in ("open", "done", "dropped", "all"):
        status = "open"
    project = qp.get("project") or None
    include_older = qp.get("older") == "1"
    with contextlib.closing(connect()) as conn:
        rows, hidden = queries.followups(conn, project=project, status=status,
                                         include_older=include_older)
        projects = queries.followup_projects(conn)
        counts = {r[0]: r[1] for r in conn.execute(
            "select status, count(*) from followups where ? is null or project = ? group by 1",
            (project, project))}
    return page(request, "followups.html", nav="followups", rows=rows,
                groups=queries.group_followups(rows), hidden=hidden, status=status,
                project=project, include_older=include_older, projects=projects, counts=counts)


async def followup_api(request: Request):
    if request.headers.get("x-history") != "1":
        return JSONResponse({"error": "missing X-History header"}, status_code=403)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    status = body.get("status") if isinstance(body, dict) else None
    if status not in ("open", "done", "dropped"):
        return JSONResponse({"error": "status must be open, done or dropped"}, status_code=400)
    fid = request.path_params["fid"]
    with contextlib.closing(connect()) as conn:
        if not queries.set_followup_status(conn, fid, status):
            return JSONResponse({"error": "no such follow-up"}, status_code=404)
        row = queries.get_followup(conn, fid)
        total = queries.open_followup_count(conn)
    return JSONResponse({"id": row["id"], "status": row["status"], "open_total": total})


def decisions_page(request):
    qp = request.query_params
    q = qp.get("q", "").strip()
    project = qp.get("project") or None
    with contextlib.closing(connect()) as conn:
        rows = queries.decisions(conn, q=q, project=project)
        projects = queries.all_projects(conn)
    groups = []
    for r in rows:
        if not groups or groups[-1]["session_id"] != r["session_id"]:
            groups.append({"session_id": r["session_id"], "title": r["title"],
                           "started": r["started"], "projects": r["projects"], "items": []})
        groups[-1]["items"].append(r)
    return page(request, "decisions.html", nav="decisions", q=q, project=project,
                groups=groups, count=len(rows), projects=projects)


def commits_page(request):
    qp = request.query_params
    q = qp.get("q", "").strip()
    repo = qp.get("repo") or None
    with contextlib.closing(connect()) as conn:
        rows = queries.commits(conn, q=q, repo=repo)
        repos = queries.commit_repos(conn)
    return page(request, "commits.html", nav="commits", q=q, repo=repo, rows=rows, repos=repos)


REPORT_PERIODS = {
    "this-week": "This week", "last-week": "Last week",
    "this-month": "This month", "last-month": "Last month",
}


def report_bounds(request):
    qp = request.query_params
    t = timefmt.today()
    key = qp.get("period", "this-week")
    if key == "custom":
        try:
            first = date.fromisoformat(qp.get("from", ""))
            last = date.fromisoformat(qp.get("to", "")) if qp.get("to") else t
            return key, first, max(first, last)
        except ValueError:
            key = "this-week"
    if key == "last-week":
        first = t - timedelta(days=t.weekday() + 7)
        return key, first, first + timedelta(days=6)
    if key == "this-month":
        return key, t.replace(day=1), t
    if key == "last-month":
        last = t.replace(day=1) - timedelta(days=1)
        return key, last.replace(day=1), last
    return "this-week", t - timedelta(days=t.weekday()), t


def report_page(request):
    key, first, last = report_bounds(request)
    project = request.query_params.get("project") or None
    with contextlib.closing(connect()) as conn:
        sessions = db.report(conn, since=first.isoformat(), until=last.isoformat(),
                             project=project)
        projects = queries.all_projects(conn)
    for s in sessions:
        s["started"] = timefmt.parse_iso(s["started_at"])
    groups = {}
    for s in sessions:
        groups.setdefault((s["categories"] or ["other"])[0], []).append(s)
    ordered = [(c, groups[c]) for c in config.CATEGORIES if c in groups]
    by_project = {}
    for s in sessions:
        for p in s["projects"]:
            by_project[p] = by_project.get(p, 0) + 1
    totals = {"sessions": len(sessions),
              "commits": sum(len(s["commits"]) for s in sessions),
              "decisions": sum(len(s["decisions"]) for s in sessions),
              "followups": sum(1 for s in sessions for f in s["followups"] if f["status"] == "open")}
    return page(request, "report.html", nav="report", period=key, periods=REPORT_PERIODS,
                first=first, last=last, groups=ordered, totals=totals, project=project,
                projects=projects, by_project=sorted(by_project.items(), key=lambda kv: -kv[1]))


def report_markdown(request):
    import history  # the CLI module; reuses its Markdown rendering
    key, first, last = report_bounds(request)
    project = request.query_params.get("project") or None
    with contextlib.closing(connect()) as conn:
        sessions = db.report(conn, since=first.isoformat(), until=last.isoformat(),
                             project=project)
    out = [f"# Work report: {first.isoformat()} to {last.isoformat()}"
           + (f" ({project})" if project else ""), "", f"{len(sessions)} session(s).", ""]
    groups = {}
    for s in sessions:
        groups.setdefault((s["categories"] or ["other"])[0], []).append(s)
    for cat in [c for c in config.CATEGORIES if c in groups]:
        out += [f"## {cat}", ""]
        out += [history.render_md(s, heading="###") for s in groups[cat]]
    return PlainTextResponse("\n".join(out), media_type="text/markdown; charset=utf-8")


def status_page(request):
    from historylib import sweep
    with contextlib.closing(connect()) as conn:
        counts = queries.status_counts(conn)
        now = time.time()
        waiting = len(sweep.candidates(conn, now, backfill=True))
        due = len(sweep.candidates(conn, now, backfill=False))
        failed = queries.failed_sessions(conn)
        last = conn.execute("select max(summarized_at) from sessions").fetchone()[0]
        models = conn.execute("select model, count(*) n from sessions where model is not null "
                              "group by 1 order by 2 desc").fetchall()
    log_lines = []
    try:
        with open(config.log_path(), errors="replace") as f:
            log_lines = f.readlines()[-40:]
    except OSError:
        pass
    running = False
    try:
        import fcntl
        with open(config.lock_path(), "a") as lf:
            try:
                fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(lf, fcntl.LOCK_UN)
            except OSError:
                running = True
    except OSError:
        pass
    return page(request, "status.html", nav="status", counts=counts, waiting=waiting, due=due,
                failed=failed, last=timefmt.parse_iso(last), log_lines=[l.rstrip() for l in log_lines][::-1],
                running=running, models=models, db_path=config.db_path(),
                projects_root=config.projects_root())


async def not_found(request, exc):
    detail = getattr(exc, "detail", "") or "That page doesn't exist."
    code = getattr(exc, "status_code", 404)
    html = env.get_template("error.html").render(
        request=request, code=code, detail=detail, nav="", open_followups_total=None,
        data_url=DATA_PREFIX + "/", qs=lambda **kw: "?")
    return HTMLResponse(html, status_code=code)


# ---------------------------------------------------------------- Datasette

DATASETTE_METADATA = {
    "title": "History: raw data",
    "description_html": '<a href="/">Back to History</a>. Tables are read-only here.',
    "extra_css_urls": ["/static/datasette.css"],
    "databases": {"history": {"tables": {
        "sessions": {"fts_table": "sessions_fts", "fts_pk": "rowid", "sort_desc": "started_at",
                     "label_column": "title", "facets": ["status"]},
        "decisions": {"fts_table": "decisions_fts", "fts_pk": "id"},
        "followups": {"facets": ["status", "project"]},
        "session_projects": {"facets": ["project"]},
        "session_categories": {"facets": ["category"]},
        "sessions_fts": {"hidden": True}, "decisions_fts": {"hidden": True},
    }}},
}


def build_datasette(db_file):
    from datasette.app import Datasette
    return Datasette([str(db_file)], metadata=DATASETTE_METADATA,
                     settings={"base_url": DATA_PREFIX + "/"})


def create_app(with_datasette=True, allowed_hosts=None):
    ds = build_datasette(config.db_path()) if with_datasette else None

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if ds is not None:
            await ds.invoke_startup()
        yield

    routes = [
        Route("/", overview),
        Route("/sessions", sessions),
        Route("/sessions/{sid}", session),
        Route("/sessions/{sid}/raw", session_raw),
        Route("/projects", projects_page),
        Route("/projects/{name:path}", project_page),
        Route("/followups", followups_page),
        Route("/api/followups/{fid:int}", followup_api, methods=["POST"]),
        Route("/decisions", decisions_page),
        Route("/commits", commits_page),
        Route("/report", report_page),
        Route("/report.md", report_markdown),
        Route("/status", status_page),
        Route("/data", lambda r: RedirectResponse(DATA_PREFIX + "/")),
        Mount("/static", app=StaticFiles(directory=str(HERE / "static")), name="static"),
    ]
    middleware = [Middleware(TrustedHostMiddleware,
                             allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "[::1]"])]
    app = Starlette(routes=routes, middleware=middleware, lifespan=lifespan,
                    exception_handlers={404: not_found, HTTPException: not_found})
    if ds is None:
        return app
    ds_app = ds.app()

    async def dispatch(scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] in ("http", "websocket") and path.startswith(DATA_PREFIX + "/"):
            await ds_guard(scope, receive, send)
        else:
            await app(scope, receive, send)

    # Datasette gets the same host check as the app.
    ds_guard = TrustedHostMiddleware(ds_app, allowed_hosts=allowed_hosts or
                                     ["127.0.0.1", "localhost", "[::1]"])
    return dispatch


def serve(host="127.0.0.1", port=8001, allow_hosts=None):
    import uvicorn
    hosts = ["127.0.0.1", "localhost", "[::1]"] + list(allow_hosts or [])
    if host not in ("127.0.0.1", "localhost", "::1"):
        hosts.append(host)
    app = create_app(allowed_hosts=hosts)
    print(f"History is at http://{host if host != '0.0.0.0' else 'localhost'}:{port}/", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=False)
