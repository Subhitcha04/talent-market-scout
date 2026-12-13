"""SAFETY NET: no test may ever spend a live Adzuna call (the key has 25 for the whole project).
Every test gets an OFFLINE client by default; tests that need data inject a fake client explicitly."""
import pytest

from scout import llm
from scout.config import settings
from scout.nodes import fetch as fetch_node
from scout.tools.adzuna import AdzunaClient


@pytest.fixture(autouse=True)
def _never_live(monkeypatch, tmp_path_factory):
    monkeypatch.setattr(settings, "adzuna_offline", False)        # a leftover ADZUNA_OFFLINE in your shell must not change test behaviour
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "adzuna_app_id", None)
    monkeypatch.setattr(settings, "adzuna_app_key", None)
    d = tmp_path_factory.mktemp("offline_cache")
    monkeypatch.setattr(fetch_node, "_client", AdzunaClient(offline=True, cache_dir=d))


@pytest.fixture(autouse=True)
def _never_real_llm(monkeypatch):
    """Same idea for model quotas: a test that forgets to fake the LLM fails loudly instead of spending tokens."""
    def _blocked(*a, **k):
        raise RuntimeError("test tried to call a real LLM; set llm._override")
    monkeypatch.setattr(llm, "_override", _blocked)