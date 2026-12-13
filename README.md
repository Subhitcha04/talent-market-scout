# Talent Market Scout

A human-in-the-loop **LangGraph** agent that turns a hiring request ("Data Analyst, Bangalore") into a grounded
labour-market brief: demand, pay, skills, a hiring outlook, and an honest account of how reliable each number is.

> **Design rule: the LLM never types a number.** Python computes every figure from real Adzuna postings; the model
> only writes sentence templates with `{placeholders}`, and a validator rejects any draft that contains a digit it did not
> get from Python. Every number in the brief is traceable to a posting.

## Quick start

```bash
uv sync --extra dev
cp .env.example .env            # add ADZUNA_APP_ID/KEY, GOOGLE_API_KEY (and GROQ_API_KEY as fallback)
uv run python -m scout.cli "Engineer, Texas" --dry-run      # shows the live-call cost, spends nothing
uv run python -m scout.cli "Data Analyst, Bangalore" --out samples/my_run
uv run python -m pytest -q                                   # 120+ tests, zero network, zero API quota
```

`ADZUNA_OFFLINE=true` replays everything from the disk cache (0 live calls). Sample outputs are in `samples/`.

## How it works

```mermaid
flowchart LR
  A[intake<br/>LLM parse + rule fallback] --> B[assess_request<br/>rules + GeoNames]
  B -- ambiguous --> C[ask_user<br/>interrupt]
  C --> B
  B -- clear --> D[plan_search]
  D --> E[fetch<br/>budget-quoted tool calls]
  E --> F[clean<br/>dedupe + relevance]
  F -- too few --> G[broaden<br/>max 2]
  G --> E
  F -- enough or thin --> H[analyze<br/>salary, skills, outlook]
  H --> I[brief<br/>LLM wording + validator]
```

| Step | What it does | Who decides |
|---|---|---|
| intake | Parse role/location from free text. If the model is down, a rule parser takes over. | LLM, with fallback |
| assess_request | Detect a vague role ("Engineer"), a state instead of a city, an ambiguous or unknown place. | Rules + GeoNames data (free, deterministic) |
| ask_user | `interrupt()` with 1-3 questions; resumes with `Command(resume=...)` on the same thread. Vague answers fall back to a default and are **recorded as assumptions**. | Human |
| fetch | Runs the plan through a `search_jobs` tool, cache-first, inside a hard call budget. | Python |
| clean | Three-layer dedupe (id, employer repost, near-duplicate title) and a relevance gate (an ad matching the words in its body is not the role). | Python |
| broaden | Wider window, then wider wording; at most twice; each step is logged. | Python |
| analyze | Median / middle 50% / bootstrap CI of **disclosed** salaries, skills counted once per posting, outlook score. Batched above 200 postings. | Python |
| brief | Pydantic `MarketBrief` -> JSON + Markdown. Writer retry, then a deterministic template if the model keeps breaking rules. | LLM words, Python facts |

### Why not an LLM for the clarification step?
Whether a request is ambiguous is a *decision with a right answer* ("Engineer" needs a discipline; "Cambridge" exists in
four countries; "London" does not need a question because it is 21x larger than the next one). Rules over GeoNames data
are free, testable and never hallucinate a city. The model is used where it adds value: parsing messy text and wording.

### Call economy (the API key allows 25 live calls in total)
- Disk cache first; equivalent queries ("Data Analysts" / "data analyst") share one cache key.
- Page 1 doubles as the count probe; later pages are fetched only if the market has them.
- A **quote** (`--dry-run`) states live calls before they happen; plans are trimmed or blocked to fit the budget.
- Per-run cap (5) plus a lifetime cap persisted to `.cache/adzuna_budget.json`; retries count against both.
- Junk queries are rejected before any call; a 4xx is never retried; a circuit breaker stops repeated 5xx.
- The test suite cannot spend a live call: `tests/conftest.py` forces an offline client and blocks real LLM calls.

### Honesty about the data
- Only **employer-stated** pay counts; Adzuna's predicted salaries are excluded. Fewer than 5 disclosed -> no salary figure.
- Every insight carries a confidence (High/Medium/Low) and its `n`. Skill counts are labelled lower bounds
  (Adzuna truncates descriptions to ~500 characters).
- When only the top N of a large market is downloaded, or one employer dominates, the brief says so.
- The hiring outlook is a transparent score (volume, reposts, ad age, employer concentration), not a model opinion.

## Repository layout
```
src/scout/
  graph.py routers.py state.py models.py config.py llm.py cli.py
  geo.py locations.py preflight.py errors.py
  nodes/       intake clarify plan fetch clean broaden analyze brief
  analytics/   salary skills confidence outlook
  brief/       schema facts validate writer render
  tools/       adzuna.py (client) search_tool.py (the @tool)
prompts/       intake.md writer.md
tests/         unit/ graph/ fixtures/   (offline; `conftest.py` is the safety net)
samples/       clear_data_analyst_bangalore/  ambiguous_engineer_texas/
```

## Known limitations
- Statistics describe the **downloaded sample** (default 150 ads, Adzuna's relevance order), not a random sample of the market.
- Pay is thin: typically 5-10% of postings disclose it, so salary results are usually Low confidence.
- The planner model only chooses exclusion words and title wording (clamped by code); locations, windows and the call budget stay rule-bound. Wider wording comes from the broaden ladder.
- One country per run; Adzuna does not cover every market (unsupported places stop with a clear message).
- The CLI uses an in-memory checkpointer; the web app uses SQLite, so a paused run survives a server restart.
- `title_only` search is implemented but unverified against the live API and unused.

## Plan approval and web UI

- **Plan approval (second pause).** With `--approve` (CLI) or always in the web app, Scout quotes the exact number of live Adzuna calls before spending any and waits for a yes. Cached pages cost nothing, so a fully cached search skips the pause. Declining ends the run with zero calls spent.
- **Web UI.** Single page, no build step, with a live stage timeline, clarification and approval cards, and a call-budget ledger.

```
uv sync --extra dev --extra web
uv run uvicorn --factory scout.web.app:create_app --port 8000
```
Open http://127.0.0.1:8000. Runs are checkpointed to `.cache/scout_runs.sqlite` (gitignored); reloading the page resumes a run via the `#run=` link.

## Tool calling

`search_jobs` is a LangChain `@tool`. In `plan_search` a model with the tool **bound** (`bind_tools`) proposes the call; code then clamps it (same role, location, country and window as the resolved request; at most 3 plain exclusion words), the plan is quoted and shown to the user for approval, and only then does `fetch` execute it through the same tool within the call budget. If the model returns nothing usable, or `ADZUNA_OFFLINE=true`, the plan is deterministic. The model never controls how many live calls are spent.