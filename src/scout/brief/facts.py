"""facts: the ONLY source of numbers in the brief. Every value is computed from MarketStats; the writer refers to them by key."""
from __future__ import annotations

from scout.models import MarketStats


def money(currency: str, v: float) -> str:
    if currency == "INR":
        return f"INR {v / 1e5:.1f} lakh"
    return f"{currency} {v:,.0f}"


def build_facts(s: MarketStats) -> dict[str, str]:
    f: dict[str, str] = {
        "role": s.role, "where": s.where.title(), "n_postings": str(s.n_postings), "n_raw": str(s.n_raw),
        "market_count": str(s.market_count or s.n_postings), "window_days": str(s.window_days),
        "n_duplicates": str(s.n_duplicates), "n_irrelevant": str(s.n_irrelevant),
        "n_disclosed": str(s.salary.n_disclosed), "disclosure_pct": f"{s.salary.disclosure_share:.0%}",
        "outlook_label": s.outlook.label,
    }
    if s.salary.median is not None:
        c = s.salary.currency
        f.update(salary_median=money(c, s.salary.median), salary_p25=money(c, s.salary.p25), salary_p75=money(c, s.salary.p75),
                 salary_median_uncertainty_low=money(c, s.salary.median_ci[0]), salary_median_uncertainty_high=money(c, s.salary.median_ci[1]))
    for i, sk in enumerate(s.skills[:6], 1):
        f[f"skill_{i}"] = sk.name
        f[f"skill_{i}_pct"] = f"{sk.share:.0%}"
        f[f"skill_{i}_n"] = str(sk.count)
    for i, (name, k) in enumerate(s.top_employers[:3], 1):
        f[f"employer_{i}"] = name
        f[f"employer_{i}_n"] = str(k)
    return f


# What each key MEANS. Shown to the writer next to the value, because a number attached to the wrong meaning
# ("201 initial records") passes the digit validator but is still a false statement.
MEANING = {
    "role": "job title searched", "where": "location searched", "window_days": "only ads posted in the last N days",
    "market_count": "TOTAL ads Adzuna says match the query; includes unrelated ads; NOT the number analysed",
    "n_raw": "postings actually downloaded (a sample of the market_count)",
    "n_duplicates": "downloaded postings removed as duplicates/reposts",
    "n_irrelevant": "downloaded postings removed because the title was a different role",
    "n_postings": "relevant, de-duplicated postings that ALL statistics are based on",
    "n_disclosed": "of n_postings, how many state an employer salary", "disclosure_pct": "share of n_postings stating a salary",
    "outlook_label": "hiring outlook for employers (Favourable / Competitive / Hard to fill)",
    "salary_median": "median of DISCLOSED annual salaries only", "salary_p25": "25th percentile of disclosed salaries",
    "salary_p75": "75th percentile of disclosed salaries",
    "salary_median_uncertainty_low": "lower end of the 95% uncertainty range of the MEDIAN, not a salary range",
    "salary_median_uncertainty_high": "upper end of the 95% uncertainty range of the MEDIAN, not a salary range",
}


def describe(key: str) -> str:
    if key in MEANING:
        return MEANING[key]
    if key.startswith("skill_"):
        return {"pct": "share of n_postings mentioning it", "n": "number of postings mentioning it"}.get(key.rsplit("_", 1)[-1], "a skill named in postings")
    if key.startswith("employer_"):
        return "advertiser name" if not key.endswith("_n") else "postings by that advertiser"
    return ""