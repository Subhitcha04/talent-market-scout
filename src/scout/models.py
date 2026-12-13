"""Pydantic schemas. Day 1: only Posting. The rest arrives with the graph state."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

_TAG = re.compile(r"<[^>]+>")


class Posting(BaseModel):
    id: str
    title: str
    company: str = "Unknown"
    location: str = ""
    area: list[str] = Field(default_factory=list)
    created: datetime | None = None
    description: str = ""               # Adzuna sends a TRUNCATED snippet, not the full ad
    salary_min: float | None = None
    salary_max: float | None = None
    salary_is_predicted: bool = False   # True = Adzuna's estimate, NOT employer-stated. Exclude from pay stats.
    contract_time: str | None = None
    category: str | None = None
    redirect_url: str = ""
    source_query: str = ""              # which search produced it (audit trail)

    @field_validator("title", "description", mode="before")
    @classmethod
    def _strip_html(cls, v: Any) -> Any:
        # PITFALL: Adzuna wraps matched keywords in <strong>; leave them in and dedupe/fuzzy matching degrades.
        return _TAG.sub("", v).strip() if isinstance(v, str) else v

    @classmethod
    def from_adzuna(cls, raw: dict, source_query: str = "") -> "Posting":
        """Parse ONE raw record. Raises on malformed input; the caller skips and logs that record only."""
        predicted = raw.get("salary_is_predicted", 0)
        return cls(
            id=str(raw["id"]),
            title=raw["title"],
            company=(raw.get("company") or {}).get("display_name") or "Unknown",
            location=(raw.get("location") or {}).get("display_name", ""),
            area=(raw.get("location") or {}).get("area") or [],
            created=raw.get("created"),
            description=raw.get("description", ""),
            salary_min=raw.get("salary_min"),
            salary_max=raw.get("salary_max"),
            salary_is_predicted=str(predicted) in ("1", "True", "true"),   # API sends "1"/"0" or 1/0
            contract_time=raw.get("contract_time"),
            category=(raw.get("category") or {}).get("label"),
            redirect_url=raw.get("redirect_url", ""),
            source_query=source_query,
        )


class SearchPage(BaseModel):
    """What one search call returns to the agent layer."""
    count: int                          # TOTAL live ads matching in the market (demand signal)
    page: int
    postings: list[Posting]
    skipped: int = 0                    # malformed records dropped from this page
    from_cache: bool = False
    live_calls_left_this_run: int = 0


# ======================= request, clarification, plan =======================
from typing import Literal  # noqa: E402


class HiringRequest(BaseModel):
    role: str = ""
    location_text: str | None = None            # what the user typed ("Texas", "Bangalore")
    where: str | None = None                    # string sent to Adzuna's `where`
    country: str | None = None                  # Adzuna country code, e.g. "in", "us"
    location_kind: Literal["city", "state", "country", "unknown"] = "unknown"
    scope_confirmed: bool = False               # user confirmed "statewide" vs a city
    seniority: str | None = None
    work_mode: Literal["remote", "onsite", "hybrid"] | None = None
    currency: str | None = None
    geo_note: str | None = None                 # transient: assumption made while resolving the place


class RawRequest(BaseModel):
    """What the intake LLM may return. Deliberately small: parsing only, no judgement about ambiguity."""
    role: str | None = Field(None, description="Job title only, without seniority or location. Null if absent.")
    location: str | None = Field(None, description="City/state/country exactly as written. Null if absent.")
    seniority: str | None = None
    work_mode: Literal["remote", "onsite", "hybrid"] | None = None
    currency: str | None = Field(None, description="ISO code such as INR or USD, only if the user stated it.")


class Question(BaseModel):
    id: Literal["role", "location", "country"]
    text: str
    options: list[str] = Field(default_factory=list)   # empty = free text
    default: str | None = None                         # used when the answer is vague; None = cannot default


class QA(BaseModel):
    question_id: str
    question: str
    answer: str
    used_default: bool = False


class Issue(BaseModel):
    kind: Literal["role_missing", "role_generic", "location_missing", "location_state",
                  "location_ambiguous", "location_unknown"]
    detail: str = ""


class SearchPlan(BaseModel):
    title_variants: list[str]
    where: str
    country: str
    max_days_old: int = 30
    target_n: int = 150
    what_exclude: str | None = None


# ======================= analysis output (every number here is computed by Python from real postings) =======================
class SalaryOut(BaseModel):
    currency: str
    period: str = "year"
    n_total: int
    n_disclosed: int
    disclosure_share: float
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    median_ci: tuple[float, float] | None = None
    n_converted: int = 0
    n_rejected: int = 0
    confidence: str = "Low"
    note: str = ""


class SkillStat(BaseModel):
    name: str
    count: int                      # postings that mention it (once per posting)
    share: float
    ci_low: float
    ci_high: float
    confidence: str


class OutlookOut(BaseModel):
    label: Literal["Favourable", "Competitive", "Hard to fill"]
    score: int
    reason: str
    signals: dict = Field(default_factory=dict)


class MarketStats(BaseModel):
    role: str
    where: str
    country: str
    window_days: int
    n_raw: int
    n_duplicates: int
    n_irrelevant: int
    n_postings: int                 # the analysed set (n for every statistic)
    market_count: int | None = None # Adzuna's total matches for the query (demand signal, includes noise)
    volume_confidence: str = "Low"
    top_employers: list[tuple[str, int]] = Field(default_factory=list)
    salary: SalaryOut
    skills: list[SkillStat] = Field(default_factory=list)
    outlook: OutlookOut
    batches: int = 1
    caveats: list[str] = Field(default_factory=list)