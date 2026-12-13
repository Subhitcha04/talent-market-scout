"""The planner model has search_jobs bound; code clamps whatever it asks for."""
from scout import llm
from scout.models import HiringRequest
from scout.nodes.plan import clamp_exclude, plan_search


def _state():
    return {"request": HiringRequest(role="Data Analyst", where="Bengaluru", country="in")}


def test_model_tool_call_is_used_but_clamped(monkeypatch):
    monkeypatch.setattr(llm, "_tool_override", lambda s, u: {"name": "search_jobs", "args": {
        "what": "data analyst", "where": "Mumbai", "country": "us", "max_days_old": 999,
        "what_exclude": "Intern, trainee, analyst, volunteer, extra"}})
    out = plan_search(_state())
    plan = out["plan"]
    assert plan.where == "Bengaluru" and plan.country == "in" and plan.max_days_old == 30   # model cannot move these
    assert plan.what_exclude == "intern trainee volunteer"        # 'analyst' is the role itself; max 3 words
    assert "tool-bound model" in out["assumptions"][0]


def test_title_that_changes_meaning_is_rejected(monkeypatch):
    monkeypatch.setattr(llm, "_tool_override", lambda s, u: {"name": "search_jobs", "args": {"what": "Plumber"}})
    assert plan_search(_state())["plan"].title_variants == ["Data Analyst"]


def test_no_tool_call_falls_back_to_deterministic_plan(monkeypatch):
    monkeypatch.setattr(llm, "_tool_override", lambda s, u: None)
    out = plan_search(_state())
    assert out["plan"].title_variants == ["Data Analyst"] and out["plan"].what_exclude is None
    assert "assumptions" not in out


def test_garbage_exclude_is_dropped():
    assert clamp_exclude(42, "x") is None and clamp_exclude("!!! 12", "x") is None