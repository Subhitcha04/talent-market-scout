# Talent Market Scout: one-page write-up

**Goal.** Turn a vague hiring request ("Engineer, Texas") into a market brief a recruiter can trust: demand, pay, skills and a hiring outlook, every number traceable to real Adzuna postings.

## Architecture
A LangGraph `StateGraph`: intake -> assess_request -> (ask_user | plan_search) -> approve_plan -> fetch -> clean -> (broaden -> fetch | analyze) -> brief. Two routers live in the graph: *request clear?* and *enough postings?* (enough / thin / broaden, at most 2 broadens).

The core rule is a split of responsibilities: **the model parses language and writes words; Python decides what to ask, how many API calls to spend, and every number.** The writer emits templates with `{placeholders}`; a validator rejects any digit or unknown key, retries once, then falls back to a deterministic template. So a figure reaches the brief only if Python computed it.

State is a typed dict with reducers so retries append instead of overwrite: `raw_postings` merges by id, `fetch_log`, `warnings`, `assumptions` and `qa_log` append. Nodes return only the fields they change.

`search_jobs` is a LangChain `@tool`. In `plan_search` a model with the tool bound (`bind_tools`) proposes the call; code clamps it (same role, place and window as the resolved request, at most 3 exclusion words), it is quoted and shown to the user, and only then does `fetch` run it within a call budget. The model never controls how many live calls are spent.

## Human-in-the-loop
Two pauses, both `interrupt()` with a checkpointer (in-memory in the CLI, SQLite in the web app) and resumed with `Command(resume=...)` on the same `thread_id`.
1. **Clarify**: if the role is vague ("Engineer") or the place ambiguous ("Texas", "Cambridge"), the graph pauses with 1-3 questions. Ambiguity is decided by rules over GeoNames data, not an LLM: free, deterministic, testable. A vague answer falls back to a default that is recorded as an assumption in the run notes.
2. **Approve plan**: before any live call, the user sees the exact quote (live calls needed, cached pages free, calls left) and approves or cancels. Cancelling spends nothing. A fully cached search skips this pause.

On resume LangGraph re-runs the interrupted node from its first line, so nothing expensive or non-deterministic happens before `interrupt()`; the answers arrive as the return value and are merged into state.

## Failure modes (what it still gets wrong)
- **Sample, not market.** For large markets it analyses the top 150 ads in Adzuna's relevance order (126 of 4,071 for Texas), not a random sample. The brief says so, but the bias is real.
- **Pay is thin.** Only 5-10% of ads disclose salary, so salary confidence is usually Low (5 of 59 for Bangalore). Predicted salaries are excluded.
- **Skills are lower bounds.** Adzuna truncates descriptions to about 500 characters, so skills mentioned later are missed.
- **Relevance gate is keyword-based.** It can drop a valid adjacent title or keep a false positive; I checked it by hand on real data but have no labelled evaluation set.
- **Outlook is a heuristic.** Its score (volume, reposts, ad age, employer concentration) is explainable but its weights are not validated against real hiring outcomes.
- **Edges.** Unusual place names, multi-country requests and markets Adzuna does not cover stop with a message rather than a brief. The planner model only tunes wording and exclusions, so it adds little today.

## What's next
A stratified sample across pages and sort orders; a labelled set to measure the relevance gate and skill extractor; parallel batch analysis with the `Send` API (batching above 200 postings is sequential today); long-term preferences (currency) in a LangGraph `Store`; a deployed demo.

## AI assistance
I built this with Claude, ran every step locally, and wrote tests that pin each bug I hit (e.g. Adzuna returns HTTP 400 for `sort_by=date` with `max_days_old`; a writer draft that passed the digit check but mislabelled a number). The README documents the design and its limits.