"""Central settings. Every threshold lives here so it can be justified in one place."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]

# PITFALL: pydantic-settings reads .env into `Settings` but does NOT export it to os.environ. LangChain's Gemini/Groq
# clients read os.environ directly, so without this line the keys in .env are invisible to them ("api_key must be set").
# override=False: a real environment variable always wins over the file.
load_dotenv(ROOT / ".env", override=False)

# Adzuna country codes (path segment of the API). Anything else = unsupported market.
ADZUNA_COUNTRIES = ("gb", "us", "in", "ca", "au", "de", "fr", "nl", "sg", "za", "nz", "br", "mx", "it", "es", "pl", "at", "be", "ch")
AdzunaCountry = Literal["gb", "us", "in", "ca", "au", "de", "fr", "nl", "sg", "za", "nz", "br", "mx", "it", "es", "pl", "at", "be", "ch"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # --- secrets (from .env, never committed) ---
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    google_api_key: str = ""
    groq_api_key: str = ""

    # --- Adzuna client ---
    adzuna_base_url: str = "https://api.adzuna.com/v1/api"
    results_per_page: int = 50
    require_approval: bool = False      # pause before spending live Adzuna calls (the web UI and --approve turn this on)
    dry_run: bool = False               # print the call quote and stop: zero live calls
    # PITFALL: set this a bit BELOW the per-minute cap shown on your Adzuna dashboard.
    adzuna_calls_per_minute: int = 20
    http_connect_timeout_s: float = 5.0
    http_read_timeout_s: float = 15.0
    max_retries: int = 4
    breaker_threshold: int = 3          # consecutive failures before the circuit opens
    cache_dir: Path = ROOT / ".cache"
    cache_ttl_s: int = 24 * 3600
    use_cache: bool = True
    # Two caps on LIVE Adzuna calls. Cache hits are free.
    # 1) per-run: one agent run may spend at most this many (so you can test many times).
    adzuna_calls_per_run: int = 5
    # 2) lifetime: persisted in .cache/adzuna_budget.json, survives restarts. Your test key allows 25.
    adzuna_call_budget: int = 25
    # PITFALL: every HTTP attempt counts, retries included. Offline mode = cache only, zero calls.
    adzuna_offline: bool = False
    # PITFALL (observed live): a request with max_days_old=30 AND sort_by=date returned HTTP 400 with an empty
    # body, while the same request without them returned 200. sort_by stays OFF until proven; we sort/filter
    # by the `created` field client-side instead.
    adzuna_sort_by: str | None = None

    # --- agent budgets ---
    max_tool_calls_per_round: int = 12
    max_clarify_rounds: int = 2
    max_broaden_attempts: int = 2
    min_relevant_postings: int = 40     # Wilson half-width at n=40, p=0.5 is ~15.5 pts
    target_relevant_postings: int = 150
    max_fetched_postings: int = 300
    default_max_days_old: int = 30

    # --- models (check current names/limits on Day 1; they change often) ---
    primary_model: str = "google_genai:gemini-3.5-flash-lite"
    fallback_model: str = "groq:llama-3.3-70b-versatile"


settings = Settings()