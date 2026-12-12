# Master Build Guide for AI Coding Agent

## Mission
Build the **Talent Market Scout Agent** — a production-grade, human-in-the-loop (HITL) LangGraph + LangChain agent that converts a hiring request into an evidence-backed talent market brief (JSON + Markdown).

This documentation pack (`docs/00` through `docs/09`) is your complete source of truth. Follow it strictly so the finished repository is modular, type-safe, crash-proof, and easy to explain line-by-line during a live technical walkthrough.

---

## Core Engineering Principles (Non-Negotiable)
1. **LLM for Reasoning & Extraction; Python for Math & Control Flow:**
   - NEVER let an LLM compute medians, quartiles (P25/P75), disclosure percentages, posting counts, or deduplication.
   - All statistical math, salary normalization, deduplication, and confidence ceiling calculations MUST happen in pure Python (`app/analysis/metrics.py`).
   - Every number in the final `MarketBrief` MUST trace directly back to `deduped_postings`.
2. **Explicit LangGraph Architecture:**
   - Use `langgraph.graph.StateGraph` with a strictly typed `MarketScoutState` (`TypedDict`).
   - Use `langgraph.types.interrupt()` for human-in-the-loop pauses and resume via `Command(resume=...)` on the same `thread_id`.
   - Use a checkpointer (`SqliteSaver` for app/UI persistence, `MemorySaver` for tests) and `InMemoryStore` / `SqliteStore` (`LangGraph Store`) for cross-run user preferences (currency, work mode).
   - Use `langgraph.types.Send` for parallel batch analysis when analyzing postings.
3. **Structured Output Only:**
   - Every LLM call that produces structured data MUST use `.with_structured_output(PydanticModel)`.
   - NEVER parse free-form LLM text with regex or `json.loads()` as the primary path.
   - Wrap structured LLM chains with `.with_retry()` and `.with_fallbacks([fallback_llm])`.
4. **Zero-Crash Edge-Case Resilience:**
   - Never raise uncaught exceptions from tools or nodes on API errors, 429 rate limits, timeouts, 0 postings, >200 postings, missing salaries, or vague user answers.
   - Never allow infinite loops: clarification happens at most once (`clarify_user_node` -> `refine_request_node`, never looping back), and search broadening is hard-capped at `retry_count < 2`.
5. **Security & Hygiene:**
   - Load all secrets via `pydantic-settings` from `.env`.
   - NEVER hardcode or commit API keys.
   - Include `.env.example` and `.gitignore`.

---

## Tech Stack
- **Language:** Python 3.11+
- **Orchestration:** `langgraph>=0.3.0`, `langchain>=0.3.0`, `langchain-core>=0.3.0`
- **LLM Providers (Configurable via `.env`):** `langchain-google-genai` (Gemini) and/or `langchain-openai` / `langchain-anthropic` (supports primary + fallback provider)
- **Data Validation & Settings:** `pydantic>=2.7`, `pydantic-settings>=2.2`
- **HTTP & Retries:** `httpx>=0.27`, `tenacity>=8.3`
- **Checkpointer / Persistence:** `langgraph-checkpoint-sqlite` (with `MemorySaver` fallback)
- **Web API (`api/`):** FastAPI with Uvicorn, REST endpoints, and one compiled graph per lifespan
- **Web UI (`frontend/`):** React, Vite, TypeScript, Tailwind CSS, `react-markdown`, and `remark-gfm`
- **Testing:** `pytest>=8.0`, `pytest-asyncio`, `respx` (for mocking `httpx`)

---

## Recommended Build Order
Execute in this exact sequence, running tests after each milestone:

1. **Scaffold & Config (`docs/09_REPO_STRUCTURE_AND_DELIVERABLES.md`)**
   - Create folder structure, `pyproject.toml`, `.env.example`, `.gitignore`, `app/config.py`.
2. **State & Schemas (`docs/03_DATA_MODELS_AND_STATE.md`)**
   - Implement `app/graph/state.py` with all Pydantic models and `MarketScoutState`.
3. **Adzuna API Tool (`docs/04_TOOLS_AND_API_INTEGRATION.md`)**
   - Implement `app/tools/adzuna.py` with `@tool search_adzuna_jobs`, `httpx` client, `tenacity` backoff, HTML stripping, and compact return format.
4. **Deterministic Analytics & Renderer (`docs/05_METRICS_AND_ANALYSIS_SPEC.md`)**
   - Implement `app/analysis/metrics.py` and `app/analysis/renderer.py`.
   - Write and pass `tests/test_metrics.py`.
5. **Prompts & LLM Factory (`docs/06_PROMPTS_AND_LLM_CONFIG.md`)**
   - Implement `app/prompts/templates.py` and LLM helper with retry + fallback in `app/config.py`.
6. **LangGraph Nodes, Edges & Builder (`docs/02_SYSTEM_ARCHITECTURE.md`)**
   - Implement `app/graph/nodes.py`, `app/graph/edges.py`, `app/graph/builder.py`.
   - Write and pass `tests/test_graph_flow.py` (covering clear run, ambiguous HITL #1, plan approval HITL #2, retry cap = 2, 0 postings, >200 postings).
7. **CLI, FastAPI & React (`docs/07_UI_AND_CLI_SPEC.md`)**
   - Wire the REST API in `api/` to the existing graph and implement the web workflow in `frontend/`.
   - Keep the CLI and graph engine intact during web-layer changes. Verify with `tests/test_api.py` and `npm run build` in `frontend/`.
8. **Samples & Docs (`docs/09_REPO_STRUCTURE_AND_DELIVERABLES.md`)**
   - Create `scripts/generate_samples.py`, generate both required runs under `samples/`, finalize `README.md` and `docs/architecture_writeup.md`.

---

## Definition of Done (Verification Checklist)
- [ ] `pytest` passes 100% with zero warnings/errors.
- [ ] Clear request (e.g., `"Data Analyst, Bangalore"`) skips HITL #1 and produces valid `brief.json` + `brief.md`.
- [ ] Ambiguous request (e.g., `"Engineer, Texas"`) triggers HITL #1 via `interrupt()`, resumes via `Command(resume=...)` on the same `thread_id`, and logs Q&A in `run_notes`.
- [ ] Search plan approval HITL #2 works interactively (and can be bypassed via `auto_approve_plan=True` in config for automated tests).
- [ ] `retry_count` never exceeds 2 when postings are scarce.
- [ ] `Send()` fans out batches of 40 postings in parallel and merges cleanly via `operator.add`.
- [ ] `LangGraph Store` persists and recalls user preferences (e.g., default currency) across distinct `thread_id` runs.
- [ ] FastAPI keeps the SQLite checkpointer and Store open for the server lifespan. The React UI restores paused or completed runs after a refresh, displays the Evidence & Run Trace drawer, and downloads both JSON and Markdown.
- [ ] `.env.example` documents `FRONTEND_ORIGIN` and `VITE_API_BASE_URL` for the local web stack.
