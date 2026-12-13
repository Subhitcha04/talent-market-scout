"""brief: MarketStats -> MarketBrief. Words from the writer, every number from facts, structure from Python."""
from __future__ import annotations

from scout.brief.facts import build_facts, money
from scout.brief.schema import HiringOutlook, Insight, MarketBrief, Recommendation, RunNotes
from scout.brief.validate import fill
from scout.brief.writer import write
from scout.nodes.fetch import get_client
from scout.state import ScoutState


def _conf(stats, topic: str) -> tuple[str, int]:
    if topic == "compensation":
        return stats.salary.confidence, stats.salary.n_disclosed
    if topic == "skills":
        return (stats.skills[0].confidence if stats.skills else "Low"), stats.n_postings
    return stats.volume_confidence, stats.n_postings


def salary_band(stats) -> str:
    s = stats.salary
    if s.median is None:
        return f"Not enough disclosed salaries ({s.n_disclosed} of {s.n_total}) to recommend a band."
    band = f"{money(s.currency, s.p25)} to {money(s.currency, s.p75)} per year (middle 50% of {s.n_disclosed} disclosed salaries)"
    return band + (" - indicative only, confidence Low" if s.confidence == "Low" else "")


def brief(state: ScoutState) -> dict:
    stats, req = state["stats"], state["request"]
    facts = build_facts(stats)
    draft, writer, notes = write(facts)
    insights = []
    for d in draft.insights:
        conf, n = _conf(stats, d.topic)
        insights.append(Insight(text=fill(d.text, facts), topic=d.topic, confidence=conf, n_postings=n))
    title = f"{req.seniority + ' ' if req.seniority else ''}{req.role}".strip()
    rec = Recommendation(title=title, salary_band=salary_band(stats), top_skills=[s.name for s in stats.skills[:5]],
                         rationale=fill(draft.recommendation.rationale, facts))
    notes_all = list(state.get("warnings", [])) + notes
    run = RunNotes(
        request=state.get("raw_request", ""), assumptions=list(state.get("assumptions", [])),
        questions_asked=[f"{q.question} -> {q.answer}{' (default)' if q.used_default else ''}" for q in state.get("qa_log", [])],
        searches=list(state.get("fetch_log", [])), broadening=list(state.get("broaden_log", [])),
        data_quality=list(stats.caveats) + [f"{stats.n_raw} fetched, {stats.n_duplicates} duplicates removed, "
                                            f"{stats.n_irrelevant} irrelevant removed, {stats.n_postings} analysed."],
        warnings=notes_all, live_calls_used=get_client().live_calls_this_run, writer=writer)
    return {"brief": MarketBrief(
        summary=fill(draft.summary, facts), insights=insights, recommendations=[rec],
        hiring_outlook=HiringOutlook(label=stats.outlook.label, reason=stats.outlook.reason), run_notes=run)}