# Talent Market Scout Agent — Architecture & Design Write-Up

## 1. Architecture

The Talent Market Scout Agent is built as an explicit **LangGraph `StateGraph`** behind a **FastAPI** backend and **React** frontend. The core design principle is simple: **LLMs handle reasoning and unstructured extraction; deterministic Python handles math, deduplication, and control flow.**

```
flowchart TD
    START([START]) --> Intake[intake_node<br/>Parse request + load LangGraph Store prefs]
    Intake --> ClearCheck{Request clear?}

    ClearCheck -- No --> Clarify[clarify_user_node<br/>HITL #1: interrupt with 1-3 questions]
    Clarify --> Refine[refine_request_node<br/>Merge answers / apply safe defaults]
    Refine --> Plan[plan_search_node<br/>Draft titles, location, date window]

    ClearCheck -- Yes --> Plan

    Plan --> Approve[approve_plan_node<br/>HITL #2: optional plan approval]
    Approve --> Fetch[fetch_agent_node + ToolNode<br/>@tool search_jobs multi-provider API]
    Fetch --> Dedupe[dedupe_filter_node<br/>Deterministic dedupe + relevance gate]
    Dedupe --> VolumeCheck{Enough postings?<br/>or retries == 2}

    VolumeCheck -- "Too few & retries < 2" --> Broaden[broaden_plan_node<br/>Expand titles / window / geography]
    Broaden --> Fetch

    VolumeCheck -- "Yes / retries exhausted" --> FanOut[Send API Fan-Out<br/>Chunks of 40 postings in parallel]
    FanOut --> Batch[analyze_batch_worker<br/>Canonical skills + fallback LLM]
    Batch --> Aggregate[aggregate_metrics_node<br/>100% Python: P25/P50/P75, counts, confidence]
    Aggregate --> Brief[generate_brief_node<br/>Pydantic MarketBrief + Markdown renderer]
    Brief --> Memory[save_memory_node<br/>Persist user prefs to LangGraph Store]
    Memory --> END([END])

```

### Key Design Decisions

* **Typed State (`MarketScoutState`):** State is partitioned by lifecycle phase (intake, search, analysis, output). Fields updated by parallel workers or retry loops (`batch_results`, `assumptions`, `api_errors`) use `operator.add` reducers to prevent race conditions. `fetch_messages` is scoped strictly to the tool-calling loop so raw API payloads never bloat downstream prompts.

* **Multi-Provider Tool Calling:** A unified `@tool` (`search_jobs`) bound to `fetch_agent_node` queries **JSearch**, **The Muse**, **RemoteOK**, and optional **Adzuna** with `httpx` timeouts, `tenacity` backoff, and automatic fallback across providers. Every posting is normalized into a single `JobPosting` Pydantic model tagged with its `source`.

* **Map-Reduce Scaling:** To handle $>200$ postings without exceeding context limits, postings are chunked into batches of 40 and dispatched in parallel using LangGraph's `Send()` API. Workers use `.with_structured_output()` with retries and a fallback model.

* **Traceable Output:** `aggregate_metrics_node` computes medians, middle 50% (P25–P75), pay disclosure rates, employer frequencies, and confidence ceilings (`High` / `Medium` / `Low`) purely in Python. `generate_brief_node` synthesizes the final Pydantic `MarketBrief` strictly from those verified numbers and renders Markdown deterministically. `LangGraph Store` persists user preferences (e.g., preferred currency) across sessions.

## 2. Human-in-the-Loop (HITL)

The graph uses LangGraph's native `interrupt()` paired with a **`SqliteSaver` checkpointer**, allowing paused runs to survive page refreshes and resume on the exact same `thread_id` via `Command(resume=...)`:

1. **Clarification Pause (`clarify_user_node`):** Triggered only when `intake_node` flags an ambiguous role (e.g., *"Engineer"*) or overly broad location (e.g., *"Texas"*). Clear requests (e.g., *"Data Analyst, Bangalore"*) bypass this pause completely. To prevent infinite loops, `refine_request_node` resolves vague user answers (e.g., *"whatever is standard"*) with documented market defaults recorded in `run_notes`.

2. **Search Plan Approval (`approve_plan_node`):** An optional second pause before external API calls lets users inspect or edit `title_variants`, `location_query`, and `max_days_old` in the React UI (can be skipped via an `auto_approve_plan` toggle).

## 3. Failure Modes (Honest Assessment)

* **Source Coverage & Pay Bias:** Free-tier job APIs do not index every employer or ATS equally, and geographic density varies by region. Disclosed salaries also skew toward pay-transparency jurisdictions and employers willing to publish ranges.

* **Near-Duplicate Leakage:** Deterministic deduplication catches exact IDs and normalized `(title, company, location)` matches, but staffing-agency reposts with reworded titles or `"Confidential"` employer names can still slip through.

* **Salary & Skill Edge Cases:** Heuristic period normalization (inferring hourly vs. monthly vs. annual pay when units are missing) can misclassify stipends or commission-heavy roles. LLM skill extraction can also miss niche acronyms not yet in the canonical alias map.

* **Latency Under Fallback:** Automatic provider fallback prevents crashes during rate limits (HTTP 429), but chaining fallbacks or processing 5+ parallel batches increases end-to-end latency.

## 4. What's Next

* **Embedding-Based Deduplication:** Use lightweight cosine-similarity clustering over title and description embeddings to catch agency reposts.

* **Real-Time Streaming UI:** Upgrade FastAPI from request/response to Server-Sent Events (SSE) via `graph.astream_events()` so users see live node and batch progress.

* **Historical Market Tracking:** Store `aggregated_metrics` snapshots in PostgreSQL so CSMs can track week-over-week shifts in demand and pay.

* **Automated Evaluation Suite:** Build a golden dataset of labeled postings to measure skill-extraction F1 and salary-normalization accuracy across model updates.