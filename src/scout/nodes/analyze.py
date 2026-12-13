"""analyze: raw cleaned postings -> MarketStats. Pure Python. >200 postings are processed in batches and merged."""
from __future__ import annotations

from collections import Counter

from scout.analytics.confidence import label_from_n, share_confidence, wilson
from scout.analytics.outlook import hiring_outlook
from scout.analytics.salary import salary_stats
from scout.analytics.skills import count_skills, top_skills
from scout.models import MarketStats, OutlookOut, SalaryOut, SkillStat
from scout.state import ScoutState

BATCH = 100
BATCH_THRESHOLD = 200


def chunks(items: list, size: int = BATCH) -> list[list]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def skill_counts(postings: list) -> tuple[Counter, int]:
    """Counts are additive across batches (a posting lives in exactly one batch), so merging is a plain sum."""
    if len(postings) <= BATCH_THRESHOLD:
        return count_skills(postings), 1
    total: Counter = Counter()
    parts = chunks(postings)
    for part in parts:
        total.update(count_skills(part))
    return total, len(parts)


def _cap(label: str) -> str:
    """Descriptions are truncated, so a skill share is a lower bound: never claim better than Medium."""
    return "Medium" if label == "High" else label


def analyze(state: ScoutState) -> dict:
    plan, req, posts, cs = state["plan"], state["request"], state.get("postings", []), state.get("clean_stats", {})
    n = len(posts)
    if n == 0:
        return {"fatal": "No relevant postings were found for this role and location, so no brief can be written."}
    counts, batches = skill_counts(posts)
    skills = []
    for name, k in top_skills(counts, 10):
        lo, hi = wilson(k, n)
        skills.append(SkillStat(name=name, count=k, share=k / n, ci_low=lo, ci_high=hi, confidence=_cap(share_confidence(k, n))))
    sal = salary_stats(posts, plan.country)
    sal_out = SalaryOut(**{**sal.__dict__, "median_ci": sal.median_ci}, confidence=label_from_n(sal.n_disclosed) if sal.median else "Low")
    mc = state.get("market_counts", {})
    market = max(mc.values()) if mc else None
    raw = max(cs.get("raw", n), 1)
    repost_share = cs.get("duplicate_reasons", {}).get("repost (same title+company+location)", 0) / raw
    out = hiring_outlook(posts, market or n, repost_share, plan.max_days_old)
    employers = Counter(p.company for p in posts if p.company != "Unknown").most_common(5)
    caveats = ["Skill counts are lower bounds: Adzuna returns only the first ~500 characters of each description."]
    fetched = cs.get("raw", n)
    if market and fetched < 0.5 * market:
        caveats.append(f"Only the top {fetched} of {market} matching ads (Adzuna's relevance ranking) were downloaded, so every "
                       f"figure describes that sample, not the whole market; {n} were relevant after cleaning.")
    top_share = out.signals.get("top_employer_share", 0)
    if top_share >= 0.15 and employers:
        caveats.append(f"{employers[0][0]} alone is {top_share:.0%} of the analysed postings, so skill and pay figures "
                       "lean toward that advertiser.")
    for line in state.get("broaden_log", []):
        caveats.append(line)
    stats = MarketStats(role=req.role, where=req.where or "", country=plan.country, window_days=plan.max_days_old,
                        n_raw=cs.get("raw", n), n_duplicates=cs.get("duplicates", 0), n_irrelevant=cs.get("irrelevant", 0),
                        n_postings=n, market_count=market, volume_confidence=label_from_n(n), top_employers=employers,
                        salary=sal_out, skills=skills, outlook=OutlookOut(label=out.label, score=out.score,
                                                                          reason=out.reason, signals=out.signals),
                        batches=batches, caveats=caveats)
    return {"stats": stats}