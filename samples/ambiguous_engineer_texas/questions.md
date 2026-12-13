# Questions the agent asked: "Engineer, Texas"

The request was ambiguous, so the graph paused once (`interrupt()` in `ask_user`) with two questions, then resumed on the same thread with the answers.

| # | Question | Options offered | Answer given |
|---|---|---|---|
| 1 | "Engineer" could mean several different jobs. Which kind? | Software, Data, Mechanical, Civil, Electrical | Software |
| 2 | Search all of Texas or one city? | Statewide, Houston, San Antonio, Dallas, Fort Worth | Statewide |

Interrupt payload: `{"kind": "clarify", "round": 1, "questions": [{"id": "role", ...}, {"id": "location", ...}]}`.
Resume value: `{"answers": {"role": "Software", "location": "Statewide"}}`. The same questions and answers appear under "Run notes" in `brief.md`.