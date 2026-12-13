"""Offline geography (GeoNames via geonamescache): ~34k cities with alternate spellings, populations, regions.

Why: a hand-typed city list is a switch statement. Real data lets us (a) recognise 'Bengaluru'/'Bangalore', (b) tell
'London' (auto-pick, 21x bigger) from 'Cambridge' (genuinely ambiguous), (c) detect unsupported markets, and (d) catch
typos, all with ZERO API calls. Every rule below exists to avoid sending a bad query to Adzuna.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache

import geonamescache
from rapidfuzz import fuzz, process

from scout.config import ADZUNA_COUNTRIES

DOMINANCE_RATIO = 20          # auto-pick only if the biggest same-named place is >= 20x the next one...
DOMINANCE_MIN_POP = 1_000_000  # ...AND is a major city. Otherwise ask: a wrong guess wastes live calls.
AUTOCORRECT_SCORE = 88        # fuzzy score needed to silently correct a typo
SUGGEST_SCORE = 82


def norm(s: str | None) -> str:
    return " ".join(re.sub(r"[.,]", " ", (s or "").lower()).split())


@dataclass(frozen=True)
class Place:
    name: str
    country: str          # lowercase ISO-2, e.g. "in"
    admin1: str
    population: int


@dataclass
class GeoResult:
    status: str           # ok | ok_assumed | ambiguous | unsupported | unknown | missing
    place: Place | None = None
    where: str | None = None
    country: str | None = None
    candidates: list[Place] = field(default_factory=list)      # one per country, biggest first
    suggestions: list[Place] = field(default_factory=list)
    note: str | None = None
    unsupported_country: str | None = None


@dataclass
class _Index:
    by_key: dict[str, list[Place]]
    supported_keys: list[str]
    country_names: dict[str, str]
    us_states: dict[str, tuple[str, str]]          # lowercase name -> (display name, code)
    state_metros: dict[str, list[str]]


@lru_cache(maxsize=1)
def _index() -> _Index:
    gc = geonamescache.GeonamesCache()
    by_key: dict[str, dict[tuple, Place]] = defaultdict(dict)
    for c in gc.get_cities().values():
        p = Place(c["name"], c["countrycode"].lower(), c.get("admin1code") or "", int(c["population"]))
        for raw in [c["name"], *c.get("alternatenames", [])]:
            k = norm(raw)
            if len(k) >= 3 and k.isascii():
                by_key[k][(p.name, p.country, p.admin1)] = p            # dedupe: the dataset repeats rows per alias
    index = {k: list(v.values()) for k, v in by_key.items()}
    supported = [k for k, ps in index.items() if any(p.country in ADZUNA_COUNTRIES for p in ps)]
    states = {norm(s["name"]): (s["name"], s["code"]) for s in gc.get_us_states().values()}
    metros: dict[str, list[str]] = {}
    for name, (disp, code) in states.items():
        cities = {}
        for ps in index.values():
            for p in ps:
                if p.country == "us" and p.admin1 == code:
                    cities[p.name] = max(cities.get(p.name, 0), p.population)
        metros[name] = [n for n, _ in sorted(cities.items(), key=lambda kv: -kv[1])[:4]]
    return _Index(index, supported, {k.lower(): v["name"] for k, v in gc.get_countries().items()}, states, metros)


def resolve_state(text: str) -> tuple[str, str] | None:
    """US state by full name -> (lowercase name, 'us'). Region names outside the US are handled in locations.py."""
    hit = _index().us_states.get(norm(text))
    return (norm(hit[0]), "us") if hit else None


def state_metros(state: str) -> list[str]:
    return _index().state_metros.get(norm(state), [])


def resolve(text: str | None, country_hint: str | None = None) -> GeoResult:
    t = norm(text)
    if not t:
        return GeoResult("missing")
    ix = _index()
    places = ix.by_key.get(t, [])
    if places:
        sup = [p for p in places if p.country in ADZUNA_COUNTRIES]
        if not sup:
            cc = places[0].country
            return GeoResult("unsupported", unsupported_country=ix.country_names.get(cc, cc.upper()))
        best: dict[str, Place] = {}
        for p in sup:                                                    # biggest place per country
            if p.country not in best or p.population > best[p.country].population:
                best[p.country] = p
        ranked = sorted(best.values(), key=lambda p: -p.population)
        if country_hint in best:
            return GeoResult("ok", best[country_hint], t, country_hint)
        if len(ranked) == 1:
            return GeoResult("ok", ranked[0], t, ranked[0].country)
        top, second = ranked[0], ranked[1]
        if top.population >= DOMINANCE_MIN_POP and top.population >= DOMINANCE_RATIO * max(second.population, 1):
            note = (f"“{text}” exists in {len(ranked)} supported countries; assumed {top.name}, "
                    f"{ix.country_names[top.country]} (it is {top.population // max(second.population, 1)}x larger).")
            return GeoResult("ok_assumed", top, t, top.country, note=note)
        return GeoResult("ambiguous", candidates=ranked, where=t)
    # --- not found: typo? ---
    hits = process.extract(t, ix.supported_keys, scorer=fuzz.ratio, score_cutoff=SUGGEST_SCORE, limit=15)
    cand: dict[tuple, tuple[float, Place]] = {}
    for key, score, _ in hits:
        if key[0] != t[0]:                              # typos rarely change the first letter: Zorbville != Oroville
            continue
        for p in ix.by_key[key]:
            if p.country in ADZUNA_COUNTRIES:
                cand[(p.name, p.country)] = max(cand.get((p.name, p.country), (0, p)), (score, p), key=lambda x: x[0])
    ranked_s = sorted(cand.values(), key=lambda sp: (-sp[0], -sp[1].population))
    if ranked_s:
        (s1, p1) = ranked_s[0]
        distinct = {(p.name) for _, p in ranked_s if abs(_ - s1) < 5}
        if s1 >= AUTOCORRECT_SCORE and len(distinct) == 1:
            return GeoResult("ok_assumed", p1, norm(p1.name), p1.country,
                             note=f"Read “{text}” as {p1.name} ({ix.country_names[p1.country]}).")
        return GeoResult("unknown", suggestions=[p for _, p in ranked_s[:3]])
    return GeoResult("unknown")