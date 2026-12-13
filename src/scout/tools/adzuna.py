"""Adzuna client: disk cache -> budget guard -> rate limiter -> retry -> circuit breaker -> per-record parsing.

Call-efficiency rules (your test key allows only 25 live calls):
  * Cache first. A cache hit costs nothing and is what makes reruns free.
  * Page 1 of a search already contains `count`, so there is NO separate "count" call.
  * Two budgets: per-run (default 5) and lifetime (default 25, persisted on disk).
  * Every HTTP attempt counts, retries included, so retries stop when the budget does.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import httpx
from tenacity import RetryError, Retrying, retry_if_exception, stop_after_attempt, wait_exponential_jitter

from scout.config import settings
from scout.errors import AdzunaError, AuthError, BadRequest, BudgetExhausted, InvalidQuery  # noqa: F401 (re-exported)
from scout.preflight import canonical_excludes, canonical_title, validate_query
from scout.models import Posting, SearchPage


class _Retryable(Exception):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


class AdzunaClient:
    def __init__(self, calls_per_run: int | None = None, offline: bool | None = None,
                 cache_dir: Path | None = None, min_interval_s: float | None = None,
                 transport: httpx.BaseTransport | None = None):
        self.calls_per_run = settings.adzuna_calls_per_run if calls_per_run is None else calls_per_run
        self.offline = settings.adzuna_offline if offline is None else offline
        self.cache_dir = Path(cache_dir or settings.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval_s = (60.0 / settings.adzuna_calls_per_minute) if min_interval_s is None else min_interval_s
        self._http = httpx.Client(
            timeout=httpx.Timeout(settings.http_read_timeout_s, connect=settings.http_connect_timeout_s),
            transport=transport,
        )
        self.live_calls_this_run = 0
        self.consecutive_failures = 0
        self._last_call_at = 0.0
        self.log: list[dict[str, Any]] = []       # one record per search -> state.search_log -> run notes

    # ---------- budget ----------
    @property
    def _budget_file(self) -> Path:
        return self.cache_dir / "adzuna_budget.json"

    def lifetime_used(self) -> int:
        try:
            return int(json.loads(self._budget_file.read_text(encoding="utf-8")).get("used", 0))
        except (FileNotFoundError, ValueError):
            return 0

    def _spend(self) -> None:
        """Reserve one live call BEFORE sending it. Reserving first means a crash mid-call cannot undercount."""
        if self.live_calls_this_run >= self.calls_per_run:
            raise BudgetExhausted(f"Per-run Adzuna budget of {self.calls_per_run} live calls is used up.")
        used = self.lifetime_used()
        if used >= settings.adzuna_call_budget:
            raise BudgetExhausted(f"Lifetime Adzuna budget of {settings.adzuna_call_budget} calls is used up.")
        self.live_calls_this_run += 1
        self._budget_file.write_text(json.dumps({"used": used + 1, "limit": settings.adzuna_call_budget}), encoding="utf-8")

    @property
    def calls_left_this_run(self) -> int:
        return max(0, min(self.calls_per_run - self.live_calls_this_run,
                          settings.adzuna_call_budget - self.lifetime_used()))

    # ---------- cache ----------
    def _key(self, params: dict[str, Any]) -> str:
        blob = json.dumps(params, sort_keys=True, default=str)      # sorted so param order never changes the key
        return hashlib.sha256(blob.encode()).hexdigest()[:24]

    def _cache_get(self, key: str) -> dict | None:
        f = self.cache_dir / f"search_{key}.json"
        if not settings.use_cache or not f.exists():
            return None
        if not self.offline and time.time() - f.stat().st_mtime > settings.cache_ttl_s:
            return None                                              # stale (offline mode ignores TTL)
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            return None                                              # corrupt file = miss, never a crash

    def _cache_put(self, key: str, data: dict) -> None:
        (self.cache_dir / f"search_{key}.json").write_text(json.dumps(data), encoding="utf-8")

    # ---------- HTTP ----------
    def _throttle(self) -> None:
        wait = self.min_interval_s - (time.monotonic() - self._last_call_at)
        if wait > 0:
            time.sleep(wait)
        self._last_call_at = time.monotonic()

    def _once(self, url: str, params: dict[str, Any]) -> dict:
        self._spend()                                   # every attempt costs budget
        self._throttle()
        try:
            r = self._http.get(url, params=params)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise _Retryable(f"network error: {type(e).__name__}") from e
        if r.status_code in (401, 403):
            raise AuthError("Adzuna rejected the credentials. Check ADZUNA_APP_ID and ADZUNA_APP_KEY.")
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("Retry-After")
            raise _Retryable(f"HTTP {r.status_code}", float(ra) if ra and ra.isdigit() else None)
        if r.status_code >= 400:
            body = (r.text or "").strip()[:200] or "(empty body)"
            raise AdzunaError(f"Adzuna returned HTTP {r.status_code}: {body}")   # show WHY, not just the code
        try:
            return r.json()
        except ValueError as e:
            raise _Retryable("invalid JSON body") from e

    def _fetch(self, url: str, params: dict[str, Any]) -> dict:
        if self.consecutive_failures >= settings.breaker_threshold:
            raise AdzunaError("Circuit open: too many consecutive Adzuna failures, not calling again this run.")

        def _sleep(secs: float) -> None:
            time.sleep(secs)

        try:
            for attempt in Retrying(
                retry=retry_if_exception(lambda e: isinstance(e, _Retryable)),
                stop=stop_after_attempt(settings.max_retries),
                wait=wait_exponential_jitter(initial=1, max=20),
                sleep=_sleep, reraise=True,
            ):
                with attempt:
                    data = self._once(url, params)
            self.consecutive_failures = 0
            return data
        except _Retryable as e:
            self.consecutive_failures += 1
            raise AdzunaError(f"Adzuna unavailable after retries ({e}).") from e
        except RetryError as e:                                       # defensive; reraise=True normally avoids this
            self.consecutive_failures += 1
            raise AdzunaError("Adzuna unavailable after retries.") from e

    # ---------- public ----------
    def _params(self, what: str, where: str, max_days_old: int | None, what_exclude: str | None,
                distance_km: int | None, title_only: bool) -> dict[str, Any]:
        """Canonical request params. Equivalent queries ("Data Analysts" / "data analyst") produce identical params,
        hence the same cache key, hence ONE live call instead of two."""
        what_c = canonical_title(what)
        params: dict[str, Any] = {"what": what_c, "where": " ".join(where.lower().split()),
                                  "results_per_page": settings.results_per_page}
        if max_days_old:
            params["max_days_old"] = max_days_old        # pass 0 to omit (used by the probe script)
        if settings.adzuna_sort_by:
            params["sort_by"] = settings.adzuna_sort_by
        if what_exclude:
            params["what_exclude"] = canonical_excludes(what_exclude)
        if distance_km:
            params["distance"] = distance_km
        if title_only:
            params["title_only"] = what_c                # UNTESTED against the live API; verify before relying on it
            params.pop("what")
        return params

    def is_cached(self, what: str, where: str, country: str, page: int = 1, max_days_old: int | None = 30,
                  what_exclude: str | None = None, distance_km: int | None = None, title_only: bool = False) -> bool:
        key = self._key({"c": country, "p": page, **self._params(what, where, max_days_old, what_exclude,
                                                                  distance_km, title_only)})
        return self._cache_get(key) is not None

    def cached_count(self, what: str, where: str, country: str, page: int = 1, max_days_old: int | None = 30,
                     what_exclude: str | None = None, distance_km: int | None = None,
                     title_only: bool = False) -> int | None:
        key = self._key({"c": country, "p": page, **self._params(what, where, max_days_old, what_exclude,
                                                                  distance_km, title_only)})
        hit = self._cache_get(key)
        return None if hit is None else int(hit.get("count", 0))

    def search(self, what: str, where: str, country: str, page: int = 1, max_days_old: int = 30,
               what_exclude: str | None = None, distance_km: int | None = None,
               title_only: bool = False) -> SearchPage:
        validate_query(what, where, country)             # junk is rejected here at zero cost, before any budget logic
        params = self._params(what, where, max_days_old, what_exclude, distance_km, title_only)
        key = self._key({"c": country, "p": page, **params})
        source_query = f"{what} | {where} | {country} | p{page}"

        cached = self._cache_get(key)
        from_cache = cached is not None
        if cached is None:
            if self.offline:
                raise BudgetExhausted("Offline mode: this search is not in the cache and live calls are disabled.")
            if not (settings.adzuna_app_id and settings.adzuna_app_key):
                raise AuthError("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set. Copy .env.example to .env.")
            url = f"{settings.adzuna_base_url}/jobs/{country}/search/{page}"
            cached = self._fetch(url, {**params, "app_id": settings.adzuna_app_id,
                                       "app_key": settings.adzuna_app_key})
            self._cache_put(key, cached)                              # secrets are NOT in the cached body

        postings, skipped = [], 0
        for raw in cached.get("results", []):
            try:
                postings.append(Posting.from_adzuna(raw, source_query))
            except Exception:                                         # one bad record must not lose the page
                skipped += 1
        result = SearchPage(count=int(cached.get("count", 0)), page=page, postings=postings, skipped=skipped,
                            from_cache=from_cache, live_calls_left_this_run=self.calls_left_this_run)
        self.log.append({"query": source_query, "count": result.count, "returned": len(postings),
                         "skipped": skipped, "from_cache": from_cache,
                         "live_calls_this_run": self.live_calls_this_run})
        return result