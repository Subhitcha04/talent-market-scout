"""Routers are PURE functions of state: no LLM, no I/O. That is what makes every routing decision unit-testable."""
from langgraph.graph import END

from scout.config import settings
from scout.state import ScoutState


def route_after_assess(state: ScoutState) -> str:
    if state.get("fatal"):
        return END
    if state.get("pending_questions"):
        return "ask_user"
    return "plan_search"


def route_after_fetch(state: ScoutState) -> str:
    return END if state.get("fatal") else "clean"


def enough_postings(state: ScoutState) -> str:
    """Decision 2: enough evidence to analyse? If not, broaden (bounded) or accept thin evidence and say so."""
    if len(state.get("postings", [])) >= settings.min_relevant_postings:
        return "enough"
    if state.get("attempt", 0) < settings.max_broaden_attempts:
        return "broaden"
    return "thin"


def route_after_approve(state: ScoutState) -> str:
    return END if state.get("fatal") else "fetch"