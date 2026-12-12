# Testing Strategy & Edge-Case Verification Matrix

File locations:
- `tests/test_metrics.py`
- `tests/test_graph_flow.py`
- `tests/test_api.py`

Run command: `pytest -v`

From `frontend/`, run `npm run build` to type-check the React application and create the production bundle.

---

## 1. Unit Tests (`tests/test_metrics.py`)

Must cover every deterministic computation with exact assertions:
1. **Deduplication:**
   - Removes duplicate posting IDs.
   - Removes cross-posted duplicates with identical normalized `(title, company, location)`.
   - Retains the copy with disclosed salary over the copy without salary.
2. **Salary Period Normalization:**
   - Hourly USD (`50.0`) -> `104,000.0` annual.
   - Monthly INR (`100,000`) -> `1,200,000.0` annual.
   - Predicted salary (`salary_is_predicted=True`) is excluded from `disclosed_count`, `median`, `p25`, `p75`, and tracked under `predicted_salary_count`.
   - Zero disclosed salaries returns `pay_status="insufficient_data"` and `compensation` confidence `"Low"`.
3. **Quartile Math:**
   - Given known annual midpoints `[60000, 80000, 100000, 120000, 140000]`, verify exact `p25`, `median=100000`, `p75`, and `disclosure_rate_pct`.
4. **Skill Consolidation:**
   - `"Postgres"`, `"PostgreSQL"`, `"psql"` merge into `"PostgreSQL"`.
   - A posting mentioning `"Python"` and `"python3"` counts `"Python"` **once**, not twice.
5. **Confidence Ceilings:**
   - `>= 30` postings -> `High`; `15` postings -> `Medium`; `4` postings -> `Low`.
   - `15` disclosed salaries at `30%` disclosure -> `High`; `2` disclosed salaries -> `Low`.

---

## 2. Graph Integration Tests (`tests/test_graph_flow.py`)

Use `MemorySaver`, `InMemoryStore`, and mocked LLM + mocked `search_adzuna_jobs` so tests run offline in <5 seconds:

1. **Clear Request Flow (`"Data Analyst, Bangalore"`):**
   - With `auto_approve_plan=True`, runs from `START` to `END` with **zero interrupts**.
   - Verifies `market_brief` is a valid `MarketBrief` instance and `markdown_brief` is non-empty.
2. **Ambiguous Request + HITL #1 Pause/Resume (`"Engineer, Texas"`):**
   - First `invoke()` pauses at `clarify_user_node` with `interrupt["type"] == "clarification"` and 1–3 questions.
   - Second `invoke(Command(resume="Software Engineer in Austin, TX"), config=config)` resumes on the same `thread_id` and completes cleanly.
   - Verifies `run_notes.questions_asked` and `run_notes.user_answers` are recorded.
3. **Vague HITL Answer Handling:**
   - Resuming HITL #1 with `"not sure, whatever is standard"` does NOT re-pause; proceeds to `plan_search_node` and populates `run_notes.assumptions`.
4. **HITL #2 Plan Approval & Edit:**
   - With `auto_approve_plan=False`, pauses at `approve_plan_node`.
   - Resuming with `Command(resume={"max_days_old": 45})` updates `state["search_plan"].max_days_old == 45`.
5. **Scarce Postings & Retry Cap (`<= 2`):**
   - Mock Adzuna to return only 3 postings on every call.
   - Verify `broaden_plan_node` runs **exactly twice** (`retry_count == 2`), then proceeds to analysis without infinite looping, setting confidence tags to `"Low"`.
6. **Zero Postings Edge Case:**
   - Mock Adzuna to return 0 postings across all retries.
   - Verify `route_to_batches` skips `analyze_batch_worker`, `aggregate_metrics_node` handles empty lists cleanly, and `generate_brief_node` outputs a valid honest brief with `postings_analyzed == 0`.
7. **Large Volume (>200 Postings) Parallel `Send()` Batching:**
   - Mock Adzuna to return **240 unique postings**.
   - Verify `dispatch_batches` spawns **6 parallel `Send()` workers** (40 postings each), merges all 6 `BatchExtraction` results via `operator.add`, and `postings_analyzed == 240`.
8. **API Error / Rate Limit Resilience:**
   - Mock `httpx` to return HTTP `429` or raise `TimeoutException`.
   - Verify `search_adzuna_jobs` returns `{"status": "error", ...}` cleanly without raising an uncaught exception and logs to `run_notes.api_errors`.
9. **Long-Term Memory (`LangGraph Store`):**
   - Run 1 with `user_id="csm_1"` specifying `"GBP"` currency.
   - Run 2 with same `user_id="csm_1"` on a **new `thread_id`** without specifying currency.
   - Verify `intake_node` loads `default_currency == "GBP"` from `LangGraph Store`.

## 3. API integration tests (`tests/test_api.py`)

FastAPI `TestClient` uses a temporary SQLite database and mocked model and Adzuna responses. The suite covers the clear one-call flow, same-thread clarification resume, validated search-plan edits, checkpoint recovery across server lifespans, saved preferences, health, and CORS. It also checks the 15-posting evidence limit, unknown runs, and duplicate resumes after completion.
