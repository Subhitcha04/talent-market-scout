"""plan_search: a model with the search_jobs tool BOUND proposes the search call; Python clamps it.

Division of labour: the model decides HOW to phrase the search (which senses of the title to exclude, e.g. a
'data analyst' search should drop 'intern' ads only if the request is senior). Python decides what is ALLOWED:
the title must still mean the requested role, location/country/window come from the resolved request, and the
result is quoted and shown to the user (approve_plan) before any live call. If the model gives nothing usable,
or we are offline, the plan is deterministic.
"""
from __future__ import annotations

import re

from scout import llm
from scout.config import settings
from scout.models import SearchPlan
from scout.preflight import canonical_title
from scout.state import ScoutState

SYSTEM = (
    "You plan one job-postings search. Call the search_jobs tool exactly once with the best arguments. "
    "Use the requested role as `what` (you may only fix capitalisation or word order). Use `what_exclude` only for "
    "1-3 single words that would pull in clearly different jobs (for example 'intern' for a senior request); "
    "leave it out if unsure. Do not change where, country or max_days_old."
)


def clamp_exclude(raw, role: str) -> str | None:
    """Model-proposed exclusions: 1-3 plain words, never a word of the role itself, else dropped."""
    if not isinstance(raw, str):
        return None
    role_words = set(re.findall(r"[a-z0-9+#.]+", role.lower()))
    words = [w for w in re.findall(r"[a-z][a-z0-9+#.]{1,19}", raw.lower()) if w not in role_words]
    return " ".join(dict.fromkeys(words[:3])) or None


def plan_search(state: ScoutState) -> dict:
    req = state["request"]
    title = f"{req.seniority + ' ' if req.seniority else ''}{req.role}".strip()
    plan = SearchPlan(title_variants=[title], where=req.where or "", country=req.country or "in")
    if settings.adzuna_offline:                     # cached regeneration must be deterministic: same keys, 0 calls
        return {"plan": plan}

    from scout.nodes.fetch import get_client
    from scout.tools.search_tool import make_search_tool
    tool = make_search_tool(get_client())
    user = (f"Role: {title}\nWhere: {plan.where or 'whole country'} ({plan.country})\n"
            f"Window: last {plan.max_days_old} days\nWork mode: {req.work_mode or 'any'}")
    call = llm.tool_call([tool], SYSTEM, user)
    note = "Search call chosen by a tool-bound model, then clamped by code."
    if not call or call.get("name") != "search_jobs" or not isinstance(call.get("args"), dict):
        return {"plan": plan}                       # silent: the plan is still valid, just not model-shaped
    args = call["args"]
    what = args.get("what")
    if isinstance(what, str) and canonical_title(what) == canonical_title(title):
        plan.title_variants = [what.strip()]        # same role, maybe nicer wording
    plan.what_exclude = clamp_exclude(args.get("what_exclude"), title)
    if plan.what_exclude:
        note += f" Excluding: {plan.what_exclude}."
    return {"plan": plan, "assumptions": [note]}