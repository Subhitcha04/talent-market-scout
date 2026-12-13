# Talent Market Scout

A human-in-the-loop **LangGraph + LangChain** agent that turns a hiring request ("Data Analyst, Bangalore") into an
evidence-backed talent market brief: how many jobs are open, what they pay, which skills employers want, and how hard the
role is to hire. Postings come from the Adzuna API. Output is a Pydantic-validated brief as JSON and Markdown.

> **Design rule: the LLM never types a number.** Python computes every figure from real postings. The model only writes
> sentence templates with `{placeholders}`, and a validator rejects any draft containing a digit or key Python did not supply.
> Every number in a brief is traceable to postings.

Reviewer's shortcut: see **[Requirements map](#requirements-map)** (every item of the assessment, with the file that implements it),
**[Sample runs](#sample-runs)**, and `WRITEUP.md`. The sample runs replay offline with zero API calls.

## Requirements map

| Assessment requirement | Status | Where |
|---|---|---|
| LangGraph `StateGraph` with a typed state schema | Done | `src/scout/graph.py` (`build_graph`), `src/scout/state.py` (`ScoutState`, every field commented) |
| Step 2 pause with `interrupt()` + `Command(resume=...)` | Done | `src/scout/nodes/clarify.py` (`ask_user`); resume in `src/scout/cli.py` and `src/scout/web/app.py` |
| Checkpointer so a paused run resumes on the same thread | Done | `MemorySaver` in CLI; `SqliteSaver` in the web app (`new_sqlite_checkpointer`); `tests/graph/test_approval.py` proves a restart survives |
| Conditional edges: clarify-or-skip | Done | `route_after_assess` in `src/scout/routers.py`, wired in `graph.py` |
| Conditional edges: enough postings or fetch again, max 2 | Done | `enough_postings` (enough / thin / broaden) in `routers.py`; `src/scout/nodes/broaden.py`; cap `max_broaden_attempts = 2` in `config.py` |
| Jobs API as a LangChain `@tool` bound to the model | Done | `search_jobs` in `src/scout/tools/search_tool.py`; bound with `bind_tools` in `src/scout/llm.py::tool_call`, used by `src/scout/nodes/plan.py`; executed by `nodes/fetch.py` |
| Structured output via Pydantic (not parsed from free text) | Done | `src/scout/brief/schema.py` (`MarketBrief`), `src/scout/llm.py::structured` (`with_structured_output`) |
| Brief as JSON **and** Markdown | Done | `src/scout/brief/render.py`; both files in each `samples/` folder |
| Summary, Insights (confidence + n), Recommendations, Hiring outlook, Run notes | Done | `src/scout/brief/schema.py`; thresholds explained under [Method](#method) |
| Batch analysis when >200 postings | Done (sequential) | `BATCH_THRESHOLD = 200` in `src/scout/nodes/analyze.py`; counts merge additively |
| Edge cases (large, niche, vague, bad pay data, API failures) | Done | see [Edge cases](#edge-cases) |
| Two sample runs in `samples/` | Done | `samples/clear_data_analyst_bangalore/`, `samples/ambiguous_engineer_texas/` (includes `questions.md`) |
| `.env.example`, no secrets, assessment PDF not committed | Done | `.env.example`; `.gitignore` excludes `.env`, `.cache/`, `*.sqlite*`, assessment PDFs |
| Good to have: minimal web UI that handles the pause | Done | `src/scout/web/` (FastAPI + one static page) |
| Good to have: second pause, user approves the plan before fetching | Done | `src/scout/nodes/approve.py` (`approve_plan`) |
| Good to have: retries / fallback model for malformed LLM output | Done | Gemini primary, Groq fallback (`llm.py`); writer validate -> retry once -> deterministic template (`brief/writer.py`) |
| Good to have: deployed app | Not done | runs locally |
| Good to have: parallel batches with `Send` | Not done | batching is sequential |
| Stretch: long-term memory with a LangGraph `Store` | Not done | |

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev --extra web
cp .env.example .env        # Windows: copy .env.example .env
# fill in ADZUNA_APP_ID, ADZUNA_APP_KEY, GOOGLE_API_KEY (Gemini); GROQ_API_KEY is an optional fallback
```

```bash
# Web UI (clarifying pause, plan approval, finished brief)
uv run uvicorn --factory scout.web.app:create_app --port 8000      # open http://127.0.0.1:8000

# CLI
uv run python -m scout.cli "Engineer, Texas" --dry-run             # shows the live-call cost, spends nothing
uv run python -m scout.cli "Data Analyst, Bangalore" --approve --out out/bangalore

# Tests: fully offline, cannot spend an Adzuna call or an LLM token
uv run pytest -q                                                    # 139 tests
```

`ADZUNA_OFFLINE=true` replays from the disk cache (`.cache/`) with 0 live calls. Environment variables are listed in `.env.example`;
`PRIMARY_MODEL` (default `google_genai:gemini-3.5-flash-lite`) overrides the model. CLI flags: `--approve`, `--yes`, `--dry-run`, `--out`, `--user`.

## Architecture

```mermaid
flowchart LR
  A[intake<br/>LLM parse + rule fallback] --> B{assess_request<br/>rules + GeoNames}
  B -- ambiguous --> C[ask_user<br/>interrupt 1-3 questions]
  C --> B
  B -- clear --> D[plan_search<br/>tool-bound model, clamped]
  D --> P[approve_plan<br/>interrupt: exact call quote]
  P -- approved --> E[fetch<br/>search_jobs tool, budgeted]
  P -- cancelled --> Z((END))
  E --> F[clean<br/>dedupe + relevance]
  F -- too few --> G[broaden<br/>max 2]
  G --> E
  F -- enough or thin --> H[analyze<br/>pay, skills, outlook]
  H --> I[brief<br/>LLM words + validator]
  I --> Z
```

| Node | Job | Decides |
|---|---|---|
| `intake` | Parse role and place from free text; a rule parser takes over if the model is down | LLM, with fallback |
| `assess_request` | Detect vague role ("Engineer"), state-vs-city, ambiguous or unknown place | Rules over GeoNames (free, deterministic) |
| `ask_user` | `interrupt()` with 1-3 questions; vague answers fall back to a default recorded as an assumption | Human |
| `plan_search` | A model with `search_jobs` bound proposes the call; code clamps it | Model proposes, code disposes |
| `approve_plan` | `interrupt()` showing the exact live-call quote; cancel spends nothing | Human |
| `fetch` | Runs the plan through the `@tool`, cache-first, inside a hard call budget | Python |
| `clean` | Dedupe (id, employer repost, near-duplicate title) and a relevance gate | Python |
| `broaden` | Wider window, then wider wording; at most 2 times, each logged | Python |
| `analyze` | Salary statistics, skill counts, outlook score; batched above 200 postings | Python |
| `brief` | Pydantic `MarketBrief` from templates + facts; validate, retry once, else template | LLM words, Python facts |

### State (`src/scout/state.py`)
A `TypedDict`; reducers make retries append instead of overwrite.

| Field | Reducer | Written by |
|---|---|---|
| `raw_request`, `user_id` | none | input |
| `request` (typed `HiringRequest`) | overwrite | `intake`, `assess_request` |
| `issues`, `pending_questions`, `clarify_rounds` | overwrite | `assess_request` |
| `qa_log` | append | `ask_user` (every question and answer) |
| `assumptions` | append | any node that chose a default; surfaces in run notes |
| `plan` (`SearchPlan`) | overwrite | `plan_search`, `broaden` |
| `raw_postings` | `merge_by_id` (dict union) | `fetch` (broadening adds to the pool) |
| `market_counts` | `merge_dict` | `fetch` (Adzuna's total per query = demand signal) |
| `fetch_log`, `broaden_log`, `warnings` | append | `fetch`, `broaden`, several |
| `postings`, `clean_stats` | overwrite | `clean` (recomputed from `raw_postings`) |
| `stats` (`MarketStats`) | overwrite | `analyze` |
| `brief` (`MarketBrief`) | overwrite | `brief` |
| `fatal` | overwrite | any node that cannot continue; routes to `END` with a clear message |

## Human-in-the-loop

Two pauses, both `interrupt()`, both resumed with `Command(resume=...)` on the same `thread_id`.

1. **Clarify** (`ask_user`). Payload `{"kind": "clarify", "round", "questions": [{id, text, options, default}]}`; resume with `{"answers": {...}}`.
   "Engineer, Texas" asks which discipline and whether to search the whole state or a city (one pause, two questions).
   Maximum 2 rounds. A vague answer ("everything") gets a sensible default recorded in `assumptions`.
2. **Approve plan** (`approve_plan`). Payload `{"kind": "approve_plan", "plan", "quote", "budget"}`; resume with `{"approved": true|false}`.
   Only `True` approves. A fully cached search needs no live call and skips this pause.

LangGraph re-runs the interrupted node from its first line on resume, so both nodes do nothing expensive or non-deterministic before
`interrupt()`. The checkpointer is `MemorySaver` in the CLI and `SqliteSaver` in the web app, so a paused run survives a server
restart (`.cache/scout_runs.sqlite`, gitignored). Tests: `tests/graph/test_clarify.py`, `tests/graph/test_approval.py`, `tests/web/test_app.py`.

## Tool calling and structured output

- `search_jobs` is a LangChain `@tool` (`response_format="content_and_artifact"`): a model sees one short line; Python gets the full `SearchPage`.
- In `plan_search` a model with the tool **bound** (`bind_tools`, `llm.tool_call`) proposes the call. Code then clamps it: same role, location,
  country and date window as the resolved request; at most 3 plain exclusion words. The plan is quoted and shown to the user before `fetch`
  executes it through the same tool. If the model returns nothing usable, or `ADZUNA_OFFLINE=true`, the plan is deterministic.
  The model never controls how many live calls are spent. Tests: `tests/graph/test_plan_tool.py`.
- The brief is produced through Pydantic models (`brief/schema.py`) with `with_structured_output`. The writer emits templates; `brief/validate.py`
  rejects raw digits, unknown placeholders and missing topics; one retry with the errors; then a deterministic template brief (`brief/writer.py`).
  Each fact carries a one-line meaning shown to the model (`brief/facts.py`) after an early bug where a model mislabelled a number that passed the digit check.

## Method

- **Demand**: relevant postings, Adzuna's market total, median ad age, top employers, repost share.
- **Compensation**: only **employer-stated** pay counts (Adzuna's predicted salaries are excluded). Month and hourly figures are converted to annual only
  when the result falls inside a per-country plausibility range (`analytics/salary.py`). Median, middle 50% (p25-p75) and a seeded bootstrap 95% interval for the median.
  Fewer than 5 disclosed salaries -> **no figure**, and the brief says why.
- **Skills**: counted once per posting; alias regexes merge spellings ("Postgres"/"PostgreSQL"); soft skills excluded; a skill must appear in at least 2 ads.
- **Confidence tags** (`analytics/confidence.py`): volume `n >= 100` High, `n >= 40` Medium, else Low (Wilson half-width at p=0.5 is about 10 and 15 points).
  Shares use the Wilson 95% interval half-width: <= 10 points High, <= 16 Medium, else Low. Skill confidence is capped at Medium (counts are lower bounds).
- **Hiring outlook** (`analytics/outlook.py`): a transparent score, not a model opinion. Market volume (>= 500 ads +2, >= 150 +1), repost share (>= 10% +2, >= 4% +1),
  median ad age (>= 60% of the window +1), employer concentration (top employer >= 15% +1). Score 0-1 Favourable, 2-3 Competitive, 4+ Hard to fill. The one-line reason lists the top signals.

## Edge cases

| Case | Handling | Where |
|---|---|---|
| More than 200 postings | Batched and merged (additive counts); download is capped (`max_fetched_postings = 300`) | `nodes/analyze.py`, `config.py` |
| Niche role or small place, few postings | Bounded broadening (30 -> 90 days, wording variants, -> 180 days), then continues and says so | `nodes/broaden.py`, `routers.py` |
| Vague request or vague answer | Rules detect it; defaults are recorded as assumptions; junk input never reaches the API | `nodes/clarify.py`, `geo.py`, `preflight.py` |
| Typos and unsupported places | "Bangaluru" auto-corrected, "Austen" -> "did you mean Austin", "Dubai" stops with a clear message | `geo.py`, `locations.py` |
| Missing or mixed salary data | Predicted pay excluded, unit conversion with plausibility bounds, no figure below 5 disclosures | `analytics/salary.py` |
| API rate limits, timeouts, errors | Retries with jittered backoff (429/5xx/network), 4xx never retried, circuit breaker, auth errors stop clearly | `tools/adzuna.py`, `errors.py` |
| API budget (test key = 25 live calls) | See below | `preflight.py`, `tools/adzuna.py` |
| Malformed LLM output | Retry, fallback model (Groq), then template brief | `llm.py`, `brief/writer.py` |
| Large market sampled, one employer dominates | Brief states both caveats | `nodes/analyze.py` |

## Call economy

Disk cache first; equivalent queries share a key; page 1 doubles as the count probe; a **quote** states live calls before they happen and plans are
trimmed or blocked to fit; per-run cap (5) plus a lifetime cap persisted to `.cache/adzuna_budget.json`; retries count against both; junk queries are
rejected at zero cost. `tests/conftest.py` forces an offline client and blocks real LLM calls in every test.

## Sample runs

Both replay offline: `ADZUNA_OFFLINE=true uv run python -m scout.cli "<request>" --out out/x` (answer the prompts for the Texas one).

| | `samples/clear_data_analyst_bangalore/` | `samples/ambiguous_engineer_texas/` |
|---|---|---|
| Path | Straight through, no pause | Clarify pause: 2 questions (discipline, scope), answered Software + Statewide |
| Market | 201 ads, 149 downloaded, 59 relevant | 4,071 ads, 150 downloaded, 126 relevant |
| Pay | 5 of 59 disclose; median INR 14.5 lakh, **Low** | 7 of 126 disclose; median USD 188,000, **Low** |
| Outlook | Competitive | Hard to fill |
| Caveats | Pay thin | Top-150 sample of a large market; one employer (Elastic) is 21% |

Each folder has `brief.json` and `brief.md`; the Texas folder also has `questions.md` (the questions asked and answers given).

## Known limitations

- Statistics describe the **downloaded sample** (default 150 ads in Adzuna's relevance order), not a random sample of the market.
- Pay is thin (typically 5-10% of ads disclose it), so salary confidence is usually Low. Skill counts are lower bounds (Adzuna truncates descriptions to about 500 characters).
- The relevance gate is keyword-based and was checked by hand on real data, not against a labelled set. The outlook weights are explainable but unvalidated.
- The planner model only tunes wording and exclusions today. One country per run; markets Adzuna does not cover stop with a message.
- Batches are sequential (no `Send`); no long-term memory; not deployed. The CLI uses an in-memory checkpointer.

## Repository layout

```
src/scout/  graph.py routers.py state.py models.py config.py llm.py cli.py geo.py locations.py preflight.py errors.py
  nodes/      intake clarify plan approve fetch clean broaden analyze brief
  analytics/  salary skills confidence outlook
  brief/      schema facts validate writer render
  tools/      adzuna.py (client)  search_tool.py (the @tool)
  web/        app.py (FastAPI + SSE)  static/index.html
prompts/      intake.md writer.md
tests/        unit/ graph/ web/ fixtures/   (offline; conftest.py is the safety net)
samples/      clear_data_analyst_bangalore/  ambiguous_engineer_texas/
```

## AI assistance

Built with Claude as a coding assistant. I ran every step locally and wrote tests that pin each bug found along the way.