"""CLI: python -m scout.cli "Engineer, Texas"   (pause/resume handled inline)"""
from __future__ import annotations

import argparse
import uuid

from langgraph.types import Command

from scout.graph import build_graph


def run(raw: str, user_id: str = "default", answer_fn=input, auto_yes: bool = False) -> dict:
    graph = build_graph()
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}            # same thread_id = same paused run
    out = graph.invoke({"raw_request": raw, "user_id": user_id}, cfg)
    while out.get("__interrupt__"):
        payload = out["__interrupt__"][0].value
        if payload.get("kind") == "approve_plan":
            print(f"\n? About to spend live Adzuna calls. {payload['quote']['message']}")
            print(f"  Lifetime budget: {payload['budget']['used']}/{payload['budget']['total']} used.")
            ok = auto_yes or answer_fn("  Approve? [y/N]: ").strip().lower() in ("y", "yes")
            out = graph.invoke(Command(resume={"approved": ok}), cfg)
            continue
        answers = {}
        for q in payload["questions"]:
            print(f"\n? {q['text']}")
            for i, o in enumerate(q["options"], 1):
                print(f"   {i}. {o}")
            answers[q["id"]] = answer_fn("  your answer (number, text, or Enter for default): ")
        out = graph.invoke(Command(resume={"answers": answers}), cfg)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    ap.add_argument("--user", default="default")
    ap.add_argument("--approve", action="store_true", help="ask before spending live calls (the second pause)")
    ap.add_argument("--yes", action="store_true", help="with --approve: approve without asking")
    ap.add_argument("--out", help="folder to write brief.json and brief.md into")
    ap.add_argument("--dry-run", action="store_true", help="show the live-call quote and stop (0 calls)")
    a = ap.parse_args()
    if a.dry_run:
        from scout.config import settings
        settings.dry_run = True
    if a.approve:
        from scout.config import settings
        settings.require_approval = True
    out = run(a.request, a.user, auto_yes=a.yes)
    if out.get("fatal"):
        print("\nCannot continue:", out["fatal"])
        return
    print("\nRequest:", out["request"].model_dump())
    print("Plan:", out["plan"].model_dump())
    for line in out.get("fetch_log", []):
        print("Fetch:", line)
    for line in out.get("broaden_log", []):
        print("Broaden:", line)
    if "clean_stats" in out:
        print("Clean:", out["clean_stats"])
    if "stats" in out:
        st = out["stats"]
        sal = st.salary
        print(f"\nSTATS  n={st.n_postings} (market {st.market_count}, volume confidence {st.volume_confidence}, batches {st.batches})")
        print(f"  salary [{sal.currency}/year]: " + (f"median {sal.median:,.0f}  middle50 {sal.p25:,.0f}-{sal.p75:,.0f}  "
              f"CI {sal.median_ci[0]:,.0f}-{sal.median_ci[1]:,.0f}  " if sal.median else "NO FIGURE  ") + f"({sal.n_disclosed}/{sal.n_total} disclose, conf {sal.confidence})")
        print("  note:", sal.note)
        print("  skills:", ", ".join(f"{x.name} {x.count} ({x.share:.0%}, {x.confidence})" for x in st.skills))
        print("  top employers:", st.top_employers)
        print("  outlook:", st.outlook.reason, st.outlook.signals)
        for c in st.caveats:
            print("  caveat:", c)
    if "brief" in out:
        from scout.brief.render import to_markdown
        md = to_markdown(out["brief"])
        print("\n" + md)
        if a.out:
            import pathlib
            d = pathlib.Path(a.out); d.mkdir(parents=True, exist_ok=True)
            (d / "brief.json").write_text(out["brief"].model_dump_json(indent=2), encoding="utf-8")
            (d / "brief.md").write_text(md, encoding="utf-8")
            print(f"Wrote {d / 'brief.json'} and {d / 'brief.md'}")
    for w in out.get("warnings", []):
        print("Warning:", w)
    for line in out.get("assumptions", []):
        print("Assumption:", line)


if __name__ == "__main__":
    main()