import pytest

from scout import llm
from scout.brief.facts import build_facts
from scout.brief.render import to_markdown
from scout.brief.schema import BriefDraft, InsightDraft, RecommendationDraft
from scout.brief.validate import check_text, fill, validate
from scout.brief.writer import template_draft, write
from scout.models import MarketStats, OutlookOut, SalaryOut, SkillStat


def stats(median=1_450_000):
    sal = SalaryOut(currency="INR", n_total=59, n_disclosed=5, disclosure_share=5 / 59, median=median,
                    p25=1_100_000 if median else None, p75=1_600_000 if median else None,
                    median_ci=(600_000, 1_950_000) if median else None, confidence="Low")
    return MarketStats(role="Data Analyst", where="bangalore", country="in", window_days=30, n_raw=149, n_duplicates=10,
                       n_irrelevant=80, n_postings=59, market_count=201, volume_confidence="Medium",
                       top_employers=[("BlackRock", 2)], salary=sal, outlook=OutlookOut(label="Competitive", score=2, reason="x"),
                       skills=[SkillStat(name="SQL", count=5, share=5 / 59, ci_low=0.03, ci_high=0.18, confidence="Medium")])


def draft(**over):
    d = dict(summary="Across {n_postings} postings, outlook is {outlook_label}.",
             insights=[InsightDraft(topic="demand", text="{market_count} ads."), InsightDraft(topic="compensation", text="Median {salary_median}."),
                       InsightDraft(topic="skills", text="{skill_1} appears in {skill_1_pct}.")],
             recommendation=RecommendationDraft(rationale="Hire for {skill_1}."))
    d.update(over)
    return BriefDraft(**d)


def test_facts_are_formatted_by_python():
    f = build_facts(stats())
    assert f["n_postings"] == "59" and f["salary_median"] == "INR 14.5 lakh" and f["skill_1_pct"] == "8%"
    assert "salary_median" not in build_facts(stats(median=None))


@pytest.mark.parametrize("text,bad", [
    ("Salary is 12 lakh.", True), ("About 40% know SQL", True), ("{n_postings} postings", False),
    ("{made_up} postings", True), ("{skill_1} at {skill_1_pct}", False), ("open { brace", True)])
def test_validator_blocks_invented_numbers_and_keys(text, bad):
    assert bool(check_text(text, build_facts(stats()))) is bad


def test_missing_topic_rejected():
    d = draft(insights=[InsightDraft(topic="demand", text="a {n_postings}")] * 3)
    assert any("missing insight topic" in e for e in validate(d, build_facts(stats())))


def test_template_draft_always_valid_with_and_without_salary():
    for m in (1_450_000, None):
        f = build_facts(stats(m))
        assert validate(template_draft(f), f) == []


def test_llm_good_draft_used(monkeypatch):
    monkeypatch.setattr(llm, "_override", lambda *a, **k: draft())
    d, who, notes = write(build_facts(stats()))
    assert who == "llm" and not notes


def test_llm_lying_draft_retried_then_template(monkeypatch):
    bad = draft(summary="There are 500 postings.")
    monkeypatch.setattr(llm, "_override", lambda *a, **k: bad)
    d, who, notes = write(build_facts(stats()))
    assert who == "template" and len(notes) == 2 and "rejected" in notes[0]


def test_llm_fixes_on_second_try(monkeypatch):
    seq = iter([draft(summary="500 postings"), draft()])
    monkeypatch.setattr(llm, "_override", lambda *a, **k: next(seq))
    assert write(build_facts(stats()))[1] == "llm_retry"


def test_llm_outage_falls_back(monkeypatch):
    def boom(*a, **k):
        raise TimeoutError("down")
    monkeypatch.setattr(llm, "_override", boom)
    d, who, notes = write(build_facts(stats()))
    assert who == "template" and "unavailable" in notes[0]


def test_every_digit_in_final_text_comes_from_facts():
    f = build_facts(stats())
    text = fill(template_draft(f).summary, f)
    digits = {c for c in text if c.isdigit()}
    assert digits <= {c for v in f.values() for c in v}


def test_every_fact_key_has_a_meaning_for_the_writer():
    from scout.brief.facts import describe
    f = build_facts(stats())
    assert [k for k in f if not describe(k)] == []
    assert "NOT the number analysed" in describe("market_count") and "not a salary range" in describe("salary_median_uncertainty_low")


def test_low_confidence_salary_band_is_labelled_indicative():
    from scout.nodes.brief import salary_band
    assert "indicative only" in salary_band(stats())