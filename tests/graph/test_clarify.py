import uuid

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from scout import llm
from scout.graph import build_graph, new_checkpointer
from scout.models import RawRequest

TABLE = {  # fake intake LLM: raw text -> what a good model would return
    "Data Analyst, Bangalore": RawRequest(role="Data Analyst", location="Bangalore"),
    "Engineer, Texas": RawRequest(role="Engineer", location="Texas"),
    "Engineer, Zorbville": RawRequest(role="Engineer", location="Zorbville"),
    "Data Analyst, London": RawRequest(role="Data Analyst", location="London"),
    "Data Scientist, Dubai": RawRequest(role="Data Scientist", location="Dubai"),
    "Data Analyst, Coimbator": RawRequest(role="Data Analyst", location="Coimbator"),
    "Data Analyst, Cambridge": RawRequest(role="Data Analyst", location="Cambridge"),
    "Data Analyst, Austen": RawRequest(role="Data Analyst", location="Austen"),
    "Nurse": RawRequest(role="Nurse", location=None),
    "Senior Data Analyst, Pune": RawRequest(role="Senior Data Analyst", location="Pune", seniority="Senior"),
    "Data Analyst, remote": RawRequest(role="Data Analyst", location="remote"),
}


@pytest.fixture
def calls():
    n = {"intake": 0}
    def fake(schema, system, user):
        n["intake"] += 1
        raw = user.removeprefix("<request>").removesuffix("</request>")
        return TABLE[raw]
    llm._override = fake
    yield n
    llm._override = None


def start(raw):
    g = build_graph(new_checkpointer())
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    return g, cfg, g.invoke({"raw_request": raw}, cfg)


def resume(g, cfg, answers):
    return g.invoke(Command(resume={"answers": answers}), cfg)


def test_clear_request_skips_the_pause(calls):
    g, cfg, out = start("Data Analyst, Bangalore")
    assert "__interrupt__" not in out and not out.get("qa_log")
    assert out["plan"].where == "bangalore" and out["plan"].country == "in" and out["plan"].title_variants == ["Data Analyst"]


def test_seniority_is_not_a_question_and_is_kept(calls):
    _, _, out = start("Senior Data Analyst, Pune")
    assert "__interrupt__" not in out and out["request"].seniority == "Senior" and out["request"].role == "Data Analyst"


def test_ambiguous_request_pauses_and_resumes_on_same_thread(calls):
    g, cfg, out = start("Engineer, Texas")
    qs = out["__interrupt__"][0].value["questions"]
    assert [q["id"] for q in qs] == ["role", "location"] and "Software" in qs[0]["options"] and "Statewide" in qs[1]["options"]
    assert g.get_state(cfg).next == ("ask_user",)                       # really paused at the right node
    out = resume(g, cfg, {"role": "Software", "location": "Austin"})
    assert "__interrupt__" not in out
    r = out["request"]
    assert (r.role, r.where, r.country, r.location_kind) == ("Software Engineer", "austin", "us", "city")
    assert [x.answer for x in out["qa_log"]] == ["Software", "Austin"]
    assert out["plan"].where == "austin" and out["clarify_rounds"] == 1
    assert calls["intake"] == 1                                         # resume did NOT re-run intake / LLM


def test_numbered_answer_and_statewide(calls):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": "3", "location": "Statewide"})
    assert out["request"].role == "Mechanical Engineer" and out["request"].where == "texas" and out["request"].scope_confirmed


def test_vague_answers_use_defaults_and_record_assumptions(calls):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": "idk", "location": "whatever"})
    assert "__interrupt__" not in out
    assert out["request"].role == "Software Engineer" and out["request"].scope_confirmed
    assert len(out["assumptions"]) == 2 and all(q.used_default for q in out["qa_log"])


def test_ambiguous_city_asks_country(calls):
    g, cfg, out = start("Data Analyst, Cambridge")                      # comparable cities in GB/CA/US/NZ -> must ask
    q = out["__interrupt__"][0].value["questions"][0]
    assert q["id"] == "country" and "United Kingdom" in q["options"] and "Canada" in q["options"]
    out = resume(g, cfg, {"country": "Canada"})
    assert out["plan"].country == "ca" and out["plan"].where == "cambridge"


def test_dominant_city_is_assumed_not_asked(calls):
    _, _, out = start("Data Analyst, London")                           # 21x bigger than London, Canada: no question
    assert "__interrupt__" not in out and out["plan"].country == "gb"
    assert any("assumed London" in a for a in out["assumptions"])


def test_typo_in_city_is_autocorrected_with_assumption(calls):
    _, _, out = start("Data Analyst, Coimbator")
    assert "__interrupt__" not in out and out["plan"].country == "in"
    assert any("Coimbatore" in a for a in out["assumptions"])


def test_close_typo_offers_did_you_mean_instead_of_guessing(calls):
    g, cfg, out = start("Data Analyst, Austen")
    q = out["__interrupt__"][0].value["questions"][0]
    assert q["id"] == "location" and any(o.startswith("Austin") for o in q["options"])
    out = resume(g, cfg, {"location": "1"})
    assert out["plan"].where == "austin" and out["plan"].country == "us"


def test_unknown_city_vague_answer_reasks_once_then_stops_clearly(calls):
    g, cfg, out = start("Engineer, Zorbville")
    out = resume(g, cfg, {"role": "Data", "country": "idk"})            # country has no default
    assert out["__interrupt__"][0].value["round"] == 2                  # asked again
    assert [q["id"] for q in out["__interrupt__"][0].value["questions"]] == ["country"]
    out = resume(g, cfg, {"country": "not sure"})
    assert "__interrupt__" not in out and "where the role is located" in out["fatal"] and "plan" not in out


def test_unsupported_market_stops_before_any_pause(calls):
    _, _, out = start("Data Scientist, Dubai")
    assert "__interrupt__" not in out and "not a market Adzuna covers" in out["fatal"]


def test_missing_location_is_asked(calls):
    g, cfg, out = start("Nurse")
    assert out["__interrupt__"][0].value["questions"][0]["id"] == "location"
    out = resume(g, cfg, {"location": "Houston"})
    assert out["plan"].where == "houston" and out["plan"].country == "us"


def test_remote_is_a_work_mode_not_a_location(calls):
    g, cfg, out = start("Data Analyst, remote")
    assert out["request"].work_mode == "remote"
    assert out["__interrupt__"][0].value["questions"][0]["id"] == "location"   # still needs a country


def test_llm_failure_falls_back_to_rule_parser():
    def boom(*a): raise RuntimeError("quota")
    llm._override = boom
    try:
        _, _, out = start("Data Analyst, Bangalore")
    finally:
        llm._override = None
    assert out["plan"].where == "bangalore" and "rule-based parser" in out["warnings"][0]


def test_all_means_statewide_and_is_not_logged_as_an_assumption(calls):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": "1", "location": "all"})
    assert out["request"].scope_confirmed and not out.get("assumptions") and not out["qa_log"][1].used_default


def test_checkpoint_roundtrip_emits_no_msgpack_warning(calls, recwarn, capfd):
    g, cfg, out = start("Engineer, Texas")
    resume(g, cfg, {"role": "1", "location": "1"})
    assert "unregistered type" not in capfd.readouterr().err


@pytest.mark.parametrize("typed,expected", [("software", "Software Engineer"), ("SOFTWARE", "Software Engineer"),
                                            ("sw", "Software Engineer"), ("mech", "Mechanical Engineer"),
                                            ("softwre", "Software Engineer"), ("Aerospace", "Aerospace Engineer")])
def test_role_answers_are_normalised(calls, typed, expected):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": typed, "location": "1"})
    assert out["request"].role == expected and not out.get("assumptions")


@pytest.mark.parametrize("typed", ["everything", "statwide", "all of it", "ALL"])
def test_statewide_phrasings(calls, typed):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": "1", "location": typed})
    r = out["request"]
    assert r.where == "texas" and r.location_kind == "state" and r.scope_confirmed and not out.get("assumptions")


@pytest.mark.parametrize("junk", ["x", "???", "12345 abc", "a" * 60])
def test_garbage_never_reaches_the_search(calls, junk):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": junk, "location": junk})
    r = out["request"]
    assert r.role == "Software Engineer" and r.where == "texas"          # fell back to documented defaults
    assert len(out["assumptions"]) == 2 and "Could not use the answer" in out["assumptions"][0]


def test_real_city_inside_state_is_accepted(calls):
    g, cfg, out = start("Engineer, Texas")
    out = resume(g, cfg, {"role": "1", "location": "lubbock"})
    assert out["request"].where == "lubbock" and out["request"].country == "us" and out["request"].location_kind == "city"