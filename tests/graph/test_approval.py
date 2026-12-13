"""The second pause: approve what a plan will cost BEFORE any live call."""
import uuid

import httpx
import pytest
from langgraph.types import Command

from fakes import FakeAdzuna
from scout import llm
from scout.config import settings
from scout.graph import build_graph, new_checkpointer
from scout.models import RawRequest
from scout.nodes import fetch as fetch_node
from scout.tools import adzuna
from scout.tools.adzuna import AdzunaClient


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "adzuna_app_id", "id")
    monkeypatch.setattr(settings, "adzuna_app_key", "key")
    monkeypatch.setattr(settings, "adzuna_call_budget", 25)
    monkeypatch.setattr(settings, "require_approval", True)
    monkeypatch.setattr(adzuna.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "_override", lambda schema, s, u: RawRequest(role="Data Analyst", location="Bangalore"))
    fake = FakeAdzuna(total=120, good=100)

    def client():
        c = AdzunaClient(cache_dir=tmp_path, min_interval_s=0, transport=httpx.MockTransport(fake))
        monkeypatch.setattr(fetch_node, "_client", c)
        return c
    return client, fake


def start():
    g = build_graph(new_checkpointer())
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    return g, cfg, g.invoke({"raw_request": "Data Analyst, Bangalore"}, cfg)


def test_pauses_with_a_quote_and_spends_nothing_until_approved(setup):
    client, fake = setup
    c = client()
    g, cfg, out = start()
    v = out["__interrupt__"][0].value
    assert v["kind"] == "approve_plan" and v["quote"]["live_max"] == 3 and v["budget"]["total"] == 25
    assert fake.requests == [] and c.live_calls_this_run == 0                       # nothing spent while waiting
    out = g.invoke(Command(resume={"approved": True}), cfg)
    assert len(fake.requests) == 3 and out["brief"] and any("approved up to 3" in a for a in out["assumptions"])


def test_decline_makes_zero_calls_and_ends_cleanly(setup):
    client, fake = setup
    client()
    g, cfg, out = start()
    out = g.invoke(Command(resume={"approved": False}), cfg)
    assert fake.requests == [] and "cancelled" in out["fatal"] and "brief" not in out


def test_no_pause_when_everything_is_cached(setup):
    client, fake = setup
    client()
    g, cfg, out = start()
    g.invoke(Command(resume={"approved": True}), cfg)
    n = len(fake.requests)
    client()                                                                   # fresh client, warm cache
    _, _, again = start()
    assert "__interrupt__" not in again and len(fake.requests) == n and again["brief"]


def test_malformed_resume_counts_as_decline(setup):
    client, fake = setup
    client()
    g, cfg, out = start()
    out = g.invoke(Command(resume={"approved": "yes please"}), cfg)             # only a real True approves
    assert fake.requests == [] and "cancelled" in out["fatal"]


def test_sqlite_checkpoint_survives_a_restart(setup, tmp_path):
    from scout.graph import new_sqlite_checkpointer
    client, fake = setup
    client()
    db = str(tmp_path / "runs.sqlite")
    cfg = {"configurable": {"thread_id": "t-1"}}
    g1 = build_graph(new_sqlite_checkpointer(db))
    assert g1.invoke({"raw_request": "Data Analyst, Bangalore"}, cfg)["__interrupt__"]
    g2 = build_graph(new_sqlite_checkpointer(db))                              # "new process": new graph, same file
    out = g2.invoke(Command(resume={"approved": True}), cfg)
    assert out["brief"] and len(fake.requests) == 3