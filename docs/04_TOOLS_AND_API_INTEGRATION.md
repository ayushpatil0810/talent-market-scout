# Tools & Jobs API Integration Specification

File location: `app/tools/adzuna.py`

---

## 1. Adzuna API Overview
- **Base URL:** `https://api.adzuna.com/v1/api/jobs/{country}/search/{page}`
- **Auth Query Params:** `app_id` and `app_key` (loaded from `.env` via `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`).
- **Supported Countries (`country` path param):**
  `us`, `gb`, `in`, `ca`, `au`, `de`, `fr`, `nl`, `sg`, `nz`, `br`, `pl`, `za`, `at`, `be`, `ch`, `es`, `it`, `mx`.
- **Key Query Params:**
  - `what`: job title / keywords (e.g., `"Data Analyst"`)
  - `where`: city / state / region (omit if country-wide)
  - `results_per_page`: max `50`
  - `max_days_old`: integer (e.g., `30`, `60`, `90`)
  - `sort_by`: `"relevance"` or `"date"`
  - `content-type`: `"application/json"`

---

## 2. Country-to-Currency Mapping
Maintain a deterministic fallback map in `app/tools/adzuna.py`:
```python
COUNTRY_CURRENCY_MAP = {
    "us": "USD", "gb": "GBP", "in": "INR", "ca": "CAD", "au": "AUD",
    "de": "EUR", "fr": "EUR", "nl": "EUR", "es": "EUR", "it": "EUR",
    "at": "EUR", "be": "EUR", "sg": "SGD", "nz": "NZD", "br": "BRL",
    "pl": "PLN", "za": "ZAR", "ch": "CHF", "mx": "MXN",
}
```
If an unsupported `country_code` is passed, return a structured JSON error payload explaining supported country codes instead of crashing.

---

## 3. LangChain `@tool` Definition

Expose `search_adzuna_jobs` using `@tool` from `langchain_core.tools` with a Pydantic `args_schema`:

```python
class AdzunaSearchInput(BaseModel):
    what: str = Field(description="Job title or keyword query, e.g., 'Data Analyst'")
    country_code: str = Field(default="us", description="ISO 2-letter Adzuna country code, e.g., 'us', 'in', 'gb'")
    where: str = Field(default="", description="City, metro, or region; leave empty for country-wide search")
    max_days_old: int = Field(default=30, ge=1, le=180, description="Maximum age of postings in days")
    page: int = Field(default=1, ge=1, le=10, description="Page number (1-indexed)")
    results_per_page: int = Field(default=50, ge=10, le=50, description="Postings per page (max 50)")
```

### Tool Return Format (JSON String)
To avoid flooding the LLM's context window while still preserving full data for `dedupe_filter_node`, the tool returns a compact JSON string:
```json
{
  "status": "ok",
  "query": {"what": "Data Analyst", "where": "Bangalore", "country_code": "in", "page": 1},
  "total_available": 412,
  "fetched_count": 50,
  "postings": [
    {
      "id": "482910291",
      "title": "Data Analyst",
      "company": "Acme Corp",
      "location": "Bangalore, Karnataka",
      "description": "Cleaned plain text truncated to 1500 chars...",
      "salary_min": 800000.0,
      "salary_max": 1200000.0,
      "salary_is_predicted": false,
      "currency": "INR",
      "created_at": "2026-11-28T10:15:00Z",
      "url": "https://www.adzuna.in/..."
    }
  ],
  "error": null
}
```

On failure (rate limit exhausted, timeout, auth error, unsupported country):
```json
{
  "status": "error",
  "query": {...},
  "total_available": 0,
  "fetched_count": 0,
  "postings": [],
  "error": "Adzuna API rate limit (HTTP 429) exceeded after 3 retries."
}
```

---

## 4. Resilience & Rate-Limit Handling
1. **HTTP Client:** Use `httpx.Client(timeout=10.0)` with explicit connect/read timeouts.
2. **Retries (`tenacity`):**
   - Retry up to **3 attempts** with exponential backoff (`wait_exponential(multiplier=1, min=1, max=8)`) on:
     - `httpx.TimeoutException`
     - `httpx.ConnectError`
     - HTTP `429` (Too Many Requests) and `5xx` (Server Errors)
   - Do NOT retry HTTP `400`, `401`, `403`, or `404` — fail fast with a clear error message.
3. **HTML & Whitespace Cleaning:**
   - Strip HTML tags (`re.sub(r"<[^>]+>", " ", desc)`), decode HTML entities (`html.unescape`), collapse whitespace, and truncate description to `1500` characters.
4. **`salary_is_predicted` Normalization:**
   - Adzuna returns `salary_is_predicted` as `"0"`, `"1"`, `0`, `1`, or bool.
   - Normalize strictly to Python `bool`: `str(raw.get("salary_is_predicted", "0")).lower() in ("1", "true")`.
5. **Context Window Hygiene for `fetch_agent_node`:**
   - After `ToolNode` executes, `dedupe_filter_node` parses the full `postings` list from `ToolMessage.content`.
   - Note: Because `fetch_agent_node` only needs to decide whether to fetch another page or variant, keep `description` capped at 800–1200 chars in the tool payload or summarize in prompt instructions so 4–6 tool calls never exceed context limits.
