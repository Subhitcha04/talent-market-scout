from __future__ import annotations

from scout.brief.schema import MarketBrief


def to_markdown(b: MarketBrief) -> str:
    L = ["# Talent Market Brief", "", "## Summary", b.summary, "", "## Insights"]
    for i in b.insights:
        L.append(f"- {i.text} _(confidence: {i.confidence}, n={i.n_postings})_")
    L += ["", "## Recommendations"]
    for r in b.recommendations:
        L += [f"**{r.title}**", f"- Salary band: {r.salary_band}", f"- Top skills: {', '.join(r.top_skills) or 'n/a'}",
              f"- Why: {r.rationale}", ""]
    L += ["## Hiring outlook", f"**{b.hiring_outlook.label}**: {b.hiring_outlook.reason}", "", "## Run notes",
          f"- Request: {b.run_notes.request}"]
    for title, items in (("Questions asked", b.run_notes.questions_asked), ("Assumptions", b.run_notes.assumptions),
                         ("Broadening", b.run_notes.broadening), ("Data quality", b.run_notes.data_quality),
                         ("Warnings", b.run_notes.warnings), ("Searches", b.run_notes.searches)):
        if items:
            L.append(f"- {title}:")
            L += [f"  - {x}" for x in items]
    L.append(f"- Live Adzuna calls this run: {b.run_notes.live_calls_used}; wording by: {b.run_notes.writer}")
    return "\n".join(L) + "\n"