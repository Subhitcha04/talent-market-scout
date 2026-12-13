# Talent Market Scout: one-page write-up

**What it does.** Turns a hiring request ("Engineer, Texas") into a market brief (demand, pay, skills, hiring outlook) from live Adzuna postings.
Python computes every number and each one traces to postings; the LLM only writes words. Code map and rubric table: `README.md`.

## Architecture

```mermaid
flowchart LR
  A[intake<br/>LLM parse, rule fallback] --> B{assess_request<br/>rules + GeoNames}
  B -- ambiguous --> C[/ask_user<br/>PAUSE 1: interrupt/]
  C --> B
  B -- clear --> D[plan_search<br/>tool-bound model, clamped]
  D --> P[/approve_plan<br/>PAUSE 2: interrupt/]
  P -- cancel --> Z((END))
  P -- approve --> E[fetch<br/>search_jobs tool, call budget]
  E --> F[clean<br/>dedupe + relevance]
  F -- too few, max 2x --> G[broaden]
  G --> E
  F -- enough or thin --> H[analyze<br/>pay, skills, outlook]
  H --> I[brief<br/>templates + validator]
  I --> Z
  classDef pause fill:#fde68a,stroke:#b45309,color:#000
  class C,P pause
```

Text form: `intake -> assess_request -> (ask_user | plan_search) -> approve_plan -> fetch -> clean -> (broaden -> fetch | analyze) -> brief`.
Two routers decide in the graph: *request clear?* (`route_after_assess`) and *enough postings?* (`enough_postings`: enough / thin / broaden; after 2 broadens it continues and the brief says so).

**Why this shape.** The model parses language and writes words. Python decides what to ask, how many API calls to spend, and every figure.
The writer emits templates with `{placeholders}`; a validator rejects any raw digit or unknown key, retries once, then falls back to a deterministic template brief.

**State** is a typed dict with reducers so retries append instead of overwrite: `raw_postings` merges by id; `qa_log`, `assumptions`, `fetch_log`, `warnings` append; `fatal` routes to a clear stop.
`search_jobs` is a LangChain `@tool`. In `plan_search` a model with the tool bound (`bind_tools`) proposes the call, code clamps it (same role, place and window; at most 3 exclusion words),
the user approves it, and `fetch` runs it inside a call budget (per-run cap 5, lifetime cap 25, cache first).

## Human-in-the-loop
Two `interrupt()` pauses, resumed with `Command(resume=...)` on the same `thread_id` (`MemorySaver` in the CLI, `SqliteSaver` in the web app, so a paused run survives a restart).
1. **Clarify**: a vague role ("Engineer") or ambiguous place ("Texas", "Cambridge") pauses with 1-3 questions. Rules over GeoNames data decide ambiguity, not an LLM (free, deterministic, testable). A vague answer falls back to a default recorded as an assumption in the run notes.
2. **Approve plan**: before any live call the user sees the exact quote (calls needed, cached pages free, calls left) and approves or cancels. Cancelling spends nothing.

On resume LangGraph re-runs the interrupted node from its first line, so nothing expensive or non-deterministic happens before `interrupt()`.

## Failure modes (what it still gets wrong)
- **Sample, not market.** Large markets are analysed from the top 150 ads in Adzuna's relevance order (126 relevant of 4,071 for Texas). The brief says so; the bias is real.
- **Pay is thin.** 5-10% of ads disclose salary (5 of 59 for Bangalore), so salary confidence is usually Low. Predicted salaries are excluded; under 5 disclosures gives no figure.
- **Skills are lower bounds.** Adzuna truncates descriptions to about 500 characters.
- **Relevance gate is keyword-based.** It can drop a valid adjacent title or keep a false positive. Checked by hand on real data, no labelled set.
- **Outlook is a heuristic.** The score (volume, reposts, ad age, employer concentration) is explainable, but its weights are not validated against hiring outcomes.
- **Narrow edges.** Unusual place names, multi-country requests and markets Adzuna does not cover stop with a message. The planner model only tunes wording and exclusions, so it adds little today.

## What's next
Stratified sampling across pages and sort orders; a labelled set to measure the relevance gate and skill extractor; parallel batch analysis with the `Send` API (batching above 200 postings is sequential today); long-term preferences such as currency in a LangGraph `Store`; a deployed demo.

*AI assistance: built with Claude; I ran every step locally and wrote tests that pin each bug found (for example, Adzuna returns HTTP 400 for `sort_by=date` with `max_days_old`).*