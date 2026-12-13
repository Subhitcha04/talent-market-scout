"""Hiring outlook: ONE deterministic, explainable score. The LLM may phrase the reason but never chooses the label.

Perspective: how hard is it for an employer to hire this role right now? Signals we can honestly observe from ads:
 - volume       many open ads competing for the same candidates -> harder
 - reposts      the same employer re-listing the same role        -> harder (could not fill it)
 - age          ads that stay open for weeks                      -> harder
 - concentration a few employers dominate the ads                 -> competitive for talent
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from scout.models import Posting


@dataclass
class Outlook:
    label: str                      # Favourable | Competitive | Hard to fill
    score: int
    reason: str
    signals: dict


def _median_age_days(postings: list[Posting], now: datetime) -> float | None:
    def aware(d: datetime) -> datetime:
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    ages = sorted((now - aware(p.created)).total_seconds() / 86400 for p in postings if p.created)
    return ages[len(ages) // 2] if ages else None


def hiring_outlook(postings: list[Posting], market_count: int, repost_share: float, window_days: int,
                   now: datetime | None = None) -> Outlook:
    now = now or datetime.now(timezone.utc)
    n = len(postings)
    age = _median_age_days(postings, now)
    top = max((sum(1 for q in postings if q.company == c) for c in {p.company for p in postings}), default=0)
    conc = top / n if n else 0.0
    score, why = 0, []
    if market_count >= 500: score += 2; why.append(f"{market_count} open ads in the market")
    elif market_count >= 150: score += 1; why.append(f"{market_count} open ads in the market")
    else: why.append(f"only {market_count} open ads")
    if repost_share >= 0.10: score += 2; why.append(f"{repost_share:.0%} of ads are employer reposts")
    elif repost_share >= 0.04: score += 1; why.append(f"{repost_share:.0%} of ads are employer reposts")
    if age is not None and age >= window_days * 0.6: score += 1; why.append(f"median ad age {age:.0f} days")
    if conc >= 0.15: score += 1; why.append(f"top employer posts {conc:.0%} of ads")
    label = "Favourable" if score <= 1 else "Competitive" if score <= 3 else "Hard to fill"
    reason = "; ".join(why[:3])[:1].upper() + "; ".join(why[:3])[1:] + "."
    return Outlook(label, score, reason, {"market_count": market_count, "repost_share": round(repost_share, 3),
                                          "median_age_days": None if age is None else round(age, 1),
                                          "top_employer_share": round(conc, 3)})