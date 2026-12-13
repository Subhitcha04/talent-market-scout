"""Writer: LLM drafts words -> validator -> one retry with the errors -> deterministic template. Never raises."""
from __future__ import annotations

from pathlib import Path

from scout import llm
from scout.brief.facts import describe
from scout.brief.schema import BriefDraft, InsightDraft, RecommendationDraft
from scout.brief.validate import validate

PROMPT = (Path(__file__).resolve().parents[3] / "prompts" / "writer.md").read_text(encoding="utf-8")


def template_draft(facts: dict[str, str]) -> BriefDraft:
    """No LLM. Boring but always grounded: used when the model is down or keeps breaking the rules."""
    has_sal = "salary_median" in facts
    comp = ("The middle half of disclosed salaries runs from {salary_p25} to {salary_p75} a year, with a median of "
            "{salary_median}, based on only {n_disclosed} postings that state pay." if has_sal else
            "Only {n_disclosed} of {n_postings} postings state a salary, too few for a reliable pay figure.")
    ins = [InsightDraft(topic="demand", text="Adzuna lists {market_count} open ads matching this search; {n_postings} "
                        "were relevant {role} postings after removing duplicates and unrelated roles."),
           InsightDraft(topic="compensation", text=comp)]
    if "skill_1" in facts:
        names = ", ".join(f"{{skill_{i}}} ({{skill_{i}_pct}})" for i in range(1, 4) if f"skill_{i}" in facts)
        ins.append(InsightDraft(topic="skills", text=f"The most requested skills are {names} of analysed postings."))
    else:
        ins.append(InsightDraft(topic="skills", text="Ad descriptions were too short to identify skills reliably."))
    if "employer_1" in facts:
        ins.append(InsightDraft(topic="employers", text="{employer_1} is the most frequent advertiser with {employer_1_n} postings."))
    return BriefDraft(
        summary="Across {n_postings} relevant {role} postings in {where} over the last {window_days} days, the hiring "
                "outlook is {outlook_label}. Only {disclosure_pct} of postings disclose pay.",
        insights=ins, recommendation=RecommendationDraft(
            rationale="Spec the role around the skills that recur most in current postings and benchmark pay against the disclosed band."))


def write(facts: dict[str, str]) -> tuple[BriefDraft, str, list[str]]:
    """Returns (draft, writer_used, notes)."""
    notes: list[str] = []
    user = "<facts>\n" + "\n".join(f"{k} = {v}   # {describe(k)}" for k, v in facts.items()) + "\n</facts>"
    for attempt in (1, 2):
        try:
            draft = llm.structured(BriefDraft, PROMPT, user, temperature=0.2)
        except Exception as e:                                  # provider/quota/schema failure
            notes.append(f"Writer LLM unavailable ({type(e).__name__}); used the template brief.")
            break
        if not isinstance(draft, BriefDraft):
            notes.append("Writer returned the wrong type; used the template brief.")
            break
        errs = validate(draft, facts)
        if not errs:
            return draft, "llm" if attempt == 1 else "llm_retry", notes
        notes.append(f"Writer attempt {attempt} rejected: {'; '.join(errs[:3])}")
        user += "\n\nYour previous draft was REJECTED for these reasons. Fix them:\n- " + "\n- ".join(errs)
    return template_draft(facts), "template", notes