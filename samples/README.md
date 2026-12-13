# Sample runs

| Folder | Request | Pause? | Files |
|---|---|---|---|
| `clear_data_analyst_bangalore/` | "Data Analyst, Bangalore" | No, goes straight through | `brief.json`, `brief.md` |
| `ambiguous_engineer_texas/` | "Engineer, Texas" | Yes: 2 questions (discipline, scope) | `brief.json`, `brief.md`, `questions.md` |

Both were produced from real Adzuna postings. They regenerate with zero live API calls from the disk cache:
`ADZUNA_OFFLINE=true uv run python -m scout.cli "Data Analyst, Bangalore" --out out/bangalore`