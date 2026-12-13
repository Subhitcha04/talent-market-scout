import pytest

from scout.config import settings
from scout.errors import InvalidQuery
from scout.preflight import canonical_excludes, canonical_title, quote_calls, validate_query, validate_role


def test_equivalent_titles_collapse_to_one_cache_key():
    assert canonical_title("Software Engineers") == canonical_title("software engineer") == "software engineer"
    assert canonical_title("Data Analyst!!") == "data analyst"
    assert canonical_excludes("Intern  Senior") == canonical_excludes("senior intern")


@pytest.mark.parametrize("bad", ["", "a", "http://x.com", "12345678", "x" * 80, "??"])
def test_junk_roles_blocked_at_zero_cost(bad):
    assert validate_role(bad)
    with pytest.raises(InvalidQuery):
        validate_query(bad, "bangalore", "in")


def test_short_real_titles_are_allowed():
    for ok in ["HR", "QA", "SRE", "iOS Developer"]:
        assert validate_role(ok) is None


def test_bad_country_blocked():
    with pytest.raises(InvalidQuery):
        validate_query("nurse", "dubai", "ae")


class FakeClient:
    def __init__(self, cached=(), left=5):
        self.cached, self.calls_left_this_run = set(cached), left

    def is_cached(self, page, **k):
        return (k["what"], page) in self.cached

    def cached_count(self, page, **k):
        return 120 if (k["what"], page) in self.cached else None


def test_fully_cached_plan_costs_zero_live_calls():
    q = quote_calls(FakeClient(cached={("data analyst", 1), ("data analyst", 2), ("data analyst", 3)}),
                    ["Data Analyst"], "bangalore", "in")
    assert q.verdict == "ok" and q.live_min == 0 and q.live_max == 0 and q.cached_pages == 3


def test_duplicate_variants_are_not_paid_twice():
    q = quote_calls(FakeClient(), ["Data Analyst", "data analysts", "Data Analyst"], "x", "in")
    assert q.variants == ["data analyst"]


def test_plan_is_trimmed_to_fit_run_budget():
    q = quote_calls(FakeClient(left=2), ["a role", "b role", "c role", "d role"], "x", "in")
    assert q.verdict == "trimmed" and len(q.variants) == 2 and q.live_min <= 2


def test_blocked_when_nothing_fits():
    q = quote_calls(FakeClient(left=0), ["a role"], "x", "in")
    assert q.verdict == "blocked"