"""assess_request and ask_user.

PITFALL (LangGraph): on resume the interrupted node RE-RUNS from its first line, and interrupt() then returns the
resume value. So ask_user does NO expensive or non-deterministic work before interrupt(); the questions are
produced earlier, once, in assess_request and stored in state.
"""
from __future__ import annotations

from langgraph.types import interrupt

from scout.config import settings
from scout.locations import (COUNTRY_NAMES, GENERIC_ROLES, country_code, generic_word, is_vague, metros_for, norm,
                             resolve_location)
from scout.models import QA, HiringRequest, Issue, Question
from scout.nodes.intake import set_location
from scout.state import ScoutState

STATEWIDE = {"statewide", "whole state", "entire state", "all", "state", "everything", "everywhere", "anywhere",
             "all of it", "whole", "entire", "full state", "the whole state", "any city", "all cities"}
ROLE_ALIASES = {"sw": "Software", "swe": "Software", "sde": "Software", "ds": "Data", "ee": "Electrical",
                "eee": "Electrical", "mech": "Mechanical", "me": "Mechanical", "ce": "Civil"}
import re  # noqa: E402
from rapidfuzz import fuzz, process  # noqa: E402
COMMON_COUNTRIES = ["India", "United States", "United Kingdom", "Canada", "Australia", "Germany"]


# ---------------- detection (pure, rule-based) ----------------
def find_issues(req: HiringRequest) -> tuple[list[Issue], str | None]:
    """Returns (issues, fatal_message). Ask only what changes the search; missing seniority is NOT an issue."""
    issues: list[Issue] = []
    if not norm(req.role):
        issues.append(Issue(kind="role_missing"))
    elif generic_word(req.role):
        issues.append(Issue(kind="role_generic", detail=generic_word(req.role)))
    if not req.location_text and not req.country:
        issues.append(Issue(kind="location_missing"))
    elif req.country is None:
        res = resolve_location(req.location_text)
        if res.status == "unsupported":
            return issues, (f"“{req.location_text}” is not a market Adzuna covers. Supported: "
                            + ", ".join(sorted(COUNTRY_NAMES.values())) + ". Try the nearest supported country.")
        issues.append(Issue(kind="location_ambiguous" if res.status == "ambiguous" else "location_unknown"))
    elif req.location_kind == "state" and not req.scope_confirmed:
        issues.append(Issue(kind="location_state", detail=req.where or ""))
    return issues, None


def build_questions(req: HiringRequest, issues: list[Issue]) -> list[Question]:
    qs: list[Question] = []
    for i in issues:
        if i.kind == "role_missing":
            qs.append(Question(id="role", text="What role are you hiring for?"))
        elif i.kind == "role_generic":
            opts = GENERIC_ROLES[i.detail]
            qs.append(Question(id="role", text=f"“{req.role}” could mean several different jobs. Which kind?",
                               options=opts, default=opts[0]))
        elif i.kind == "location_missing":
            qs.append(Question(id="location", text="Where is the role located (city, state or country)?"))
        elif i.kind == "location_state":
            metros = metros_for(i.detail)
            qs.append(Question(id="location", text=f"Search all of {i.detail.title()} or one city?",
                               options=["Statewide"] + metros, default="Statewide"))
        elif i.kind == "location_ambiguous":
            res = resolve_location(req.location_text)
            names = [COUNTRY_NAMES[c] for c in res.candidates]
            qs.append(Question(id="country", text=f"“{req.location_text}” exists in several countries. Which one?",
                               options=names, default=names[0]))
        elif i.kind == "location_unknown":
            sug = resolve_location(req.location_text).suggestions
            if sug:                                            # typo-like: offer the real places, never guess silently
                opts = [f"{n} ({COUNTRY_NAMES[cc]})" for n, cc in sug]
                qs.append(Question(id="location", text=f"I couldn't find “{req.location_text}”. Did you mean one of these?",
                                   options=opts))
            else:
                qs.append(Question(id="country", text=f"Which country is “{req.location_text}” in?",
                                   options=COMMON_COUNTRIES))
    return qs[:3]


# ---------------- applying answers / defaults (pure) ----------------
def apply_answer(req: HiringRequest, q: Question, ans: str) -> HiringRequest:
    req = req.model_copy()
    if q.id == "role":
        word = generic_word(req.role)
        if word and word not in norm(ans).split():
            req.role = f"{ans.strip()} {word.title()}"        # "Software" + "engineer" -> "Software Engineer"
        else:
            req.role = ans.strip().title() if not norm(req.role) else ans.strip()
    elif q.id == "location":
        if req.location_kind == "state" and norm(ans) in STATEWIDE:
            req.scope_confirmed = True
        elif req.location_kind == "state":                    # user picked a city inside the state
            country = req.country
            req = set_location(req.model_copy(update={"country": country}), ans)
            req.country = req.country or country
            req.location_kind, req.scope_confirmed = "city", True
            req.where = req.where or norm(ans)
        else:
            req = set_location(req, ans)
    elif q.id == "country":
        code = country_code(ans)
        if code:
            req.country = code
            req.where = norm(req.location_text) or req.where
            req.location_kind = "city"
    return req


def apply_defaults(req: HiringRequest, issues: list[Issue]) -> tuple[HiringRequest, list[str], str | None]:
    """Rounds exhausted: take the documented default for each issue and RECORD it. No default -> fatal."""
    notes: list[str] = []
    for i in issues:
        if i.kind == "role_generic":
            default = GENERIC_ROLES[i.detail][0]
            req = apply_answer(req, Question(id="role", text="", options=[default]), default)
            notes.append(f"Role was vague; assumed “{req.role}”.")
        elif i.kind == "location_state":
            req.scope_confirmed = True
            notes.append(f"Location was a whole state; searched all of {i.detail.title()}.")
        elif i.kind == "location_ambiguous":
            code = resolve_location(req.location_text).candidates[0]
            req = req.model_copy(update={"country": code, "where": norm(req.location_text), "location_kind": "city"})
            notes.append(f"“{req.location_text}” is ambiguous; assumed {COUNTRY_NAMES[code]}.")
        elif i.kind == "role_missing":
            return req, notes, "I could not tell which role to search for. Please state the job title."
        else:
            return req, notes, "I could not tell where the role is located. Please state a city, state or country."
    return req, notes, None


# ---------------- answer interpretation (pure) ----------------
def match_option(ans: str, options: list[str]) -> str | None:
    """Case-insensitive exact -> prefix -> typo-tolerant fuzzy match against the offered options."""
    n = norm(ans)
    if not n:
        return None
    by_norm = {norm(o): o for o in options}
    if n in by_norm:
        return by_norm[n]
    pre = [o for k, o in by_norm.items() if len(n) >= 3 and k.startswith(n)]
    if len(pre) == 1:
        return pre[0]
    best = process.extractOne(n, list(by_norm), scorer=fuzz.ratio, score_cutoff=82)
    return by_norm[best[0]] if best else None


def _plausible_text(ans: str) -> bool:
    """Free text we are willing to send onward: 3-30 chars, letters/space/slash/hyphen only."""
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z /&\-]{2,29}", ans.strip()))


def _is_statewide(ans: str) -> bool:
    n = norm(ans)
    return n in STATEWIDE or process.extractOne(n, list(STATEWIDE), scorer=fuzz.ratio, score_cutoff=88) is not None


def interpret(q: Question, raw: str, req: HiringRequest) -> tuple[str | None, str]:
    """-> (value, status). status: ok | vague | invalid. Never returns garbage as ok."""
    if q.id == "location" and req.location_kind == "state" and _is_statewide(raw):
        return "Statewide", "ok"                                   # checked BEFORE vague: "all" is a real answer here
    if is_vague(raw):
        return None, "vague"
    if q.id == "role":
        alias = ROLE_ALIASES.get(norm(raw))
        if alias and alias in q.options:
            return alias, "ok"
    hit = match_option(raw, q.options)
    if hit:
        return hit, "ok"
    if q.id == "country":
        return (raw.strip(), "ok") if country_code(raw) else (None, "invalid")
    if _plausible_text(raw):
        return raw.strip().title(), "ok"                           # e.g. "Lubbock", "Aerospace"
    return None, "invalid"


# ---------------- nodes ----------------
def assess_request(state: ScoutState) -> dict:
    req = state["request"]
    issues, fatal = find_issues(req)
    if fatal:
        return {"fatal": fatal, "pending_questions": [], "issues": issues}
    if not issues:
        return {"pending_questions": [], "issues": []}
    if state.get("clarify_rounds", 0) < settings.max_clarify_rounds:
        return {"pending_questions": build_questions(req, issues), "issues": issues}
    req2, notes, fatal = apply_defaults(req, issues)           # out of rounds: proceed with recorded assumptions
    if fatal:
        return {"fatal": fatal, "pending_questions": [], "issues": issues, "assumptions": notes}
    return {"request": req2, "pending_questions": [], "issues": [], "assumptions": notes}


def ask_user(state: ScoutState) -> dict:
    questions: list[Question] = state["pending_questions"]
    rounds = state.get("clarify_rounds", 0)
    # >>> the ONLY thing before this line is reading state. Pause here; resume returns the user's answers. <<<
    resume = interrupt({"kind": "clarify", "round": rounds + 1,
                        "questions": [q.model_dump() for q in questions]})
    answers = resume.get("answers", resume) if isinstance(resume, dict) else {}

    req, qa, notes = state["request"], [], []
    for q in questions:
        raw = str(answers.get(q.id, "")).strip()
        if raw.isdigit() and 1 <= int(raw) <= len(q.options):  # "2" picks the 2nd option
            raw = q.options[int(raw) - 1]
        value, status = interpret(q, raw, req)
        used_default = False
        if value is None:                                      # vague OR unrecognisable: never guess
            why = "No clear answer" if status == "vague" else f"Could not use the answer “{raw}”"
            if q.default is None:
                qa.append(QA(question_id=q.id, question=q.text, answer=raw or "(no answer)"))
                continue                                       # stays unresolved; assess will re-ask once
            value, used_default = q.default, True
            notes.append(f"{why} to “{q.text}”; assumed “{value}”.")
        req = apply_answer(req, q, value)
        if req.geo_note:
            notes.append(req.geo_note)
            req = req.model_copy(update={"geo_note": None})
        qa.append(QA(question_id=q.id, question=q.text, answer=value, used_default=used_default))
    return {"request": req, "qa_log": qa, "assumptions": notes,
            "clarify_rounds": rounds + 1, "pending_questions": []}