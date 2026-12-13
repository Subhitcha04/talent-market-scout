import json
from pathlib import Path

import httpx
import pytest

from scout.config import settings
from scout.tools import adzuna
from scout.tools.adzuna import AdzunaClient, AdzunaError, AuthError, BudgetExhausted

FIX = json.loads((Path(__file__).parents[1] / "fixtures" / "adzuna_page1.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "adzuna_app_id", "id")
    monkeypatch.setattr(settings, "adzuna_app_key", "key")
    monkeypatch.setattr(settings, "adzuna_call_budget", 25)
    monkeypatch.setattr(adzuna.time, "sleep", lambda s: None)      # never really wait in tests


def make(tmp_path, handler, **kw):
    kw.setdefault("calls_per_run", 5)
    return AdzunaClient(cache_dir=tmp_path, min_interval_s=0, transport=httpx.MockTransport(handler), **kw)


def ok(request):
    ok.calls += 1
    return httpx.Response(200, json=FIX)


def test_parse_skips_bad_record_and_flags_predicted(tmp_path):
    ok.calls = 0
    page = make(tmp_path, ok).search("Data Analyst", "Bangalore", "in")
    assert page.count == 1240 and len(page.postings) == 3 and page.skipped == 1
    assert page.postings[0].title == "Senior Data Analyst"          # <strong> stripped
    assert page.postings[0].salary_is_predicted is False
    assert page.postings[1].salary_is_predicted is True             # "1" string -> True
    assert page.postings[2].company == "Unknown"                    # missing company tolerated


def test_second_identical_search_is_a_free_cache_hit(tmp_path):
    ok.calls = 0
    c = make(tmp_path, ok)
    c.search("Data Analyst", "Bangalore", "in")
    again = c.search("  data analyst ", "BANGALORE", "in")          # normalisation: same key
    assert ok.calls == 1 and again.from_cache and c.live_calls_this_run == 1


def test_cache_survives_new_client_and_offline_mode(tmp_path):
    ok.calls = 0
    make(tmp_path, ok).search("Data Analyst", "Bangalore", "in")
    off = make(tmp_path, ok, offline=True)
    assert off.search("Data Analyst", "Bangalore", "in").from_cache
    with pytest.raises(BudgetExhausted):                            # uncached + offline = refuse, zero calls
        off.search("Nurse", "Houston", "us")
    assert ok.calls == 1


def test_per_run_budget_stops_at_cap(tmp_path):
    ok.calls = 0
    c = make(tmp_path, ok, calls_per_run=2)
    c.search("role a", "x", "in"); c.search("role b", "x", "in")
    with pytest.raises(BudgetExhausted):
        c.search("role c", "x", "in")
    assert ok.calls == 2


def test_lifetime_budget_persists_across_clients(tmp_path, monkeypatch):
    ok.calls = 0
    monkeypatch.setattr(settings, "adzuna_call_budget", 3)
    make(tmp_path, ok).search("role a", "x", "in"); make(tmp_path, ok).search("role b", "x", "in")
    c3 = make(tmp_path, ok); c3.search("role c", "x", "in")
    with pytest.raises(BudgetExhausted):
        make(tmp_path, ok).search("role d", "x", "in")                   # 4th ever, across 4 clients
    assert make(tmp_path, ok).lifetime_used() == 3


def test_retries_spend_budget_and_recover(tmp_path):
    seq = iter([httpx.Response(429), httpx.Response(503), httpx.Response(200, json=FIX)])
    c = make(tmp_path, lambda r: next(seq))
    assert c.search("role a", "x", "in").count == 1240
    assert c.live_calls_this_run == 3                               # 2 failures + 1 success all counted


def test_retries_cannot_exceed_run_budget(tmp_path):
    c = make(tmp_path, lambda r: httpx.Response(429), calls_per_run=2)
    with pytest.raises(BudgetExhausted):                            # retries stop when budget stops
        c.search("role a", "x", "in")
    assert c.live_calls_this_run == 2


def test_auth_error_fails_fast_without_retry(tmp_path):
    c = make(tmp_path, lambda r: httpx.Response(401))
    with pytest.raises(AuthError):
        c.search("role a", "x", "in")
    assert c.live_calls_this_run == 1


def test_circuit_breaker_opens(tmp_path):
    c = make(tmp_path, lambda r: httpx.Response(500), calls_per_run=50)
    for q in ("role a", "role b", "role c"):
        with pytest.raises(AdzunaError):
            c.search(q, "x", "in")
    with pytest.raises(AdzunaError, match="Circuit open"):
        c.search("role d", "x", "in")


def test_missing_keys_give_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "adzuna_app_key", "")
    with pytest.raises(AuthError, match=".env"):
        make(tmp_path, ok).search("role a", "x", "in")


def test_secrets_never_written_to_cache(tmp_path):
    ok.calls = 0
    make(tmp_path, ok).search("role a", "x", "in")
    assert not any("app_key" in f.read_text(encoding="utf-8") for f in tmp_path.glob("*.json"))


def test_400_error_shows_body_and_does_not_retry(tmp_path):
    c = make(tmp_path, lambda r: httpx.Response(400, text="bad where"))
    with pytest.raises(AdzunaError, match="400.*bad where"):
        c.search("role a", "x", "in")
    assert c.live_calls_this_run == 1


def test_real_adzuna_record_parses(tmp_path):
    real = json.loads((Path(__file__).parents[1] / "fixtures" / "adzuna_real_record.json").read_text(encoding="utf-8"))
    c = make(tmp_path, lambda r: httpx.Response(200, json=real))
    p = c.search("data analyst", "bangalore", "in").postings[0]
    assert (p.id, p.company, p.salary_min, p.salary_max) == ("5955041425", "Rentomojo", 800000, 1000000)
    assert p.salary_is_predicted is False and p.area[-1] == "Bangalore" and p.category == "IT Jobs"
    assert p.created.year == 2026 and p.description.endswith("\u2026")        # truncated snippet preserved


def test_sort_by_not_sent_by_default(tmp_path):
    seen = {}
    def h(r):
        seen.update(dict(r.url.params)); return httpx.Response(200, json=FIX)
    make(tmp_path, h).search("role a", "x", "in", max_days_old=30)
    assert "sort_by" not in seen and seen["max_days_old"] == "30" and seen["results_per_page"] == "50"


def test_unicode_survives_cache_roundtrip(tmp_path):
    data = {"count": 1, "results": [{"id": "9", "title": "தரவு Analyst → Lead", "description": "Résumé …",
                                      "company": {"display_name": "Zoho"}}]}
    make(tmp_path, lambda r: httpx.Response(200, json=data)).search("role a", "x", "in")
    again = make(tmp_path, lambda r: httpx.Response(500), offline=True).search("role a", "x", "in")   # served from disk
    assert again.from_cache and again.postings[0].title == "தரவு Analyst → Lead"


def test_equivalent_queries_share_one_live_call(tmp_path):
    c = make(tmp_path, ok)
    c.search("Data Analysts", "Bangalore", "in")
    assert c.is_cached("data analyst", "bangalore", "in")
    assert c.search("data analyst", " BANGALORE ", "in").from_cache
    assert c.live_calls_this_run == 1


def test_junk_query_costs_nothing(tmp_path):
    from scout.errors import InvalidQuery
    c = make(tmp_path, ok)
    with pytest.raises(InvalidQuery):
        c.search("http://spam.com", "bangalore", "in")
    assert c.live_calls_this_run == 0