"""Salary normalisation + statistics. Only EMPLOYER-STATED pay counts; Adzuna's predicted salaries never do."""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from scout.analytics.confidence import bootstrap_median_ci
from scout.models import Posting

MIN_DISCLOSED = 5          # below this we publish NO salary figure (a median of 3 numbers is an anecdote)
CURRENCY = {"in": "INR", "us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD", "de": "EUR", "fr": "EUR", "nl": "EUR",
            "at": "EUR", "be": "EUR", "it": "EUR", "es": "EUR", "sg": "SGD", "za": "ZAR", "nz": "NZD", "br": "BRL",
            "mx": "MXN", "pl": "PLN", "ch": "CHF"}
# plausible ANNUAL pay per country (anything outside is a data error or a different pay period)
BOUNDS = {"in": (100_000, 30_000_000), "us": (12_000, 1_000_000), "gb": (9_000, 500_000)}
DEFAULT_BOUNDS = (5_000, 2_000_000)
PERIODS = (("year", 1), ("month", 12), ("hour", 2080))     # tried in order; first that lands in bounds wins


@dataclass
class SalaryStats:
    currency: str
    period: str                      # always "year": one currency, one period
    n_total: int
    n_disclosed: int
    disclosure_share: float
    median: float | None
    p25: float | None
    p75: float | None
    median_ci: tuple[float, float] | None
    n_converted: int                 # how many needed month/hour -> year conversion
    n_rejected: int                  # stated but implausible
    note: str


def annual(p: Posting, country: str) -> tuple[float | None, bool]:
    """(annual midpoint or None, converted?)"""
    if p.salary_is_predicted or not (p.salary_min or p.salary_max):
        return None, False
    lo, hi = p.salary_min or p.salary_max, p.salary_max or p.salary_min
    mid = (lo + hi) / 2
    b_lo, b_hi = BOUNDS.get(country, DEFAULT_BOUNDS)
    for name, mult in PERIODS:
        if b_lo <= mid * mult <= b_hi:
            return mid * mult, name != "year"
    return None, False


def salary_stats(postings: list[Posting], country: str) -> SalaryStats:
    vals, converted, rejected = [], 0, 0
    for p in postings:
        v, conv = annual(p, country)
        if v is None:
            if not p.salary_is_predicted and (p.salary_min or p.salary_max):
                rejected += 1
            continue
        vals.append(v)
        converted += conv
    n, k = len(postings), len(vals)
    base = dict(currency=CURRENCY.get(country, "UNKNOWN"), period="year", n_total=n, n_disclosed=k,
                disclosure_share=k / n if n else 0.0, n_converted=converted, n_rejected=rejected)
    if k < MIN_DISCLOSED:
        return SalaryStats(**base, median=None, p25=None, p75=None, median_ci=None,
                           note=f"Only {k} of {n} postings state a salary (minimum {MIN_DISCLOSED}); no salary figure given.")
    qs = statistics.quantiles(vals, n=4, method="inclusive")
    return SalaryStats(**base, median=statistics.median(vals), p25=qs[0], p75=qs[2],
                       median_ci=bootstrap_median_ci(vals),
                       note=f"{k} of {n} postings state a salary; the rest are excluded, so this reflects advertisers "
                            "who disclose pay and may not represent the whole market.")