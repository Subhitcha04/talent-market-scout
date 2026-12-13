"""fetch: executes the SearchPlan through the search tool, cache-first, inside a hard call budget.

Division of labour (the point of the design): the planner decides WHAT to search; this node decides HOW MANY calls
that costs, and Python (not a model) enforces it. A model can never overspend the 25-call key.
"""
from __future__ import annotations

import math

from scout.config import settings
from scout.errors import AdzunaError, AuthError, BudgetExhausted, InvalidQuery
from scout.preflight import canonical_title, quote_calls
from scout.state import ScoutState
from scout.tools.adzuna import AdzunaClient
from scout.tools.search_tool import make_search_tool

_client: AdzunaClient | None = None          # tests inject a client here


def get_client() -> AdzunaClient:
    global _client
    if _client is None:
        _client = AdzunaClient()
    return _client


def fetch(state: ScoutState) -> dict:
    plan, client = state["plan"], get_client()
    tool = make_search_tool(client)
    quote = quote_calls(client, plan.title_variants, plan.where, plan.country, plan.max_days_old,
                        plan.target_n, plan.what_exclude)
    out: dict = {"fetch_log": [f"Quote: {quote.message}"], "raw_postings": {}, "market_counts": {}, "warnings": []}
    if settings.dry_run:
        out["fatal"] = f"DRY RUN (0 calls made). {quote.message}"
        return out
    if quote.verdict == "blocked":
        out["warnings"].append(quote.message)
        if not state.get("raw_postings"):
            out["fatal"] = quote.message
        return out
    if quote.verdict == "trimmed":
        out["warnings"].append(quote.message)

    per = settings.results_per_page
    for variant in quote.variants:
        try:
            page, pages_needed = 1, 1
            while page <= pages_needed:
                if len(state.get("raw_postings", {})) + len(out["raw_postings"]) >= settings.max_fetched_postings:
                    break
                call = {"name": "search_jobs", "id": f"{variant}-{page}", "type": "tool_call",
                        "args": {"what": variant, "where": plan.where, "country": plan.country, "page": page,
                                 "max_days_old": plan.max_days_old, "what_exclude": plan.what_exclude}}
                msg = tool.invoke(call)
                res = msg.artifact
                out["fetch_log"].append(f"{variant!r} p{page}: {msg.content}")
                for p in res.postings:
                    out["raw_postings"][p.id] = p
                if res.skipped:
                    out["warnings"].append(f"{res.skipped} malformed record(s) skipped on {variant!r} p{page}")
                if page == 1:
                    out["market_counts"][canonical_title(variant)] = res.count
                    # page 1 doubles as the count probe: only fetch more pages if the market actually has more
                    pages_needed = max(1, math.ceil(min(res.count, plan.target_n) / per))
                if len(res.postings) < per:           # short page = last page; never ask for an empty next one
                    break
                page += 1
        except (BudgetExhausted, InvalidQuery) as e:
            out["warnings"].append(f"Stopped fetching {variant!r}: {e}")
            if not out["raw_postings"] and not state.get("raw_postings"):
                out["fatal"] = str(e)                 # nothing to analyse and no way to get any: stop clearly
            break
        except AuthError as e:
            out["fatal"] = f"Adzuna rejected the credentials: {e}"
            return out
        except AdzunaError as e:
            out["warnings"].append(f"{variant!r} failed after retries: {e}")
    if not out["raw_postings"] and not state.get("raw_postings") and "fatal" not in out:
        out["warnings"].append("No postings could be fetched.")
    return out