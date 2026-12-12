# System Architecture & LangGraph Topology

## 1. Graph Topology Diagram

```text
START
  │
  ▼
intake_node (loads LangGraph Store prefs, parses request, checks clarity)
  │
  ├──[is_clear == False]──► clarify_user_node (HITL #1: interrupt())
  │                               │
  │                               ▼
  │                         refine_request_node (merges answers, handles vague input)
  │                               │
  └──[is_clear == True]───────────┴──► plan_search_node
                                             │
                                             ▼
                                       approve_plan_node (HITL #2: interrupt() unless auto_approve_plan=True)
                                             │
                                             ▼
                               ┌──────► fetch_agent_node ◄──┐
                               │             │              │
                               │       [has tool_calls]     │
                               │             ▼              │
                               │         fetch_tools ───────┘
                               │             │
                               │      [no tool_calls]
                               │             ▼
                               │      dedupe_filter_node
                               │             │
                               │   ┌─────────┴───────────────────┐
                               │   │                             │
                  [len < 15 &  │   │                             │ [len >= 15 OR
                 retry_count<2]│   ▼                             ▼  retry_count == 2]
                               └── broaden_plan_node       route_to_batches (conditional edge)
                                                                 │
                                           ┌─────────────────────┴─────────────────────┐
                                           │ [0 postings]                              │ [>0 postings: Send() fan-out]
                                           ▼                                           ▼
                                 aggregate_metrics_node ◄───────────────── analyze_batch_worker (x N parallel)
                                           │
                                           ▼
                                  generate_brief_node (Pydantic MarketBrief + MD renderer)
                                           │
                                           ▼
                                   save_memory_node (writes prefs to LangGraph Store)
                                           │
                                           ▼
                                          END
```

---

## 2. Node-by-Node Specifications

### 1. `intake_node(state, config, *, store)`
- **Reads:** `state["raw_input"]`, `state["user_id"]`, and `store.get((user_id, "preferences"), "defaults")`.
- **Action:**
  - Invokes LLM with `with_structured_output(IntakeAssessment)` using `INTAKE_SYSTEM_PROMPT`.
  - Applies saved user currency preference if the user did not specify one in `raw_input`.
  - Sets `parsed_request`, `is_clear`, `clarifying_questions` (1–3 questions if not clear, else `[]`), and `user_preferences`.
- **Writes:** `parsed_request`, `is_clear`, `clarifying_questions`, `user_preferences`, `retry_count=0`, `plan_approved=False`.

### 2. `clarify_user_node(state)` — HITL #1
- **Action:**
  - Calls `user_reply = interrupt({"type": "clarification", "questions": state["clarifying_questions"], "parsed_so_far": state["parsed_request"].model_dump() if state["parsed_request"] else None})`.
  - On resume via `Command(resume=answer_text)`, captures `user_reply` as a string.
- **Writes:** `user_answers=str(user_reply)`.

### 3. `refine_request_node(state)`
- **Action:**
  - Invokes LLM with `with_structured_output(RefinedRequestOutput)` given `raw_input`, `clarifying_questions`, `user_answers`, and `user_preferences`.
  - **Vague Answer Guardrail:** If `user_answers` is empty, `"idk"`, `"anything"`, or non-specific, the LLM selects the most standard market interpretation (e.g., `"Software Engineer"` for `"Engineer"`, major tech hubs or statewide for `"Texas"`) and outputs a list of explicit `assumptions`.
  - Always sets `is_clear=True` so the graph never loops back to `clarify_user_node`.
- **Writes:** `parsed_request`, `is_clear=True`, `assumptions` (appended via `operator.add`).

### 4. `plan_search_node(state)`
- **Action:**
  - Invokes LLM with `with_structured_output(SearchPlan)` to produce 2–3 realistic title variants, normalized `location_query`, 2-letter Adzuna `country_code`, `max_days_old=30`, `target_postings=120`, and `rationale`.
- **Writes:** `search_plan`.

### 5. `approve_plan_node(state, config)` — HITL #2
- **Action:**
  - Checks `config.get("configurable", {}).get("auto_approve_plan", False)`. If `True`, sets `plan_approved=True` immediately without pausing.
  - Otherwise calls:
    ```python
    decision = interrupt({
        "type": "plan_approval",
        "search_plan": state["search_plan"].model_dump(),
        "instructions": "Approve as-is or return modified JSON fields (title_variants, location_query, max_days_old)."
    })
    ```
  - If `decision` is a dict containing overrides (e.g., `{"title_variants": [...], "max_days_old": 60}`), merges them into `SearchPlan` via `model_copy(update=...)` and logs the edit in `assumptions`.
  - If `decision` is `"approve"` or `{"approved": True}`, proceeds unchanged.
- **Writes:** `search_plan`, `plan_approved=True`, `assumptions` (if edited).

### 6. `fetch_agent_node(state)` + `fetch_tools` (Tool-Calling Loop)
- **Design:**
  - `fetch_agent_node` uses an LLM bound to `[search_adzuna_jobs]`.
  - On the first entry for a given `retry_count`, injects a fresh prompt containing the current `search_plan` and instructs the model to call `search_adzuna_jobs` across the `title_variants` (fetching 1–2 pages per variant, up to `target_postings`, max 6 tool calls per round to control latency and rate limits).
  - Conditional edge `route_after_fetch_agent`:
    - If last message in `fetch_messages` has `tool_calls` AND total tool calls in this round `< 6` → route to `fetch_tools` (`ToolNode([search_adzuna_jobs])`).
    - Otherwise → route to `dedupe_filter_node`.
- **Important State Detail:**
  - `fetch_tools` executes `search_adzuna_jobs`. Because `search_adzuna_jobs` returns a JSON string of compact job objects (or an error payload), `dedupe_filter_node` parses all `ToolMessage` results from `fetch_messages` and merges them into `raw_postings`. This keeps the tool pure and testable while keeping `raw_postings` strongly typed.

### 7. `dedupe_filter_node(state)`
- **Action (Pure Python):**
  - Extracts all newly fetched postings from `ToolMessage` outputs in `fetch_messages` (plus any `api_errors` recorded in tool responses).
  - Merges with existing `state["raw_postings"]`.
  - Runs `deduplicate_and_filter_postings(raw_postings, parsed_request)` from `app/analysis/metrics.py`.
- **Writes:** `raw_postings`, `deduped_postings`, `api_errors`.

### 8. `broaden_plan_node(state)`
- **Triggered when:** `len(state["deduped_postings"]) < MIN_POSTINGS_THRESHOLD` (15) AND `state["retry_count"] < 2`.
- **Action:**
  - Increments `retry_count` by 1.
  - Invokes LLM with `with_structured_output(SearchPlan)` to broaden the search:
    - **Retry 1:** Add broader role synonyms and increase `max_days_old` from `30` to `60`.
    - **Retry 2:** Broaden `location_query` (e.g., city -> state/region or country-wide) and increase `max_days_old` to `90`.
  - Appends a human-readable note to `assumptions` (e.g., `"Retry 1: Broadened title variants and expanded window to 60 days due to only 6 postings found."`).
  - Clears `fetch_messages` (or appends a fresh `HumanMessage` directive) so `fetch_agent_node` executes the new broadened plan cleanly.
- **Writes:** `search_plan`, `retry_count`, `assumptions`, `fetch_messages`.

### 9. `route_to_batches(state)` (Conditional Edge with `Send`)
- **Logic:**
  - If `len(state["deduped_postings"]) == 0`:
    - Return `"aggregate_metrics_node"` (skip batch workers).
  - Else:
    - Split `state["deduped_postings"]` into chunks of `BATCH_SIZE = 40`.
    - Return `[Send("analyze_batch_worker", {"batch_id": i, "postings": chunk, "target_role": state["parsed_request"].role, "target_currency": state["parsed_request"].currency}) for i, chunk in enumerate(chunks)]`.

### 10. `analyze_batch_worker(worker_state)`
- **Input:** `BatchWorkerInput` (`batch_id`, `postings: list[JobPosting]`, `target_role`, `target_currency`).
- **Action:**
  - Truncates each posting's description to 1,200 chars to ensure safe token usage even for 40-posting batches.
  - Calls LLM (with `.with_structured_output(BatchExtraction).with_retry().with_fallbacks(...)`) to extract:
    - Canonical skills per posting (deduped within each posting).
    - Text-only salaries ONLY for postings where `salary_min is None and salary_max is None`.
- **Writes:** `{"batch_results": [batch_extraction]}` (merged into main state via `operator.add`).

### 11. `aggregate_metrics_node(state)`
- **Action (100% Pure Python):**
  - Calls `compute_aggregated_metrics(state["deduped_postings"], state["batch_results"], state["parsed_request"])`.
  - Computes demand counts, recency buckets, top employers, annualized salary P25/P50/P75, disclosed vs. predicted breakdown, canonicalized skill counts, and deterministic confidence ceilings (`High`/`Medium`/`Low`).
  - If `len(deduped_postings) < 15`, appends a data-scarcity assumption note.
- **Writes:** `aggregated_metrics`, `assumptions`.

### 12. `generate_brief_node(state)`
- **Action:**
  - Calls reasoning LLM with `.with_structured_output(MarketBrief).with_retry().with_fallbacks(...)`.
  - Passes ONLY `parsed_request`, `aggregated_metrics`, `clarifying_questions`, `user_answers`, `retry_count`, `assumptions`, and `api_errors`.
  - Programmatically enforces confidence ceilings (post-validation safeguard so the LLM can never upgrade a `Low` ceiling to `High`).
  - Programmatically populates `market_brief.run_notes` from state so run notes are 100% factual.
  - Renders `markdown_brief = render_brief_markdown(market_brief, aggregated_metrics)`.
- **Writes:** `market_brief`, `markdown_brief`.

### 13. `save_memory_node(state, config, *, store)`
- **Action:**
  - If `parsed_request` has a currency or work_mode specified by the user, writes `{"default_currency": ..., "default_work_mode": ...}` to `store.put((state["user_id"], "preferences"), "defaults", prefs)`.
- **Writes:** `user_preferences`.

---

## 3. Checkpointer & Store Wiring (`app/graph/builder.py`)
```python
def build_graph(checkpointer=None, store=None):
    if checkpointer is None:
        # Use SqliteSaver in app/UI, MemorySaver if explicitly passed in tests
        checkpointer = MemorySaver()
    if store is None:
        store = InMemoryStore()
    ...
    return builder.compile(checkpointer=checkpointer, store=store)
```
- **Thread IDs:** Every run uses `config = {"configurable": {"thread_id": thread_id, "auto_approve_plan": False}}`.
- **Web lifespan:** FastAPI opens `open_graph()` once per server process and reuses the compiled graph and its SQLite connections until shutdown. Blocking checkpoint, Store, and invocation calls run in the threadpool.
- **Inspecting paused state:** The CLI and API read `graph.get_state(config)` and look for pending interrupts in `snapshot.tasks`. FastAPI returns the exact interrupt payload to React, which submits the response for `graph.invoke(Command(resume=user_response), config=config)` on the original thread. The same checkpoint is available through `GET /api/runs/{thread_id}` after a browser refresh. See [the API contract](07_UI_AND_CLI_SPEC.md).
