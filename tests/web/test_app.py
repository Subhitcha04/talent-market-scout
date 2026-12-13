import time

import httpx
import pytest
from fastapi.testclient import TestClient

from fakes import FakeAdzuna
from scout import llm
from scout.config import settings
from scout.models import RawRequest
from scout.nodes import fetch as fetch_node
from scout.tools import adzuna
from scout.tools.adzuna import AdzunaClient
from scout.web.app import create_app


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "adzuna_app_id", "id")
    monkeypatch.setattr(settings, "adzuna_app_key", "key")
    monkeypatch.setattr(adzuna.time, "sleep", lambda s: None)
    fake = FakeAdzuna(total=120, good=100)
    monkeypatch.setattr(fetch_node, "_client", AdzunaClient(cache_dir=tmp_path / "c", min_interval_s=0, transport=httpx.MockTransport(fake)))
    table = {"Engineer, Texas": RawRequest(role="Engineer", location="Texas")}
    monkeypatch.setattr(llm, "_override", lambda schema, s, u: table.get(u.removeprefix("<request>").removesuffix("</request>"),
                                                                         RawRequest(role="Data Analyst", location="Bangalore")))
    app = create_app(db_path=str(tmp_path / "runs.sqlite"))
    return TestClient(app), fake, tmp_path


def wait(client, rid, want, timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = client.get(f"/api/runs/{rid}").json()
        if s["status"] in want:
            return s
        time.sleep(0.05)
    raise AssertionError(f"timed out; last status {s['status']}")


def test_index_and_budget(web):
    c, _, _ = web
    assert "Talent Market Scout" in c.get("/").text
    assert c.get("/api/budget").json()["total"] == settings.adzuna_call_budget


def test_full_run_with_approval(web):
    c, fake, _ = web
    rid = c.post("/api/runs", json={"request": "Data Analyst, Bangalore"}).json()["id"]
    s = wait(c, rid, {"waiting"})
    assert s["interrupt"]["kind"] == "approve_plan" and s["interrupt"]["quote"]["live_max"] == 3 and fake.requests == []
    assert c.post(f"/api/runs/{rid}/resume", json={"approved": True}).status_code == 200
    s = wait(c, rid, {"done"})
    assert s["brief"]["hiring_outlook"]["label"] and s["stats"]["n_postings"] == 100 and len(fake.requests) == 3
    assert "# Talent Market Brief" in c.get(f"/api/runs/{rid}/brief.md").text


def test_clarify_then_approve(web):
    c, fake, _ = web
    rid = c.post("/api/runs", json={"request": "Engineer, Texas"}).json()["id"]
    s = wait(c, rid, {"waiting"})
    assert s["interrupt"]["kind"] == "clarify" and [q["id"] for q in s["interrupt"]["questions"]] == ["role", "location"]
    c.post(f"/api/runs/{rid}/resume", json={"answers": {"role": "1", "location": "1"}})
    s = wait(c, rid, {"waiting"})
    assert s["interrupt"]["kind"] == "approve_plan" and s["request"]["role"] == "Software Engineer"


def test_decline_spends_nothing(web):
    c, fake, _ = web
    rid = c.post("/api/runs", json={"request": "Data Analyst, Bangalore"}).json()["id"]
    wait(c, rid, {"waiting"})
    c.post(f"/api/runs/{rid}/resume", json={"approved": False})
    s = wait(c, rid, {"done"})
    assert "cancelled" in s["fatal"] and fake.requests == []


def test_resume_guards(web):
    c, _, _ = web
    assert c.post("/api/runs/nope/resume", json={}).status_code == 404
    rid = c.post("/api/runs", json={"request": "Data Analyst, Bangalore"}).json()["id"]
    wait(c, rid, {"waiting"})
    c.post(f"/api/runs/{rid}/resume", json={"approved": True})
    wait(c, rid, {"done"})
    assert c.post(f"/api/runs/{rid}/resume", json={"approved": True}).status_code == 409      # nothing is waiting any more
    assert c.post("/api/runs", json={"request": "x"}).status_code == 422                       # too short


def test_event_stream_replays_and_ends(web):
    c, _, _ = web
    rid = c.post("/api/runs", json={"request": "Data Analyst, Bangalore"}).json()["id"]
    wait(c, rid, {"waiting"})
    body = c.get(f"/api/runs/{rid}/events").text
    assert "event: step" in body and "event: interrupt" in body and body.rstrip().endswith("data: {}")
    assert "approve_plan" in body


def test_run_survives_a_server_restart(web, monkeypatch):
    c, fake, tmp = web
    rid = c.post("/api/runs", json={"request": "Data Analyst, Bangalore"}).json()["id"]
    wait(c, rid, {"waiting"})
    c2 = TestClient(create_app(db_path=str(tmp / "runs.sqlite")))                # brand-new app, same SQLite file
    assert c2.get(f"/api/runs/{rid}").json()["status"] == "waiting"
    c2.post(f"/api/runs/{rid}/resume", json={"approved": True})
    assert wait(c2, rid, {"done"})["brief"]


def test_second_search_gets_a_fresh_per_run_cap(tmp_path):
    """Regression: the client is a process singleton; the per-run counter must reset for every new search."""
    from scout.nodes.fetch import get_client
    c = TestClient(create_app(db_path=str(tmp_path / "r.sqlite")))
    get_client().live_calls_this_run = 99
    c.post("/api/runs", json={"request": "Data Analyst, Bangalore"})
    assert get_client().live_calls_this_run == 0