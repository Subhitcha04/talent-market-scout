"""clean: dedupe + relevance gate. A pure function of raw_postings and the plan (so it is idempotent and testable)."""
from __future__ import annotations

import re
from collections import Counter

from rapidfuzz import fuzz

from scout.models import Posting
from scout.state import ScoutState

STOP = {"and", "or", "of", "the", "a", "an", "for", "in", "to", "-", "&", "/", "(m/f/d)", "m/f/d"}
SENIORITY = {"senior", "sr", "junior", "jr", "lead", "principal", "staff", "associate", "intern", "trainee",
             "entry", "level", "head", "chief", "i", "ii", "iii"}
STEM = {"analysts": "analyst", "engineers": "engineer", "developers": "developer", "managers": "manager",
        "scientists": "scientist", "dev": "developer",
        "eng": "engineer", "sw": "software", "swe": "software"}


def tokens(text: str) -> list[str]:
    ws = re.findall(r"[a-z0-9+#.]+", text.lower())
    return [STEM.get(w, w) for w in ws if w not in STOP]


def core(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in SENIORITY]


def norm_company(c: str) -> str:
    c = re.sub(r"\b(pvt|ltd|llc|inc|corp|limited|private|plc|gmbh|co)\b\.?", "", c.lower())
    return " ".join(re.findall(r"[a-z0-9]+", c))


def relevant(title: str, variants: list[str]) -> bool:
    """Every core word of the searched role must appear in the posting title (Adzuna also matches ad BODIES, so a
    'Data Analyst' query returns 'Data Entry Operator'). Two-word roles need both words; longer roles need 2/3."""
    tt = set(tokens(title))
    for v in variants:
        need = core(v)
        if not need:
            continue
        hit = sum(1 for w in need if w in tt or any(fuzz.ratio(w, x) >= 90 for x in tt if len(w) > 4))
        if hit / len(need) >= (1.0 if len(need) <= 2 else 0.67):
            return True
    return False


def dedupe(postings: list[Posting]) -> tuple[list[Posting], Counter]:
    reasons: Counter = Counter()
    seen_id, seen_key, kept = set(), {}, []
    for p in sorted(postings, key=lambda p: (-(p.salary_min is not None), p.id)):    # prefer the ad with pay info
        if p.id in seen_id:
            reasons["same id"] += 1
            continue
        seen_id.add(p.id)
        key = (" ".join(core(p.title)), norm_company(p.company), (p.location or "").lower())
        if key in seen_key:                                   # same employer reposting the same role in the same place
            reasons["repost (same title+company+location)"] += 1
            continue
        near = False
        for (t2, c2, l2) in seen_key:                         # same company+place, near-identical wording
            if c2 == key[1] and l2 == key[2] and key[1] != "unknown" and fuzz.ratio(t2, key[0]) >= 94:
                near = True
                break
        if near:
            reasons["near-duplicate title"] += 1
            continue
        seen_key[key] = p.id
        kept.append(p)
    return kept, reasons


def clean(state: ScoutState) -> dict:
    raw = list(state.get("raw_postings", {}).values())
    uniq, reasons = dedupe(raw)
    variants = state["plan"].title_variants
    keep, irrelevant = [], 0
    for p in uniq:
        if relevant(p.title, variants):
            keep.append(p)
        else:
            irrelevant += 1
    stats = {"raw": len(raw), "duplicates": len(raw) - len(uniq), "duplicate_reasons": dict(reasons),
             "irrelevant": irrelevant, "kept": len(keep)}
    return {"postings": keep, "clean_stats": stats}