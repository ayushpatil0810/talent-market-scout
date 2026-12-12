# Repository Structure, Config & Submission Deliverables

## 1. Exact Repository Layout

```text
talent-market-scout/
├── app/
│   ├── __init__.py
│   ├── config.py                # Settings (.env), LLM factory, retry + fallback helper
│   ├── graph/
│   │   ├── __init__.py
│   │   ├── state.py             # Pydantic models + MarketScoutState TypedDict
│   │   ├── nodes.py             # All 13 LangGraph nodes
│   │   ├── edges.py             # Conditional routers + Send() batch dispatcher
│   │   └── builder.py           # StateGraph assembly + checkpointer + Store
│   ├── tools/
│   │   ├── __init__.py
│   │   └── adzuna.py            # @tool search_adzuna_jobs w/ httpx + tenacity backoff
│   ├── analysis/
│   │   ├── __init__.py
│   │   ├── metrics.py           # Pure Python dedupe, salary math, skill merge, confidence
│   │   └── renderer.py          # MarketBrief -> readable Markdown
│   └── prompts/
│       ├── __init__.py
│       └── templates.py         # All system & user prompt templates
├── api/
│   ├── __init__.py
│   ├── main.py                  # FastAPI lifespan, CORS, and REST endpoints
│   └── schemas.py               # Typed request and response models
├── frontend/
│   ├── package.json
│   ├── package-lock.json
│   ├── index.html
│   ├── tsconfig.json
│   ├── vite.config.ts           # Vite, React, Tailwind CSS, and root .env
│   └── src/                    # Workflow screens, REST client, and evidence drawer
├── scripts/
│   └── generate_samples.py      # Reproducible runner for samples/
├── tests/
│   ├── test_metrics.py          # Pure Python analytics unit tests
│   ├── test_graph_flow.py       # Mocked LangGraph E2E & edge-case tests
│   └── test_api.py              # FastAPI TestClient integration tests
├── samples/
│   ├── clear_data_analyst_bangalore/
│   │   ├── brief.json
│   │   ├── brief.md
│   │   └── run_log.json
│   └── ambiguous_engineer_texas/
│       ├── brief.json
│       ├── brief.md
│       └── run_log.json
├── docs/
│   └── architecture_writeup.md  # 1-page architecture write-up deliverable
├── cli.py                       # Interactive terminal runner
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```

---

## 2. `.env.example` Template

```env
# Choose gemini, openai, or anthropic.
LLM_PROVIDER=openai
PRIMARY_MODEL=gpt-5.4-mini
REASONING_MODEL=gpt-5.4-mini

FALLBACK_PROVIDER=
FALLBACK_MODEL=

GOOGLE_API_KEY=
OPENAI_API_KEY=
ANTHROPIC_API_KEY=

ADZUNA_APP_ID=
ADZUNA_APP_KEY=

MIN_POSTINGS_THRESHOLD=15
MAX_SEARCH_RETRIES=2
BATCH_SIZE=40
SQLITE_DB_PATH=data/checkpoints.sqlite

# Web application
FRONTEND_ORIGIN=http://localhost:5173
VITE_API_BASE_URL=http://localhost:8000
```

The web stack uses FastAPI with Uvicorn and React with Vite, TypeScript, and Tailwind CSS. FastAPI reads the frontend origin for CORS, and Vite reads the public API origin from the repository-root `.env`.

---

## 3. `.gitignore` Essentials

Ensure `.gitignore` ignores:

- `.env`
- `data/*.sqlite*`
- `__pycache__/`, `.pytest_cache/`, `.venv/`, `*.pyc`
- `node_modules/`, `dist/`
- Any confidential assessment PDFs (`*Assessment*.pdf`, `*.pdf`)

---

## 4. Required Deliverables Checklist

### Deliverable 1: Public GitHub Repository

- Clean, meaningful commit history (commit per milestone, not one giant dump).
- `README.md` covering:
  1. What the agent does + Mermaid diagram of the LangGraph graph.
  2. Architecture highlights (why Python handles math & LLM handles extraction).
  3. Setup instructions (`uv` / `pip install -e .`, `.env` setup).
  4. How to run the CLI, FastAPI backend, React frontend, `pytest -v`, and `npm run build`.
  5. Confidence tag thresholds & known limitations.

### Deliverable 2: Two Real Sample Runs (`samples/`)

Run `scripts/generate_samples.py` against the live Adzuna API:

1. `samples/clear_data_analyst_bangalore/`:
   - Request: `"Data Analyst, Bangalore"` (goes straight through HITL #1 without pausing).
   - Files: `brief.json`, `brief.md`, `run_log.json`.
2. `samples/ambiguous_engineer_texas/`:
   - Request: `"Engineer, Texas"` (triggers HITL #1 pause, shows exact questions asked and simulated user answer e.g., `"Senior Software Engineer in Austin, TX, hybrid or remote"`, then resumes and completes).
   - Files: `brief.json`, `brief.md`, `run_log.json`.

### Deliverable 3: 1-Page Write-Up (`docs/architecture_writeup.md`)

Keep it crisp (~500–700 words, readable in 3 minutes) with four exact sections:

1. **Architecture:** Graph topology, typed state design, why math/dedupe/confidence live in Python while LLMs handle reasoning & extraction, and how `Send()` scales past 200 postings.
2. **Human-in-the-Loop:** How `interrupt()` + `Command(resume=...)` + `SqliteSaver` pause and resume on the same `thread_id` (both clarification and plan approval), plus how vague user answers are handled without infinite loops.
3. **Failure Modes (Be Honest):**
   - Adzuna coverage varies by geography and excludes postings from boards not indexed by Adzuna.
   - Disclosed salary bias (employers who disclose pay may skew toward certain bands or pay-transparency states).
   - Cross-board duplicates with slightly reworded titles can slip past exact normalized fingerprints.
   - LLM skill extraction can occasionally miss obscure domain acronyms or conflate adjacent tools.
4. **What's Next:** Multi-source job aggregation (leveraging additional public APIs), embedding-based semantic deduplication, historical trend tracking in a persistent database, and automated prompt/output evaluation suites.

### Deliverable 4: Demo Walkthrough (2–3 Minutes)

Suggested script structure:

- **0:00–0:45:** Show the LangGraph architecture diagram and walk through `state.py` + `builder.py` (state schema, conditional edges, `Send()` fan-out, `LangGraph Store`).
- **0:45–1:45:** Run `"Engineer, Texas"` in the web app. Answer the clarification questions, review the search plan, then show the brief and its **Evidence & Run Trace** drawer.
- **1:45–2:30:** Briefly highlight edge-case defenses (`salary_is_predicted` filtering, retry cap = 2, Python math) and honest limitations.
