from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph

from scout.nodes.clarify import ask_user, assess_request
from scout.nodes.intake import intake
from scout.nodes.plan import plan_search
from scout.nodes.analyze import analyze
from scout.nodes.approve import approve_plan
from scout.nodes.brief import brief
from scout.nodes.broaden import broaden
from scout.nodes.clean import clean
from scout.nodes.fetch import fetch
from scout.routers import enough_postings, route_after_approve, route_after_assess, route_after_fetch
from scout.state import ScoutState


# Every custom Pydantic type that is stored in state must be allow-listed, or a future LangGraph blocks it on resume.
_TYPES = ("HiringRequest", "Question", "Issue", "QA", "SearchPlan", "Posting", "SearchPage", "RawRequest",
          "MarketStats", "SalaryOut", "SkillStat", "OutlookOut")
_BRIEF_TYPES = ("MarketBrief", "Insight", "Recommendation", "HiringOutlook", "RunNotes")
SERDE = JsonPlusSerializer(allowed_msgpack_modules=[("scout.models", t) for t in _TYPES] + [("scout.brief.schema", t) for t in _BRIEF_TYPES])


def new_checkpointer() -> MemorySaver:
    return MemorySaver(serde=SERDE)


def new_sqlite_checkpointer(path: str):
    """Durable checkpoints: a run paused for a question or an approval survives a server restart."""
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver
    conn = sqlite3.connect(path, check_same_thread=False)        # PITFALL: FastAPI runs graph calls on worker threads
    return SqliteSaver(conn, serde=SERDE)


def build_graph(checkpointer=None):
    g = StateGraph(ScoutState)
    g.add_node("intake", intake)
    g.add_node("assess_request", assess_request)
    g.add_node("ask_user", ask_user)
    g.add_node("plan_search", plan_search)
    g.add_edge(START, "intake")
    g.add_edge("intake", "assess_request")
    g.add_conditional_edges("assess_request", route_after_assess,
                            {"ask_user": "ask_user", "plan_search": "plan_search", END: END})   # decision 1: clarify or skip
    g.add_edge("ask_user", "assess_request")            # after answers, re-check (catches vague answers)
    g.add_node("fetch", fetch)
    g.add_node("clean", clean)
    g.add_node("broaden", broaden)
    g.add_node("approve_plan", approve_plan)
    g.add_edge("plan_search", "approve_plan")
    g.add_conditional_edges("approve_plan", route_after_approve, {"fetch": "fetch", END: END})
    g.add_conditional_edges("fetch", route_after_fetch, {"clean": "clean", END: END})
    g.add_conditional_edges("clean", enough_postings, {"enough": "analyze", "thin": "analyze", "broaden": "broaden"})
    g.add_node("analyze", analyze)
    g.add_node("brief", brief)
    g.add_conditional_edges("analyze", lambda s: END if s.get("fatal") else "brief", {"brief": "brief", END: END})
    g.add_edge("brief", END)
    g.add_edge("broaden", "fetch")
    # PITFALL: MemorySaver lives in process memory. A paused run is lost if the process restarts (use SQLite in the web app).
    return g.compile(checkpointer=checkpointer or new_checkpointer())