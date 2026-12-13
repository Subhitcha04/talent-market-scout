"""Skill extraction. Rule: a skill counts ONCE per posting, spelling variants merge into one canonical name.
Descriptions from Adzuna are truncated (~500 chars), so every count is a LOWER BOUND and the brief says so."""
from __future__ import annotations

import re
from collections import Counter

from scout.models import Posting

SKILLS: dict[str, list[str]] = {
    "SQL": [r"sql(?!\s*server)", r"t-?sql", r"pl/?sql"], "SQL Server": [r"(ms|microsoft)?\s*sql\s*server"],
    "MySQL": [r"mysql"], "PostgreSQL": [r"postgres(ql)?"], "Python": [r"python"], "R": [r"\br\b(?=[\s,/]|$)(?!\s*&)"],
    "Excel": [r"(ms\s*|microsoft\s*)?excel", r"spreadsheets?"], "Power BI": [r"power[\s-]?bi"],
    "Tableau": [r"tableau"], "Looker": [r"looker"], "Qlik": [r"qlik(\s*sense|\s*view)?"],
    "Statistics": [r"statistic(s|al)?"], "Machine Learning": [r"machine[\s-]?learning", r"\bml\b"],
    "ETL": [r"\betl\b", r"data pipelines?"], "AWS": [r"\baws\b", r"amazon web services"],
    "Azure": [r"azure"], "GCP": [r"\bgcp\b", r"google cloud"], "Snowflake": [r"snowflake"],
    "Spark": [r"(py)?spark"], "Hadoop": [r"hadoop"], "Airflow": [r"airflow"], "dbt": [r"\bdbt\b"],
    "Pandas": [r"pandas"], "NumPy": [r"numpy"], "Data Visualization": [r"data[\s-]?visuali[sz]ation", r"dashboards?"],
    "Data Modeling": [r"data[\s-]?model(l)?ing"], "Data Warehousing": [r"data[\s-]?warehous(e|ing)"],
    "A/B Testing": [r"a/?b[\s-]?test(ing)?", r"experimentation"], "Java": [r"\bjava\b(?!\s*script)"],
    "JavaScript": [r"javascript"], "Communication": [r"communication"], "Stakeholder Management": [r"stakeholders?"],
    "Jira": [r"jira"], "Git": [r"\bgit(hub)?\b"], "SAS": [r"\bsas\b"], "VBA": [r"\bvba\b", r"macros?"],
    "Google Analytics": [r"google analytics"], "BigQuery": [r"big[\s-]?query"], "Docker": [r"docker"],
    "Kubernetes": [r"kubernetes|\bk8s\b"], "Terraform": [r"terraform"], "Redis": [r"redis"],
    "FastAPI": [r"fastapi"], "Kafka": [r"kafka"], "Databricks": [r"databricks"], "SAP": [r"\bsap\b"],
}
SOFT = {"Communication", "Stakeholder Management"}        # boilerplate in nearly every ad: not a differentiator
MIN_COUNT = 2                                            # a skill seen in one ad is noise, not a finding
_COMPILED = {name: re.compile("|".join(f"(?:{p})" for p in pats), re.I) for name, pats in SKILLS.items()}


def extract(p: Posting) -> set[str]:
    text = f"{p.title} {p.description}"
    return {name for name, rx in _COMPILED.items() if rx.search(text)}      # a set => once per posting by construction


def count_skills(postings: list[Posting]) -> Counter:
    c: Counter = Counter()
    for p in postings:
        c.update(extract(p))
    return c


def top_skills(counts: Counter, k: int = 10) -> list[tuple[str, int]]:
    return [(n, c) for n, c in counts.most_common() if n not in SOFT and c >= MIN_COUNT][:k]