# Talent Market Scout: one-page write-up

**Problem.** Turn a vague hiring request into a market brief a recruiter can trust, using real job postings.

**Approach.** A LangGraph pipeline: intake -> clarify (human-in-the-loop) -> plan -> fetch -> clean -> (broaden) ->
analyze -> brief. The key idea is a strict split of responsibilities. The model parses language and writes words;
Python decides what to ask, how many API calls to spend, and every number. The writer emits templates with placeholders
and a validator rejects any digit or unknown key, so a figure can only reach the brief if Python computed it.

**Decisions I would defend.**
1. *Rule-based ambiguity detection over GeoNames, not an LLM.* It is free, deterministic and testable. "Bangaluru" is
   auto-corrected, "London" is assumed UK (21x larger) and recorded, "Cambridge" asks, "Austen" offers "Austin", "Dubai"
   stops with a clear message. All at zero API cost.
2. *Call economy as a first-class feature.* The test key allows 25 calls, so the client has a cache, canonical cache keys,
   a quote step, per-run and lifetime caps persisted to disk, and tests that cannot make a live call.
3. *Honest statistics.* Disclosed-pay-only medians with a bootstrap interval, no figure under 5 disclosures, Wilson-based
   confidence, lower-bound skill counts, and explicit caveats for sampling and employer concentration.
4. *Graceful degradation everywhere.* Model down -> rule parser / template brief. Budget out -> partial data, clearly
   reported. Thin results -> bounded broadening, then a Low-confidence brief, never a fabricated one.

**What the two runs show.** *Data Analyst, Bangalore:* 201 ads in the market, 149 downloaded, 59 relevant; only 5 state
pay, so the salary is Low confidence and labelled indicative. *Engineer, Texas:* paused twice (discipline, scope);
4071 ads, top 150 downloaded, 126 relevant; one advertiser is 21% of them, which the brief states.

**Bugs caught by running it, not by theory.** Adzuna returns HTTP 400 for `sort_by=date` with `max_days_old`; env keys in
`.env` were invisible to LangChain; a retired Gemini model name; a writer that passed the digit check yet mislabelled a
number (fixed by giving each fact an explicit meaning); sampling bias in a 4071-ad market.

**What I would do next.** An LLM planner for title variants, a stratified sample across pages and sort orders,
SQLite checkpointing with a small web UI, a second approval pause before spending calls, and a labelled evaluation set for
the relevance gate and skill extractor.

**AI assistance.** I built this with Claude, reviewed and ran every step locally, and wrote the tests that pinned each
bug. The README documents the design and its limits.