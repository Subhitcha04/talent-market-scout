"""Brief schemas. Two layers: BriefDraft (what the LLM may write: WORDS ONLY) and MarketBrief (final, all numbers from Python)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Topic = Literal["demand", "compensation", "skills", "employers", "data_quality"]


class InsightDraft(BaseModel):
    topic: Topic
    text: str = Field(description="One sentence. Use {placeholders} for every figure; NEVER type a digit.")


class RecommendationDraft(BaseModel):
    rationale: str = Field(description="One sentence on why this posting spec fits. Placeholders only, no digits.")


class BriefDraft(BaseModel):
    summary: str = Field(description="2-3 sentences. Placeholders for every figure; NEVER type a digit.")
    insights: list[InsightDraft] = Field(min_length=3, max_length=6)
    recommendation: RecommendationDraft


class Insight(BaseModel):
    text: str
    topic: Topic
    confidence: Literal["High", "Medium", "Low"]
    n_postings: int


class Recommendation(BaseModel):
    title: str
    salary_band: str
    top_skills: list[str]
    rationale: str


class HiringOutlook(BaseModel):
    label: Literal["Favourable", "Competitive", "Hard to fill"]
    reason: str


class RunNotes(BaseModel):
    request: str
    assumptions: list[str] = Field(default_factory=list)
    questions_asked: list[str] = Field(default_factory=list)
    searches: list[str] = Field(default_factory=list)
    broadening: list[str] = Field(default_factory=list)
    data_quality: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    live_calls_used: int = 0
    writer: Literal["llm", "llm_retry", "template"] = "template"


class MarketBrief(BaseModel):
    summary: str
    insights: list[Insight]
    recommendations: list[Recommendation]
    hiring_outlook: HiringOutlook
    run_notes: RunNotes