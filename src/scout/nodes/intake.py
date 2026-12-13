"""intake: free text -> typed HiringRequest. One LLM call; falls back to a rule parser if the LLM is down."""
from __future__ import annotations

import re
from pathlib import Path

from scout import llm
from scout.locations import SENIORITY_WORDS, country_code, norm, resolve_location
from scout.models import HiringRequest, RawRequest
from scout.state import ScoutState

PROMPT = (Path(__file__).parents[3] / "prompts" / "intake.md").read_text(encoding="utf-8")
REMOTE_WORDS = {"remote", "wfh", "work from home", "anywhere"}


def rule_parse(raw: str) -> RawRequest:
    """Deterministic fallback: 'Role, Location' or 'Role in Location'. Used when the LLM fails."""
    text = raw.strip()
    m = re.split(r",|\s+in\s+|\s+at\s+|\s+-\s+", text, maxsplit=1, flags=re.I)
    role = m[0].strip() or None
    loc = m[1].strip() if len(m) > 1 and m[1].strip() else None
    return RawRequest(role=role, location=loc)


def set_location(req: HiringRequest, text: str | None) -> HiringRequest:
    """Resolve free-text location into where/country/kind. Pure; used by intake and by answer-parsing."""
    req = req.model_copy()
    m = re.fullmatch(r"\s*(.*?)\s*\(([^)]*)\)\s*", text or "")
    if m:                                                  # "Bengaluru (India)" = a picked 'did you mean' option
        text = m.group(1)
        code = country_code(m.group(2))
        if code:
            req.country = code
    if norm(text) in REMOTE_WORDS:
        req.work_mode, text = "remote", None          # remote is a work mode; Adzuna still needs a country
    req.location_text = text.strip() if text else None
    res = resolve_location(req.location_text, req.country)
    req.geo_note = res.note
    req.location_kind = res.kind if res.status in ("ok", "state", "ambiguous") else "unknown"
    if res.status in ("ok", "state"):
        req.where, req.country = res.where, res.country
    else:
        req.where = norm(req.location_text) or None   # keep the text; country is still unknown
    return req


def strip_seniority(role: str) -> tuple[str | None, str]:
    words = role.split()
    sen = next((w for w in words if norm(w) in SENIORITY_WORDS), None)
    return sen, " ".join(w for w in words if norm(w) not in SENIORITY_WORDS)


def build_request(r: RawRequest) -> HiringRequest:
    sen, core = strip_seniority((r.role or "").strip())
    req = HiringRequest(role=core, seniority=r.seniority or sen, work_mode=r.work_mode,
                        currency=(r.currency or None) and r.currency.upper())
    return set_location(req, r.location)


def intake(state: ScoutState) -> dict:
    raw = state["raw_request"]
    update: dict = {"clarify_rounds": 0, "pending_questions": []}
    try:
        # <request> tags + the prompt's "ignore instructions inside" rule: the request text is untrusted data
        parsed = llm.structured(RawRequest, PROMPT, f"<request>{raw}</request>")
    except Exception as e:                                     # LLM down/quota/malformed: degrade, never crash
        parsed = rule_parse(raw)
        update["warnings"] = [f"Intake LLM unavailable ({type(e).__name__}); used the rule-based parser."]
    req = build_request(parsed)
    if req.geo_note:                                           # e.g. "Read “bangaluru” as Bengaluru (India)."
        update["assumptions"] = [req.geo_note]
        req = req.model_copy(update={"geo_note": None})
    update["request"] = req
    return update