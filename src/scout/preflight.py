"""Preflight: everything that can be decided WITHOUT spending a live Adzuna call is decided here.

1. canonical_title / canonical_where  -> equivalent queries share ONE cache entry ("Data Analysts" == "data analyst")
2. validate_query                     -> structurally invalid queries are blocked at 0 cost
3. quote_calls                        -> exact live-call cost of a plan BEFORE it runs; trims or refuses to fit the budget
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from scout.config import ADZUNA_COUNTRIES, settings
from scout.errors import InvalidQuery
from scout.geo import norm

SHORT_OK = {"hr", "qa", "pm", "ai", "ml", "ux", "ui", "it", "bi", "sre", "ios", "dba", "rn", "cfo", "cto"}
_WHERE = re.compile(r"[^\W\d_](?:[^\W\d_]|[ .'\-])*")


def canonical_title(s: str) -> str:
    t = re.sub(r"[^\w\s+#/&.-]", " ", (s or "").lower())
    words = t.split()
    if words and len(words[-1]) > 4 and words[-1].endswith(("ers", "ors", "sts", "ians")):
        words[-1] = words[-1][:-1]                      # analysts -> analyst, engineers -> engineer
    return " ".join(words)


def canonical_excludes(s: str | None) -> str | None:
    words = sorted({w for w in norm(s).split() if w})
    return " ".join(words) or None


def validate_role(role: str) -> str | None:
    """Error message, or None if the role is plausible. Cheap guard so junk never becomes a live call."""
    r = (role or "").strip()
    if len(r) < 2 or len(r) > 60:
        return "A job title should be 2-60 characters."
    if re.search(r"https?:|www\.|@|\.com\b", r.lower()):
        return "That looks like a link or address, not a job title."
    letters = re.sub(r"[^A-Za-z\u0080-￿]", "", r)
    if len(letters) < 3 and norm(r) not in SHORT_OK:
        return "That doesn't look like a job title."
    if sum(ch.isdigit() for ch in r) > len(r) / 3:
        return "Too many digits for a job title."
    return None


def validate_query(what: str, where: str, country: str) -> None:
    if country not in ADZUNA_COUNTRIES:
        raise InvalidQuery(f"Country “{country}” is not an Adzuna market.")
    err = validate_role(what)
    if err:
        raise InvalidQuery(err)
    where = (where or "").strip()
    if where and (len(where) > 60 or not _WHERE.fullmatch(where)):
        raise InvalidQuery(f"“{where}” is not a usable location string.")


@dataclass
class CallQuote:
    verdict: str              # ok | trimmed | blocked
    variants: list[str]       # variants that will actually run
    live_min: int             # live calls certainly needed (uncached page 1 of each variant)
    live_max: int             # live calls if every wanted page is uncached
    cached_pages: int
    run_calls_left: int
    message: str


def quote_calls(client, variants: list[str], where: str, country: str, max_days_old: int | None = None,
                target_n: int | None = None, what_exclude: str | None = None) -> CallQuote:
    """What will this plan cost? Uses the cache, so a rerun quotes 0. Never makes a call."""
    per = settings.results_per_page
    max_days_old = max_days_old or settings.default_max_days_old
    target_n = target_n or settings.target_relevant_postings
    seen: list[str] = []
    for v in variants:
        c = canonical_title(v)
        if c and c not in seen:
            seen.append(c)
    left = 0 if getattr(client, "offline", False) else client.calls_left_this_run   # offline = free cache hits only

    def cost(vs: list[str]) -> tuple[int, int, int]:
        live_min = live_max = cached = 0
        for i, v in enumerate(vs):
            key = dict(what=v, where=where, country=country, max_days_old=max_days_old, what_exclude=what_exclude)
            count = client.cached_count(page=1, **key)
            max_pages = math.ceil(min(count if count is not None else target_n, target_n) / per) if i == 0 \
                else (1 if count is None else math.ceil(min(count, target_n) / per))
            max_pages = max(1, max_pages)
            for p in range(1, max_pages + 1):
                if client.is_cached(page=p, **key):
                    cached += 1
                else:
                    live_max += 1
                    live_min += 1 if p == 1 else 0
        return live_min, live_max, cached

    kept = list(seen)
    lmin, lmax, cached = cost(kept)
    while lmin > left and len(kept) > 1:                  # drop the lowest-priority variants until it fits
        kept.pop()
        lmin, lmax, cached = cost(kept)
    if lmin > left:
        msg = (f"Blocked: needs at least {lmin} live call(s) but only {left} left this run. "
               "Re-run with cached data (ADZUNA_OFFLINE=true) or raise the budget.")
        return CallQuote("blocked", kept, lmin, lmax, cached, left, msg)
    verdict = "trimmed" if len(kept) < len(seen) else "ok"
    budget = "offline mode (cache only)" if getattr(client, "offline", False) else f"{left} live call(s) left this run"
    msg = f"{len(kept)} search variant(s): {cached} page(s) cached (free), {lmin}-{lmax} live call(s) needed; {budget}."
    if verdict == "trimmed":
        msg += f" Dropped {len(seen) - len(kept)} variant(s) to fit the budget."
    return CallQuote(verdict, kept, lmin, lmax, cached, left, msg)