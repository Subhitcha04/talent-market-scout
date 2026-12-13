"""The one tool the fetch layer uses. Returns (short text for a model, full SearchPage as an artifact) so a model
never sees 50 raw postings in its context, but Python still receives every one."""
from __future__ import annotations

from langchain_core.tools import tool

from scout.models import SearchPage


def make_search_tool(client):
    @tool(response_format="content_and_artifact")
    def search_jobs(what: str, where: str, country: str, page: int = 1, max_days_old: int = 30,
                    what_exclude: str | None = None):
        """Search live job postings. Cached pages are free; every live call spends a scarce budget."""
        res: SearchPage = client.search(what, where, country, page=page, max_days_old=max_days_old,
                                        what_exclude=what_exclude)
        text = (f"page {res.page}: {len(res.postings)} postings, market total {res.count}, "
                f"{'cache' if res.from_cache else 'LIVE'}, live calls left {res.live_calls_left_this_run}")
        return text, res
    return search_jobs