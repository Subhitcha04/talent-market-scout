"""Offline end-to-end tests of fetch -> clean -> (broaden) using a fake Adzuna HTTP layer. Zero real calls."""
import uuid

import httpx
import pytest
from langgraph.types import Command

from scout import llm
from scout.config import settings
from scout.graph import build_graph, new_checkpointer
from scout.models import RawRequest
from scout.nodes import fetch as fetch_node
from scout.nodes.clean import dedupe, relevant
from scout.tools import adzuna
from scout.tools.adzuna import AdzunaClient


def job(i, title="Data Analyst", company=None, loc="Bengaluru, Karnataka", sal=None):
    return {"id": str(i), "title": title, "company": {"display_name": company or f"Co{i}"},
            "location": {"display_name": loc, "area": ["India", "Karnataka", "Bengaluru"]}, "created": "2026-12-01T00:00:00Z",
            "description": "...", "salary_min": sal, "salary_max": sal, "salary_is_predicted": "0",
            "redirect_url": f"https://x/{i}", "category": {"label": "IT Jobs"}}


class FakeAdzuna:
    """total market matches, with `good` real titles first then noise titles; records every request."""
    def __init__(self, total=120, good=100):
        self.total, self.good, self.requests = total, good, []

    def __call__(self, request: httpx.Request):
        page = int(request.url.path.rsplit("/", 1)[1])
        self.requests.append((page, dict(request.url.params)))
        lo, hi = (page - 1) * 50, min(page * 50, self.total)
        rows = [job(i, "Data Analyst" if i < self.good else "Data Entry Operator") for i in range(lo, hi)]
        return httpx.Response(200, json={"count": self.total, "results": rows})


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "adzuna_app_id", "id")
    monkeypatch.setattr(settings, "adzuna_app_key", "key")
    monkeypatch.setattr(settings, "adzuna_call_budget", 25)
    monkeypatch.setattr(adzuna.time, "sleep", lambda s: None)
    fake = FakeAdzuna()
    def install(f=None, **kw):
        f = f or fake
        client = AdzunaClient(cache_dir=tmp_path, calls_per_run=kw.pop("calls_per_run", 5), min_interval_s=0,
                              transport=httpx.MockTransport(f), **kw)
        monkeypatch.setattr(fetch_node, "_client", client)
        return client, f
    monkeypatch.setattr(llm, "_override", lambda schema, s, u: RawRequest(role="Data Analyst", location="Bangalore"))
    return install


def run(raw="Data Analyst, Bangalore"):
    g = build_graph(new_checkpointer())
    return g.invoke({"raw_request": raw}, {"configurable": {"thread_id": str(uuid.uuid4())}})


def test_fetch_stops_when_market_is_small_and_uses_exact_pages(api):
    client, f = api(FakeAdzuna(total=120, good=100))
    out = run()
    assert [p for p, _ in f.requests] == [1, 2, 3]                 # ceil(120/50) pages, not more
    assert client.live_calls_this_run == 3
    assert out["clean_stats"]["raw"] == 120 and out["clean_stats"]["irrelevant"] == 20
    assert len(out["postings"]) == 100 and out["market_counts"]["data analyst"] == 120
    assert "broaden_log" not in out or not out["broaden_log"]


def test_small_market_needs_one_page(api):
    client, f = api(FakeAdzuna(total=45, good=45))
    run()
    assert [p for p, _ in f.requests] == [1] and client.live_calls_this_run == 1


def test_second_run_is_free_from_cache(api):
    client, f = api(FakeAdzuna(total=120, good=100))
    run()
    n = len(f.requests)
    client2, _ = api(f)                      # fresh client, same disk cache
    out = run()
    assert len(f.requests) == n and client2.live_calls_this_run == 0 and len(out["postings"]) == 100


def test_thin_results_broaden_at_most_twice_and_record_it(api):
    client, f = api(FakeAdzuna(total=30, good=10))
    out = run()
    assert out["attempt"] == 2 and len(out["broaden_log"]) == 2
    assert out["broaden_log"][0].startswith("Broadened (attempt 1): Widened the posting window")
    assert len(out["postings"]) == 10                                    # thin evidence is reported, not hidden
    assert client.live_calls_this_run <= 5


def test_budget_exhaustion_degrades_gracefully(api):
    client, f = api(FakeAdzuna(total=500, good=500), calls_per_run=2)
    out = run()
    assert client.live_calls_this_run <= 2 and out.get("postings")       # partial data, no crash
    assert not out.get("fatal") or "live call" in out["fatal"]


def test_zero_budget_is_a_clear_stop_not_a_traceback(api):
    api(FakeAdzuna(), calls_per_run=0)
    out = run()
    assert "live call" in out["fatal"] and not out.get("postings")


def test_dedupe_layers():
    from scout.models import Posting
    ps = [Posting.from_adzuna(job(1)), Posting.from_adzuna(job(1)),                                   # same id
          Posting.from_adzuna(job(2, company="Acme Pvt Ltd")), Posting.from_adzuna(job(3, company="ACME Private Limited")),  # repost
          Posting.from_adzuna(job(4, "Data Analyst II", company="Acme Pvt Ltd")),                     # near-dupe title
          Posting.from_adzuna(job(5, "Data Analyst", company="Other"))]
    kept, why = dedupe(ps)
    assert [p.id for p in kept] == ["1", "2", "5"] or len(kept) == 3
    assert sum(why.values()) == 3


@pytest.mark.parametrize("title,ok", [
    ("Senior Data Analyst", True), ("Data Analytics Engineer", False), ("Data Entry Operator", False),
    ("Business Analyst", False), ("Analyst - Data", True), ("Data Analyst Intern", True),
    ("Junior Data Analysts (m/f/d)", True)])
def test_relevance_gate(title, ok):
    assert relevant(title, ["Data Analyst"]) is ok


def test_dry_run_quotes_and_makes_zero_calls(api, monkeypatch):
    client, f = api(FakeAdzuna())
    monkeypatch.setattr(settings, "dry_run", True)
    out = run()
    assert out["fatal"].startswith("DRY RUN") and "live call" in out["fatal"] and f.requests == []


def test_end_to_end_produces_traceable_stats(api):
    client, f = api(FakeAdzuna(total=120, good=100))
    out = run()
    s = out["stats"]
    assert s.n_postings == 100 and s.market_count == 120 and s.volume_confidence == "High"
    assert s.salary.median is None and "no salary figure" in s.salary.note        # fake ads carry no pay: honest, not invented
    assert s.n_raw == 120 and s.n_irrelevant == 20 and s.outlook.label in ("Favourable", "Competitive", "Hard to fill")


def test_end_to_end_brief_is_complete_and_honest(api):
    api(FakeAdzuna(total=120, good=100))
    out = run()
    b = out["brief"]
    assert b.run_notes.writer == "template" and b.hiring_outlook.label == out["stats"].outlook.label
    assert b.run_notes.live_calls_used == 3 and b.recommendations[0].title == "Data Analyst"
    assert "Not enough disclosed salaries" in b.recommendations[0].salary_band
    assert {i.topic for i in b.insights} >= {"demand", "compensation", "skills"}
    from scout.brief.render import to_markdown
    md = to_markdown(b)
    assert "## Hiring outlook" in md and "Run notes" in md


def test_sample_and_concentration_caveats(api):
    api(FakeAdzuna(total=4000, good=4000))
    out = run()
    notes = " ".join(out["stats"].caveats)
    assert "top 150 of 4000" in notes and "not the whole market" in notes