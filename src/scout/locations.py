"""Deterministic location + role helpers. Rules run BEFORE any LLM so ambiguity detection is testable and free."""
from __future__ import annotations

from dataclasses import dataclass, field

from scout import geo
from scout.config import ADZUNA_COUNTRIES

COUNTRY_WORDS = {"india": "in", "in": "in", "usa": "us", "us": "us", "united states": "us", "america": "us",
                 "uk": "gb", "united kingdom": "gb", "england": "gb", "gb": "gb", "canada": "ca", "australia": "au",
                 "germany": "de", "france": "fr", "netherlands": "nl", "singapore": "sg", "south africa": "za",
                 "new zealand": "nz", "brazil": "br", "mexico": "mx", "italy": "it", "spain": "es", "poland": "pl",
                 "austria": "at", "belgium": "be", "switzerland": "ch"}
COUNTRY_NAMES = {"in": "India", "us": "United States", "gb": "United Kingdom", "ca": "Canada", "au": "Australia",
                 "de": "Germany", "fr": "France", "nl": "Netherlands", "sg": "Singapore", "za": "South Africa",
                 "nz": "New Zealand", "br": "Brazil", "mx": "Mexico", "it": "Italy", "es": "Spain", "pl": "Poland",
                 "at": "Austria", "be": "Belgium", "ch": "Switzerland"}

# alias -> (adzuna `where`, country)
CITIES: dict[str, tuple[str, str]] = {
    "bangalore": ("bangalore", "in"), "bengaluru": ("bangalore", "in"), "bangaluru": ("bangalore", "in"),
    "blr": ("bangalore", "in"), "pune": ("pune", "in"), "mumbai": ("mumbai", "in"), "delhi": ("delhi", "in"),
    "new delhi": ("delhi", "in"), "hyderabad": ("hyderabad", "in"), "chennai": ("chennai", "in"),
    "coimbatore": ("coimbatore", "in"), "kolkata": ("kolkata", "in"), "gurgaon": ("gurgaon", "in"),
    "noida": ("noida", "in"), "austin": ("austin", "us"), "dallas": ("dallas", "us"), "houston": ("houston", "us"),
    "san antonio": ("san antonio", "us"), "new york": ("new york", "us"), "nyc": ("new york", "us"),
    "san francisco": ("san francisco", "us"), "sf": ("san francisco", "us"), "seattle": ("seattle", "us"),
    "chicago": ("chicago", "us"), "boston": ("boston", "us"), "manchester": ("manchester", "gb"),
    "edinburgh": ("edinburgh", "gb"), "aberdeen": ("aberdeen", "gb"), "berlin": ("berlin", "de"),
    "munich": ("munich", "de"), "amsterdam": ("amsterdam", "nl"), "singapore": ("singapore", "sg"),
    "toronto": ("toronto", "ca"), "vancouver": ("vancouver", "ca"), "sydney": ("sydney", "au"),
    "melbourne": ("melbourne", "au"),
}
# Regions outside the US (GeoNames data has no region names); US states come from geo.py
STATES = {"tx": "texas", "karnataka": "karnataka", "maharashtra": "maharashtra", "tamil nadu": "tamil nadu"}
STATE_COUNTRY = {"texas": "us", "karnataka": "in", "maharashtra": "in", "tamil nadu": "in"}
STATIC_METROS = {"karnataka": ["Bangalore"], "maharashtra": ["Mumbai", "Pune"], "tamil nadu": ["Chennai", "Coimbatore"]}
UNSUPPORTED = {"uae", "bangladesh", "pakistan", "china", "japan", "saudi arabia", "nigeria", "kenya"}   # country words


def metros_for(state: str) -> list[str]:
    return geo.state_metros(state) or STATIC_METROS.get(norm(state), [])


SENIORITY_WORDS = {"senior", "sr", "sr.", "junior", "jr", "jr.", "lead", "staff", "principal", "entry", "entry-level"}
GENERIC_ROLES = {
    "engineer": ["Software", "Data", "Mechanical", "Civil", "Electrical"],
    "manager": ["Product", "Project", "Sales", "Operations", "HR"],
    "analyst": ["Data", "Business", "Financial", "Security"],
    "developer": ["Software", "Web", "Mobile", "Data"],
    "designer": ["UX/UI", "Graphic", "Product", "Interior"],
    "consultant": ["Management", "IT", "Finance"],
    "associate": ["Sales", "Customer Support", "Marketing"],
    "executive": ["Sales", "Marketing", "Business Development"],
    "specialist": ["Marketing", "HR", "IT Support"],
    "technician": ["Electrical", "IT", "Mechanical"],
    "administrator": ["Systems", "Database", "Office"],
}
VAGUE = {"", "any", "anything", "idk", "i dont know", "i don't know", "whatever", "you decide", "dont care",
         "don't care", "not sure", "no preference", "either", "all", "na", "n/a", "?"}


@dataclass
class Resolution:
    status: str                      # ok | state | ambiguous | unsupported | unknown | missing
    where: str | None = None
    country: str | None = None
    kind: str = "unknown"
    candidates: list[str] = field(default_factory=list)   # country codes for ambiguous (biggest first)
    suggestions: list[tuple[str, str]] = field(default_factory=list)   # (name, country) 'did you mean'
    note: str | None = None                                # assumption to record in the run notes
    country_name: str | None = None                        # for unsupported


def norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace(".", "").replace(",", " ").split())


def country_code(name: str) -> str | None:
    n = norm(name)
    if n in COUNTRY_WORDS:
        return COUNTRY_WORDS[n]
    for code, full in COUNTRY_NAMES.items():
        if norm(full) == n:
            return code
    return None


def resolve_location(text: str | None, country_hint: str | None = None) -> Resolution:
    """Verified spellings first (cheap, proven to work with Adzuna), then the GeoNames resolver for everything else."""
    t = norm(text)
    if not t:
        return Resolution("missing")
    if t in UNSUPPORTED:
        return Resolution("unsupported", country_name=t.title())
    if t in CITIES:
        where, c = CITIES[t]
        return Resolution("ok", where, c, "city")
    if t in COUNTRY_WORDS:
        return Resolution("ok", "", COUNTRY_WORDS[t], "country")       # whole country: no `where`
    st = STATES.get(t)
    if st:
        return Resolution("state", st, STATE_COUNTRY[st], "state")
    us = geo.resolve_state(t)
    if us and not (country_hint and country_hint != "us"):
        return Resolution("state", us[0], "us", "state")
    parts = t.split()                                                  # "Pune India" / "Hyderabad, India"
    for n in (2, 1):
        tail = " ".join(parts[-n:])
        if len(parts) > n and tail in COUNTRY_WORDS:
            head = " ".join(parts[:-n])
            r = resolve_location(head, COUNTRY_WORDS[tail])
            if r.status in ("ok", "state"):
                return r
            return Resolution("ok", head, COUNTRY_WORDS[tail], "city")  # user vouched for the country
    g = geo.resolve(t, country_hint)
    if g.status in ("ok", "ok_assumed"):
        return Resolution("ok", g.where, g.country, "city", note=g.note)
    if g.status == "ambiguous":
        return Resolution("ambiguous", t, None, "city", [p.country for p in g.candidates])
    if g.status == "unsupported":
        return Resolution("unsupported", country_name=g.unsupported_country)
    return Resolution("unknown", t, country_hint, "unknown", suggestions=[(p.name, p.country) for p in g.suggestions])


def split_role(role: str) -> tuple[str | None, str]:
    """('senior', 'engineer') from 'Senior Engineer'. Seniority words are removed from the title core."""
    words = norm(role).split()
    sen = next((w for w in words if w in SENIORITY_WORDS), None)
    core = " ".join(w for w in words if w not in SENIORITY_WORDS)
    return sen, core


def generic_word(role: str) -> str | None:
    _, core = split_role(role)
    return core if core in GENERIC_ROLES else None


def is_vague(answer: str | None) -> bool:
    return norm(answer) in VAGUE