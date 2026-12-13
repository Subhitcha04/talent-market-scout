"""FastAPI app: runs the SAME graph as the CLI, streams progress over SSE, and persists every run in SQLite.

Design: the checkpointer is the source of truth. `snapshot()` rebuilds a run's status (running / waiting / done) from the
saved graph state, so a page reload, a second tab or a server restart all show the right thing. The in-memory event list
exists only to stream live progress.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from langgraph.types import Command
from pydantic import BaseModel, Field

from scout.brief.render import to_markdown
from scout.config import ROOT, settings
from scout.graph import build_graph, new_sqlite_checkpointer
from scout.nodes.fetch import get_client

STATIC = Path(__file__).parent / "static"
STAGES = [("understand", "Understand the request"), ("clarify", "Clarify what is unclear"), ("plan", "Plan the search"),
          ("approve", "Approve live calls"), ("search", "Search live postings"), ("clean", "Clean and de-duplicate"),
          ("analyse", "Analyse pay and skills"), ("brief", "Write the brief")]
NODE_STAGE = {"intake": "understand", "assess_request": "clarify", "ask_user": "clarify", "plan_search": "plan",
              "approve_plan": "approve", "fetch": "search", "broaden": "search", "clean": "clean", "analyze": "analyse",
              "brief": "brief"}


def dump(x):
    return x.model_dump(mode="json") if hasattr(x, "model_dump") else x


def summarize(node: str, upd: dict | None) -> dict:
    """One plain-language line per finished step, for the live timeline."""
    u = upd or {}
    detail = ""
    if node == "intake" and u.get("request"):
        r = u["request"]
        detail = f"Read as {r.role or 'an unspecified role'} in {(r.where or 'an unspecified place').title()}."
    elif node == "assess_request":
        qs = u.get("pending_questions") or []
        detail = f"{len(qs)} question(s) need an answer." if qs else "The request is clear."
    elif node == "ask_user":
        detail = "Answers received."
    elif node == "plan_search" and u.get("plan"):
        p = u["plan"]
        detail = f"Searching {', '.join(p.title_variants)} in {p.where.title()} over {p.max_days_old} days."
    elif node == "approve_plan":
        detail = (u["fatal"] if u.get("fatal") else "Calls approved." if u.get("assumptions")
                  else "No live calls needed: everything was cached.")
    elif node == "fetch":
        lines = [x for x in u.get("fetch_log", []) if " p" in x and "Quote" not in x]
        live = sum(1 for x in lines if "LIVE" in x)
        detail = f"{len(lines)} page(s) read, {live} live and {len(lines) - live} from cache."
    elif node == "clean" and u.get("clean_stats"):
        c = u["clean_stats"]
        detail = f"{c['raw']} downloaded, {c['duplicates']} duplicates and {c['irrelevant']} unrelated removed, {c['kept']} kept."
    elif node == "broaden":
        detail = (u.get("broaden_log") or ["Widened the search."])[-1]
    elif node == "analyze" and u.get("stats"):
        detail = f"Statistics computed from {u['stats'].n_postings} postings."
    elif node == "brief":
        detail = "Brief ready."
    return {"node": node, "stage": NODE_STAGE.get(node, node), "detail": detail}


class Run:
    def __init__(self, rid: str):
        self.id, self.events, self.status, self.error = rid, [], "running", None
        self.cond = threading.Condition()

    def push(self, kind: str, data: dict) -> None:
        with self.cond:
            self.events.append({"i": len(self.events), "kind": kind, "data": data, "t": time.time()})
            self.cond.notify_all()

    def set_status(self, s: str) -> None:
        with self.cond:
            self.status = s
            self.cond.notify_all()


class StartBody(BaseModel):
    request: str = Field(min_length=2, max_length=300)


class ResumeBody(BaseModel):
    answers: dict[str, str] | None = None       # clarification answers
    approved: bool | None = None                # plan approval


def create_app(db_path: str | None = None, graph=None) -> FastAPI:
    settings.require_approval = True            # the UI always asks before spending live calls
    db = db_path or str(ROOT / ".cache" / "scout_runs.sqlite")
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    g = graph or build_graph(new_sqlite_checkpointer(db))
    runs: dict[str, Run] = {}
    app = FastAPI(title="Talent Market Scout")

    def cfg(rid: str) -> dict:
        return {"configurable": {"thread_id": rid}}

    def get_run(rid: str) -> Run:
        if rid not in runs:                      # server restarted: the SQLite state still knows this run
            if not g.get_state(cfg(rid)).values:
                raise HTTPException(404, "Unknown run.")
            runs[rid] = Run(rid)
            runs[rid].status = "idle"
        return runs[rid]

    def drive(run: Run, inp) -> None:
        try:
            for chunk in g.stream(inp, cfg(run.id), stream_mode="updates"):
                for node, upd in chunk.items():
                    if node == "__interrupt__":
                        run.push("interrupt", dump(upd[0].value))
                    else:
                        run.push("step", summarize(node, upd))
            run.push("snapshot", snapshot(run.id))
            run.set_status("idle")
        except Exception as e:                   # surface, never swallow: the UI shows what failed
            run.error = f"{type(e).__name__}: {e}"
            run.push("error", {"message": run.error})
            run.set_status("error")

    def start_thread(run: Run, inp) -> None:
        run.set_status("running")
        threading.Thread(target=drive, args=(run, inp), daemon=True).start()

    def snapshot(rid: str) -> dict:
        st = g.get_state(cfg(rid))
        v, interrupt = st.values or {}, None
        for t in st.tasks:
            if t.interrupts:
                interrupt = dump(t.interrupts[0].value)
        client = get_client()
        done_stages = [s for s, key in (("understand", "request"), ("plan", "plan"), ("search", "raw_postings"),
                                        ("clean", "postings"), ("analyse", "stats"), ("brief", "brief")) if v.get(key)]
        status = ("error" if runs.get(rid) and runs[rid].error else "waiting" if interrupt else
                  "done" if v.get("brief") or v.get("fatal") else "running")
        return {"id": rid, "status": status, "interrupt": interrupt, "raw_request": v.get("raw_request"),
                "request": dump(v.get("request")), "plan": dump(v.get("plan")), "fatal": v.get("fatal"),
                "stats": dump(v.get("stats")), "brief": dump(v.get("brief")), "done_stages": done_stages,
                "clean_stats": v.get("clean_stats"), "warnings": v.get("warnings", []),
                "markdown": to_markdown(v["brief"]) if v.get("brief") else None,
                "budget": {"used": client.lifetime_used(), "total": settings.adzuna_call_budget,
                           "this_run": client.live_calls_this_run}}

    @app.get("/api/stages")
    def stages():
        return [{"id": i, "label": label} for i, label in STAGES]

    @app.get("/api/budget")
    def budget():
        c = get_client()
        return {"used": c.lifetime_used(), "total": settings.adzuna_call_budget, "per_run": c.calls_per_run,
                "offline": bool(c.offline)}

    @app.post("/api/runs")
    def create_run(body: StartBody):
        rid = uuid.uuid4().hex[:12]
        run = runs[rid] = Run(rid)
        get_client().live_calls_this_run = 0     # the client outlives a request: reset the per-run cap per search
        start_thread(run, {"raw_request": body.request.strip()})
        return {"id": rid}

    @app.post("/api/runs/{rid}/resume")
    def resume(rid: str, body: ResumeBody):
        run = get_run(rid)
        if run.status == "running":
            raise HTTPException(409, "This run is still working.")
        snap = snapshot(rid)
        if snap["status"] != "waiting":
            raise HTTPException(409, "This run is not waiting for an answer.")
        kind = (snap["interrupt"] or {}).get("kind")
        if kind == "approve_plan":
            payload = {"approved": body.approved is True}
        else:
            payload = {"answers": body.answers or {}}
        start_thread(run, Command(resume=payload))
        return {"ok": True}

    @app.get("/api/runs/{rid}")
    def get_snapshot(rid: str):
        get_run(rid)
        return snapshot(rid)

    @app.get("/api/runs/{rid}/events")
    def events(rid: str, after: int = -1):
        run = get_run(rid)

        def gen():
            i = after + 1
            while True:
                with run.cond:
                    while i >= len(run.events) and run.status == "running":
                        run.cond.wait(timeout=15)
                        if i >= len(run.events) and run.status == "running":
                            yield ": keep-alive\n\n"
                    batch, status = run.events[i:], run.status
                for ev in batch:
                    yield f"id: {ev['i']}\nevent: {ev['kind']}\ndata: {json.dumps(ev['data'], default=str)}\n\n"
                    i = ev["i"] + 1
                if status != "running" and i >= len(run.events):
                    yield "event: end\ndata: {}\n\n"
                    return

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/runs/{rid}/brief.md")
    def brief_md(rid: str):
        s = snapshot(get_run(rid) and rid)
        if not s["markdown"]:
            raise HTTPException(404, "No brief yet.")
        return StreamingResponse(iter([s["markdown"]]), media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="brief-{rid}.md"'})

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app