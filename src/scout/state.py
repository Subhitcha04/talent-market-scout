"""Typed graph state. Rule: every field has exactly ONE writer node, so you can explain it field by field."""
from __future__ import annotations

from operator import add
from typing import Annotated, Any, TypedDict

from scout.brief.schema import MarketBrief
from scout.models import QA, HiringRequest, Issue, MarketStats, Posting, Question, SearchPlan

RESET = "__RESET__"


def merge_by_id(current: dict[str, Posting] | None, new: dict[str, Posting] | None) -> dict[str, Posting]:
    """Dict union: duplicate postings across queries/retries collapse by id; broadening ADDS to the pool."""
    out = dict(current or {})
    out.update(new or {})
    return out


def add_or_reset(current: list[Any] | None, new: list[Any] | None) -> list[Any]:
    """Append, except [RESET] clears. Plain operator.add would keep stale batch results if analysis re-ran."""
    if new == [RESET]:
        return []
    return list(current or []) + list(new or [])


def merge_dict(current: dict | None, new: dict | None) -> dict:
    out = dict(current or {})
    out.update(new or {})
    return out


class ScoutState(TypedDict, total=False):
    # --- input & clarification (writers: intake, assess_request, ask_user) ---
    raw_request: str                              # the user's text; never mutated
    user_id: str
    request: HiringRequest                        # parsed typed request
    issues: list[Issue]                           # why we are asking (overwritten each assess)
    pending_questions: list[Question]             # 1-3 questions for the next interrupt; [] = clear
    qa_log: Annotated[list[QA], add]              # every Q+A, append-only -> run notes
    clarify_rounds: int                           # cap = settings.max_clarify_rounds
    assumptions: Annotated[list[str], add]        # every default we chose, append-only -> run notes
    fatal: str                                    # set when we cannot continue; routes to END with a clear message
    # --- planning & fetching (writers: plan_search, fetch/clean nodes; added next) ---
    plan: SearchPlan
    attempt: int                                  # broaden attempts used (writer: broaden)
    raw_postings: Annotated[dict[str, Posting], merge_by_id]   # writer: fetch (union across queries/attempts)
    market_counts: Annotated[dict[str, int], merge_dict]       # query key -> Adzuna's total market count (demand signal)
    fetch_log: Annotated[list[str], add]          # one line per search: cached/live, count, kept
    postings: list[Posting]                       # cleaned, deduped, relevant (writer: clean ONLY; recomputed from raw)
    clean_stats: dict                             # raw / duplicates / irrelevant / kept, with reasons
    brief: MarketBrief                            # writer: brief
    stats: MarketStats                            # writer: analyze
    broaden_log: Annotated[list[str], add]        # what we widened and why -> run notes
    warnings: Annotated[list[str], add]