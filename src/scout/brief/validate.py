"""Grounding validator. The LLM writes TEMPLATES; this rejects any template that contains a digit outside a {placeholder}
or a placeholder that does not exist in facts. Result: a number can reach the brief only if Python computed it."""
from __future__ import annotations

import re

from scout.brief.schema import BriefDraft

PLACEHOLDER = re.compile(r"\{([a-z0-9_]+)\}")
NUMBER_WORDS = re.compile(r"\b(\d+|\d+[.,]\d+|\d+%)\b")


def check_text(text: str, facts: dict[str, str]) -> list[str]:
    errs = []
    for key in PLACEHOLDER.findall(text):
        if key not in facts:
            errs.append(f"unknown placeholder {{{key}}}")
    bare = PLACEHOLDER.sub("", text)
    if re.search(r"\d", bare):
        errs.append(f"raw digits outside placeholders in: {text!r}")
    if "{" in bare or "}" in bare:
        errs.append(f"malformed braces in: {text!r}")
    return errs


def validate(draft: BriefDraft, facts: dict[str, str]) -> list[str]:
    errs = check_text(draft.summary, facts)
    for ins in draft.insights:
        errs += check_text(ins.text, facts)
    errs += check_text(draft.recommendation.rationale, facts)
    topics = {i.topic for i in draft.insights}
    for need in ("demand", "compensation", "skills"):
        if need not in topics:
            errs.append(f"missing insight topic: {need}")
    return errs


def fill(text: str, facts: dict[str, str]) -> str:
    return PLACEHOLDER.sub(lambda m: facts[m.group(1)], text)