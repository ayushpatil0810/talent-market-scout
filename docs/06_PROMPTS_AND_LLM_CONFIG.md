# Prompts & LLM Configuration Specification

File locations:
- `app/config.py`
- `app/prompts/templates.py`

---

## 1. Model Configuration & Fallbacks (`app/config.py`)

Use `pydantic-settings` to configure primary and fallback LLMs cleanly via `.env`:

```python
class Settings(BaseSettings):
    # LLM Provider: "gemini" | "openai" | "anthropic"
    llm_provider: Literal["gemini", "openai", "anthropic"] = "gemini"
    primary_model: str = "gemini-2.5-flash"
    reasoning_model: str = "gemini-2.5-pro"
    fallback_provider: Optional[Literal["gemini", "openai", "anthropic"]] = None
    fallback_model: Optional[str] = None

    google_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    anthropic_api_key: Optional[str] = None

    # Adzuna API
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""

    # Graph Tunables
    min_postings_threshold: int = 15
    max_search_retries: int = 2
    batch_size: int = 40
    sqlite_db_path: str = "data/checkpoints.sqlite"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
```

### Structured Output Helper with Retry + Fallback
```python
def get_structured_chain(schema: type[BaseModel], use_reasoning: bool = False):
    primary = build_chat_model(reasoning=use_reasoning).with_structured_output(schema)
    chain = primary.with_retry(stop_after_attempt=2)
    fallback_llm = build_fallback_model()
    if fallback_llm is not None:
        chain = chain.with_fallbacks([fallback_llm.with_structured_output(schema)])
    return chain
```
This satisfies the "Retries or a fallback model when the LLM returns malformed output" requirement cleanly.

---

## 2. Prompt Templates (`app/prompts/templates.py`)

### A. `INTAKE_SYSTEM_PROMPT`
- **Goal:** Parse the raw hiring request into `IntakeAssessment`.
- **Rules:**
  - Set `is_clear = False` if:
    1. The role is too generic to search accurately (e.g., `"Engineer"`, `"Developer"`, `"Manager"`, `"Analyst"`, `"Consultant"` without a domain/function).
    2. The location is a large state or country without clarifying city/metro vs. remote (e.g., `"Texas"`, `"California"`, `"India"`, `"US"`).
    3. Either role or location is missing.
  - Set `is_clear = True` if the role is specific (e.g., `"Data Analyst"`, `"Registered Nurse"`, `"Senior Python Backend Engineer"`) AND the location is an actionable city/metro (e.g., `"Bangalore"`, `"Austin, TX"`, `"London"`) or explicitly `"Remote (US)"`.
  - When `is_clear = False`, generate **1–3 concise, high-impact questions** (never ask redundant questions about things already stated).
  - Map the location to the correct 2-letter Adzuna `country_code` (`in`, `us`, `gb`, `ca`, `au`, etc.) and default currency (respecting `user_preferences.default_currency` if provided).

### B. `REFINE_REQUEST_SYSTEM_PROMPT`
- **Goal:** Merge `clarifying_questions` + `user_answers` into `RefinedRequestOutput`.
- **Rules:**
  - Always produce a complete, searchable `HiringRequest`.
  - If the user's answer is vague, partial, or says `"not sure"` / `"whatever is common"`, choose the most common hiring interpretation and document EVERY default choice in `assumptions`.
  - Never ask more questions.

### C. `PLAN_SEARCH_SYSTEM_PROMPT`
- **Goal:** Produce a `SearchPlan` from `HiringRequest`.
- **Rules:**
  - Generate 2–3 realistic `title_variants` (primary title + 1–2 common market synonyms, e.g., `"Data Analyst"` -> `["Data Analyst", "Business Data Analyst", "BI Analyst"]`).
  - Keep `location_query` clean for Adzuna's `where` parameter (e.g., `"Bangalore"`, `"Austin"`, or `""` for country-wide remote).
  - Set `max_days_old = 30`, `target_postings = 100`.

### D. `BROADEN_PLAN_SYSTEM_PROMPT`
- **Goal:** Broaden an existing `SearchPlan` when too few postings were returned.
- **Rules:**
  - **Retry 1:** Expand `title_variants` to broader industry equivalents (up to 4) and widen `max_days_old` to `60`.
  - **Retry 2:** Broaden `location_query` (city -> state/metro or `""` for country-wide) and widen `max_days_old` to `90`.
  - Explain clearly in `rationale` what changed.

### E. `FETCH_AGENT_SYSTEM_PROMPT`
- **Goal:** Guide the tool-calling LLM in `fetch_agent_node`.
- **Rules:**
  - You have access to `search_adzuna_jobs`.
  - Execute searches covering the `title_variants` in `search_plan` using `country_code`, `location_query`, and `max_days_old`.
  - Fetch `results_per_page=50`. If page 1 returns 50 results and `total_available > 50`, you may fetch page 2 for the primary variant to gather a rich sample (target ~100–200 postings).
  - Do NOT exceed 5 tool calls in a single fetch round.
  - Once you have gathered sufficient postings or exhausted variants, stop calling tools and output a brief completion summary.

### F. `BATCH_ANALYSIS_SYSTEM_PROMPT`
- **Goal:** Extract skills and (only when missing) text salaries from a batch of up to 40 postings into `BatchExtraction`.
- **Rules:**
  - For EVERY posting in the batch, return its `posting_id` and a deduplicated list of concrete technical/domain skills (e.g., `"SQL"`, `"Python"`, `"PostgreSQL"`, `"Tableau"`, `"AWS"`).
  - Normalize obvious spelling variants immediately (e.g., `"Postgres"` -> `"PostgreSQL"`, `"k8s"` -> `"Kubernetes"`, `"PowerBI"` -> `"Power BI"`).
  - Exclude generic soft filler (`"good communication"`, `"team player"`, `"fast learner"`).
  - For `text_extracted_salaries`: ONLY extract salary numbers from descriptions for postings flagged `api_salary_missing=True`. Never invent or guess salaries. Specify the exact `period` (`annual`, `monthly`, `daily`, `hourly`) and `currency`.

### G. `GENERATE_BRIEF_SYSTEM_PROMPT`
- **Goal:** Synthesize `MarketBrief` strictly from `aggregated_metrics` and run state.
- **Rules:**
  - **ZERO HALLUCINATION:** Every number, salary figure, skill count, and employer name MUST come verbatim from `aggregated_metrics`.
  - **Evidence Counts:** Every `Insight.evidence_count` MUST match the exact backing sample size from `aggregated_metrics` (e.g., `disclosed_count` for compensation insights, `total_postings` for demand/skill insights).
  - **Confidence Ceilings:** Respect `aggregated_metrics["confidence_ceilings"]` strictly.
  - **Zero/Low Data Honesty:** If `total_postings == 0` or `disclosed_count < 3`, explicitly state the lack of data in `summary`, `insights`, and `recommendations.salary_band` — never fabricate a salary range.
  - **Hiring Outlook:** Choose exactly one of `"Favourable"`, `"Competitive"`, or `"Hard to fill"`, backed by a crisp one-line reason grounded in posting volume, employer diversity, and skill/pay signals.
