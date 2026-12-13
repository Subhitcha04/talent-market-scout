"""broaden: widen the search ONE rung at a time (max settings.max_broaden_attempts), logging each change.

Ladder is ordered by how little it distorts the answer: a longer window first, then wider title wording. A rung that
the call budget cannot pay for is skipped with a warning instead of failing the run."""
from __future__ import annotations

from scout.config import settings
from scout.models import SearchPlan
from scout.nodes.clean import core
from scout.nodes.fetch import get_client
from scout.preflight import quote_calls
from scout.state import ScoutState

LONGER_WINDOW = 90


def head_noun_variants(variants: list[str]) -> list[str]:
    """Wider wording without leaving the role: 'Data Analyst' also matches 'Business Data Analyst' ads that use
    'analytics'; we add the plain two-word core and a seniority-free form. No LLM: deterministic and free."""
    out = list(variants)
    for v in variants:
        c = " ".join(core(v))
        if c and c not in [x.lower() for x in out]:
            out.append(c)
        if len(core(v)) >= 2:
            tail = " ".join(core(v)[-1:])           # e.g. 'analyst' alone is too wide: only used when sparse
            if tail and tail not in [x.lower() for x in out] and len(core(v)) == 2 and tail in ("analyst", "engineer", "developer", "scientist"):
                out.append(" ".join(core(v)))
    return out


def ladder(plan: SearchPlan, attempt: int) -> tuple[SearchPlan, str] | None:
    if attempt == 0 and plan.max_days_old < LONGER_WINDOW:
        return plan.model_copy(update={"max_days_old": LONGER_WINDOW}), \
            f"Widened the posting window from {plan.max_days_old} to {LONGER_WINDOW} days."
    v2 = head_noun_variants(plan.title_variants)
    if v2 != plan.title_variants:
        return plan.model_copy(update={"title_variants": v2}), \
            f"Added wording variants: {', '.join(x for x in v2 if x not in plan.title_variants)}."
    if plan.max_days_old < 180:
        return plan.model_copy(update={"max_days_old": 180}), f"Widened the posting window to 180 days."
    return None


def broaden(state: ScoutState) -> dict:
    attempt, plan = state.get("attempt", 0), state["plan"]
    step = ladder(plan, attempt)
    if step is None:
        return {"attempt": attempt + 1, "broaden_log": ["No further way to broaden this search."]}
    new_plan, why = step
    q = quote_calls(get_client(), new_plan.title_variants, new_plan.where, new_plan.country,
                    new_plan.max_days_old, new_plan.target_n, new_plan.what_exclude)
    if q.verdict == "blocked":
        return {"attempt": settings.max_broaden_attempts,        # no budget: stop trying, report thin evidence
                "broaden_log": [f"Could not broaden ({why}) - {q.message}"]}
    return {"plan": new_plan, "attempt": attempt + 1, "broaden_log": [f"Broadened (attempt {attempt + 1}): {why}"]}