import pytest

from scout import geo


@pytest.mark.parametrize("text,status,name,cc", [
    ("bangalore", "ok", "Bengaluru", "in"), ("Bengaluru", "ok", "Bengaluru", "in"),
    ("bangaluru", "ok_assumed", "Bengaluru", "in"), ("coimbator", "ok_assumed", "Coimbatore", "in"),
    ("london", "ok_assumed", "London", "gb"), ("lubbock", "ok", "Lubbock", "us"),
])
def test_resolve(text, status, name, cc):
    r = geo.resolve(text)
    assert (r.status, r.place.name, r.place.country) == (status, name, cc)


def test_comparable_cities_are_ambiguous_and_hint_resolves():
    assert geo.resolve("cambridge").status == "ambiguous"
    assert geo.resolve("cambridge", "gb").place.country == "gb"


def test_unsupported_and_unknown():
    assert geo.resolve("dubai").status == "unsupported"
    r = geo.resolve("zorbville")
    assert r.status == "unknown"
    assert geo.resolve("austen").status == "unknown" and geo.resolve("austen").suggestions[0].name == "Austin"
    assert geo.resolve("").status == "missing"


def test_us_states():
    assert geo.resolve_state("Texas") == ("texas", "us") and geo.state_metros("texas")[0] == "Houston"