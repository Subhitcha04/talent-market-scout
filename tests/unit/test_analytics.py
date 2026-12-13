from datetime import datetime, timedelta, timezone

import pytest

from scout.analytics.confidence import bootstrap_median_ci, label_from_n, share_confidence, wilson
from scout.analytics.outlook import hiring_outlook
from scout.analytics.salary import MIN_DISCLOSED, salary_stats
from scout.analytics.skills import count_skills, extract
from scout.models import Posting
from scout.nodes.analyze import BATCH_THRESHOLD, skill_counts


def P(i=1, title="Data Analyst", desc="", lo=None, hi=None, pred="0", company=None, created=None):
    return Posting(id=str(i), title=title, company=company or f"Co{i}", description=desc, salary_min=lo, salary_max=hi,
                   salary_is_predicted=pred == "1", created=created)


def test_wilson_matches_textbook_values():
    lo, hi = wilson(50, 100)
    assert (round(lo, 3), round(hi, 3)) == (0.404, 0.596)
    lo, hi = wilson(0, 10)
    assert lo == 0 and 0.25 < hi < 0.33                               # never a degenerate [0,0] interval
    assert wilson(0, 0) == (0.0, 1.0)


def test_confidence_labels_by_n():
    assert [label_from_n(n) for n in (10, 40, 99, 100)] == ["Low", "Medium", "Medium", "High"]
    assert share_confidence(50, 400) == "High" and share_confidence(5, 20) == "Low"


def test_bootstrap_is_deterministic_and_brackets_median():
    v = [10, 12, 14, 15, 18, 20, 25]
    lo, hi = bootstrap_median_ci(v)
    assert (lo, hi) == bootstrap_median_ci(v) and lo <= 15 <= hi


def test_salary_excludes_predicted_and_needs_minimum():
    ps = [P(i, lo=500_000, hi=700_000) for i in range(MIN_DISCLOSED - 1)] + [P(99, lo=900_000, hi=900_000, pred="1")]
    s = salary_stats(ps, "in")
    assert s.median is None and s.n_disclosed == MIN_DISCLOSED - 1 and "no salary figure" in s.note   # predicted ignored


def test_salary_stats_and_period_conversion():
    ps = [P(i, lo=lo, hi=hi) for i, (lo, hi) in enumerate([(400_000, 600_000), (600_000, 800_000), (700_000, 900_000),
                                                           (50_000, 50_000),      # monthly INR -> 600k/yr
                                                           (1_000_000, 1_400_000)])]
    s = salary_stats(ps, "in")
    assert s.n_disclosed == 5 and s.n_converted == 1 and s.median == 700_000 and s.currency == "INR"
    assert s.p25 <= s.median <= s.p75 and s.median_ci[0] <= s.median <= s.median_ci[1]


def test_implausible_salary_rejected_and_counted():
    s = salary_stats([P(1, lo=3, hi=3)] + [P(i, lo=600_000, hi=600_000) for i in range(2, 8)], "in")
    assert s.n_rejected == 1 and s.n_disclosed == 6


def test_hourly_us_pay_annualised():
    s = salary_stats([P(i, lo=30, hi=30) for i in range(6)], "us")
    assert s.median == 62_400 and s.n_converted == 6


def test_skills_count_once_per_posting_and_merge_spellings():
    ps = [P(1, desc="SQL, sql, SQL again. PowerBI dashboards"), P(2, desc="power bi and Power-BI"), P(3, desc="Tableau")]
    c = count_skills(ps)
    assert c["SQL"] == 1 and c["Power BI"] == 2 and c["Tableau"] == 1


@pytest.mark.parametrize("text,skill,present", [
    ("Strong R and Python", "R", True), ("Our company is the best", "R", False), ("R&D team", "R", False),
    ("JavaScript developer", "Java", False), ("Java and Spring", "Java", True),
    ("MS SQL Server admin", "SQL", False), ("MS SQL Server admin", "SQL Server", True), ("MySQL", "MySQL", True)])
def test_skill_pitfalls(text, skill, present):
    assert (skill in extract(P(desc=text))) is present


def test_batching_gives_identical_counts():
    ps = [P(i, desc="SQL Python Excel" if i % 2 else "Tableau SQL") for i in range(BATCH_THRESHOLD + 150)]
    batched, nb = skill_counts(ps)
    assert nb == 4 and batched == count_skills(ps)


def test_outlook_labels_and_reasons():
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    fresh = [P(i, created=now - timedelta(days=2), company=f"C{i}") for i in range(50)]
    stale = [P(i, created=now - timedelta(days=28), company="BigCo" if i < 20 else f"C{i}") for i in range(50)]
    easy = hiring_outlook(fresh, 40, 0.0, 30, now)
    hard = hiring_outlook(stale, 800, 0.15, 30, now)
    assert easy.label == "Favourable" and hard.label == "Hard to fill"
    assert "800" in hard.reason and hard.signals["top_employer_share"] == 0.4