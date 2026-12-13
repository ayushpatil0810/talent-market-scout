# Talent Market Scout

Talent Market Scout turns a hiring request into a JSON and Markdown market brief using Adzuna job postings. It measures posting demand, salary disclosure and annual pay, requested skills, and hiring employers. The brief includes a hiring outlook, recommendations, and a trace of the evidence and decisions behind the run.

## Setup

Use Python 3.11 or newer and Node.js 22.12 or newer. From the repository root, install the app and test dependencies with `uv sync --locked --extra test` or `python -m pip install -e ".[test]"` in a virtual environment. The Python commands below use `uv run`. With a pip installation, run them from the active environment without `uv run`.

Copy `.env.example` to `.env`. Set `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, and the API key for `LLM_PROVIDER`. Select models for `PRIMARY_MODEL` and `REASONING_MODEL` from that provider. Gemini, OpenAI, and Anthropic are supported. To enable provider fallback, set `FALLBACK_PROVIDER`, `FALLBACK_MODEL`, and its API key. The app stores SQLite checkpoints and preferences in `data/checkpoints.sqlite` by default. For custom web origins, set `FRONTEND_ORIGIN` to the frontend origin and `VITE_API_BASE_URL` to the API origin. Vite reads the same root environment file and exposes only prefixed public configuration to the browser.

## Run the web app

Start the FastAPI backend from the repository root.

```bash
uv run uvicorn api.main:app --reload
```

Start Vite in a second terminal.

```bash
cd frontend
npm ci
npm run dev
```

Open [the web app](http://localhost:5173). Choose a preset or enter your own hiring request. Vague requests pause for clarification, and the plan review lets you edit titles, location, and posting age. Refresh the page to reload the active checkpoint. The brief includes JSON and Markdown downloads. Its audit trail shows raw and analyzed counts, retries, API errors, confidence ceilings, and up to 15 source postings. See the [API contract](docs/07_UI_AND_CLI_SPEC.md) or [local OpenAPI docs](http://localhost:8000/docs).

## Run the CLI and checks

```bash
uv run python cli.py "Data Analyst, Bangalore" --auto-approve
uv run python cli.py "Engineer, Texas" --user-id demo --save-dir outputs/engineer
uv run pytest -v
cd frontend
npm run build
```

The CLI supports the same pauses and saves `brief.json`, `brief.md`, and `run_log.json` when given `--save-dir`.

## Graph

```mermaid
flowchart TD
    Start([Start]) --> Intake[Parse request and load preferences]
    Intake -->|Needs clarification| Clarify[Pause for clarification]
    Clarify --> Refine[Refine request]
    Intake -->|Clear| Plan[Plan search]
    Refine --> Plan --> Approval[Pause for plan approval]
    Approval --> Fetch[Fetch agent]
    Fetch -->|Bound tool calls| Tool[Adzuna tool]
    Tool --> Fetch
    Fetch -->|Done| Dedupe[Deduplicate and filter]
    Dedupe -->|Scarce and retries remain| Broaden[Broaden search]
    Broaden --> Fetch
    Dedupe -->|Postings available| Batches[Send parallel batches of up to 40]
    Batches --> Aggregate[Aggregate metrics in Python]
    Dedupe -->|Empty and retries exhausted| Aggregate
    Aggregate --> Brief[Create and render brief]
    Brief --> Memory[Save explicit user preferences]
    Memory --> End([End])
```

React presents the workflow and calls FastAPI for run and preference data. FastAPI holds one compiled graph per server process, with a `SqliteSaver` and persistent LangGraph Store, and runs graph operations off the event loop. Pydantic validates structured model outputs. LangGraph checkpoints each pause on the same thread and stores explicit currency and work-mode preferences by user ID. Models handle parsing, search planning, extraction, and qualitative synthesis. Python calculates every reported metric, determines evidence counts, and caps confidence. The search has at most two broadening rounds.

## Confidence ceilings

| Dimension | High | Medium | Low |
| --- | --- | --- | --- |
| Demand and skills | 30 or more relevant postings | 10–29 relevant postings | Fewer than 10 relevant postings |
| Compensation | At least 15 usable disclosures and at least 25% disclosure | Below the high ceiling, at least 5 usable disclosures, or at least 3 with at least 10% disclosure | All other cases |

When the second retry expands a local search country-wide, demand and compensation confidence cannot exceed Medium. The brief identifies the broader national coverage.

Pay statistics use annualized posting midpoints. Adzuna predictions are counted separately and excluded from disclosed pay. A recommended band requires at least three usable disclosures. The skill insight reports the number of postings with any extracted skills and uses low confidence when extraction produces no evidence.

Adzuna coverage and pay disclosure vary by market. The relevance filter uses keywords, some reposts can survive exact deduplication, and descriptions may omit or truncate salary and skills. Work mode and seniority inform the query and can be incomplete in the returned postings. Salary annualization uses documented heuristics for API values whose periods are unclear, and currency conversion uses a static FX table. The outlook describes hiring activity in the sample. Candidate supply and time to hire would require separate evidence. See the [architecture write-up](docs/architecture_writeup.md).

## Sample runs

The checked-in samples contain fictional postings and are labeled synthetic. The live runner uses Adzuna and the configured model. It waits for both runs to complete before writing output.

```bash
uv run python -m scripts.generate_samples --output-dir samples/live
uv run python -m scripts.generate_samples --synthetic
```

- [Clear request · Data Analyst, Bangalore](samples/clear_data_analyst_bangalore/brief.md)
- [Ambiguous request · Engineer, Texas](samples/ambiguous_engineer_texas/brief.md)

## Demo walkthrough

1. **0:00–0:45** · Use the graph above with [state.py](app/graph/state.py) and [builder.py](app/graph/builder.py) to show typed state, the two pauses, parallel batches, and preference storage.
2. **0:45–1:45** · In the web app, select **Engineer, Texas**. Enter “Senior Software Engineer in Austin, TX, hybrid or remote.” Review the plan, begin the search, and open **Evidence & Run Trace** when the results appear. Live request latency depends on the providers.
3. **1:45–2:30** · Show the JSON and Markdown downloads, salary prediction exclusions, search retries, and how coverage affects the interpretation.
