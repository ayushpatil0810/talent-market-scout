# FastAPI, React, and CLI specification

The web app uses FastAPI in `api/` and React, Vite, TypeScript, and Tailwind CSS in `frontend/`. The interactive `cli.py` remains a direct client of the LangGraph engine.

## FastAPI backend

`api/main.py` opens the existing `open_graph()` context in FastAPI’s lifespan. Each server process holds one compiled graph and its `SqliteSaver` checkpointer and SQLite-backed LangGraph Store until shutdown. Graph invocations, checkpoint reads, and preference reads run in the threadpool. The API runs one start or resume operation per thread at a time. Requests for other threads and health checks can proceed independently.

| Method and route | Input | Response |
| --- | --- | --- |
| `GET /api/health` | None | `status`, `llm_provider`, `primary_model`, and `reasoning_model` |
| `GET /api/preferences/{user_id}` | User ID in the path | `user_id` and `preferences`, including `default_currency` when saved |
| `POST /api/runs` | `{ raw_input, user_id, auto_approve_plan }` | `RunResponse` for a new UUID thread |
| `GET /api/runs/{thread_id}` | Thread UUID in the path | `RunResponse` from the latest checkpoint |
| `POST /api/runs/{thread_id}/resume` | `{ response, user_id, auto_approve_plan }` | `RunResponse` after `Command(resume=response)` on the original thread |

The user ID must match the run on resume. Clarification accepts a string. Plan approval accepts `"approve"`, `{"approved": true}`, or an object with any of `title_variants`, `location_query`, and `max_days_old`. Valid plans have one to four titles and a posting age from 7 to 180 days. An empty location searches country-wide. Edits are validated before resuming and apply even if the submitted toggle is on for a plan that is already paused. Unknown runs return `404`, a thread in use or a resume without a pending approval returns `409`, and invalid input returns `422`.

### `RunResponse`

| Field | Type | Meaning |
| --- | --- | --- |
| `thread_id` | `string` | UUID used for all calls in the run |
| `status` | `paused_clarify \| paused_plan \| complete \| error` | Checkpoint state. Run failures return this shape with HTTP `500` |
| `interrupt_payload` | `object \| null` | Exact payload emitted by the graph with `type: "clarification"` or `type: "plan_approval"` |
| `market_brief` | `MarketBrief \| null` | Validated JSON brief when available |
| `markdown_brief` | `string \| null` | Rendered Markdown when available |
| `aggregated_metrics` | `object \| null` | Deterministic metrics when available |
| `sample_postings` | `object[]` | Up to 15 deduplicated postings in graph order, with `id`, `title`, `company`, `location`, and `url` |

CORS allows `http://localhost:5173` and the exact `FRONTEND_ORIGIN` in the repository’s `.env`. Set `VITE_API_BASE_URL` to the API origin, without `/api`. Vite reads the repository-root environment and makes `VITE_` variables public in the browser bundle. Keep service credentials in the backend environment. Start FastAPI with `uvicorn api.main:app --reload` from the repository root, then run `npm ci` and `npm run dev` in `frontend/`. See the [README](../README.md) for the locked Python install.

## React workflow

- **Run settings** display the current user ID, saved currency, and auto-approval switch. The three presets fill the hiring request. **New Run** clears the active browser thread and returns to intake.
- **Intake** submits the hiring request and shows progress while the API processes it.
- **Clarification** numbers the graph’s questions, collects a text answer, and resumes on the same thread.
- **Plan approval** exposes one title per line, search location, and posting age. Approval sends those edits to the resume endpoint.
- **Brief** shows the hiring outlook, analyzed postings, median annual pay, and pay disclosure. The Markdown is rendered with `react-markdown` and `remark-gfm`, and both brief formats are downloadable. **Evidence & Run Trace** shows raw and deduplicated counts, retries, confidence ceilings, API errors, linked sample postings, and the raw brief JSON.

The browser stores the active thread and run options in session storage. On refresh it reloads the checkpoint with `GET /api/runs/{thread_id}` and reconstructs the pending form or completed brief. The views are in `src/WorkflowForms.tsx` and `src/BriefView.tsx`; `src/App.tsx` handles the run and settings.

## Interactive CLI

```bash
python cli.py "Data Analyst, Bangalore"
python cli.py "Engineer, Texas" --user-id ayush --save-dir samples/ambiguous_engineer_texas
python cli.py "Data Analyst, Bangalore" --auto-approve
```

The CLI inspects pending interrupts, prompts for clarification or plan approval, and resumes via `Command(resume=...)` on the same thread. It prints the Markdown brief. With `--save-dir`, it also saves `brief.json`, `brief.md`, and `run_log.json` with the questions and answers, search plan, retry count, and aggregated metrics.
