"""approve_plan: the SECOND human-in-the-loop pause. Before any live Adzuna call is spent, show the user exactly what the
plan will cost and let them approve or cancel. Skipped when nothing would be spent (everything cached) or when the
plan is blocked anyway (fetch reports that). interrupt() re-runs this node from line 1 on resume, so everything above it
is a pure, call-free quote."""
from __future__ import annotations

from langgraph.types import interrupt

from scout.config import settings
from scout.nodes.fetch import get_client
from scout.preflight import quote_calls
from scout.state import ScoutState


def approve_plan(state: ScoutState) -> dict:
    if not settings.require_approval:
        return {}
    plan, client = state["plan"], get_client()
    q = quote_calls(client, plan.title_variants, plan.where, plan.country, plan.max_days_old, plan.target_n, plan.what_exclude)
    if q.verdict == "blocked" or q.live_max == 0:
        return {}
    answer = interrupt({
        "kind": "approve_plan", "plan": plan.model_dump(),
        "quote": {"verdict": q.verdict, "variants": q.variants, "cached_pages": q.cached_pages, "live_min": q.live_min,
                  "live_max": q.live_max, "run_calls_left": q.run_calls_left, "message": q.message},
        "budget": {"used": client.lifetime_used(), "total": settings.adzuna_call_budget},
    })
    if isinstance(answer, dict) and answer.get("approved") is True:
        return {"assumptions": [f"User approved up to {q.live_max} live Adzuna call(s) for this plan."]}
    return {"fatal": "Search cancelled before any live call was made."}