# Deterministic Metrics, Normalization & Rendering Specification

File locations:
- `app/analysis/metrics.py`
- `app/analysis/renderer.py`

**Rule:** Zero LLM calls in this module. Every number computed here is deterministic, unit-tested, and directly traceable to `deduped_postings`.

---

## 1. Deduplication & Relevance Filtering (`deduplicate_and_filter_postings`)

### Step A: Deduplication
Remove duplicates using two keys:
1. **Exact Posting ID:** `posting.id`
2. **Composite Fingerprint:** `(normalize(posting.title), normalize(posting.company), normalize(posting.location))` where `normalize()` lowercases, strips punctuation, and collapses whitespace.
- When a duplicate is encountered, prefer the record that has **non-null disclosed salary** (`salary_min` or `salary_max` with `salary_is_predicted=False`).

### Step B: Light Relevance Gate
- Build a set of meaningful role tokens from `parsed_request.role` (excluding generic stopwords like `senior`, `junior`, `lead`, `staff`, `remote`, `the`, `and`, `of`, `ii`, `iii`).
- Keep a posting if at least one core token or known role synonym appears in `posting.title.lower()` OR `posting.description.lower()`.
- Never over-filter: if filtering would drop >70% of results on a niche role, fall back to keeping title-matched + all fetched results and note it in `assumptions`.

---

## 2. Salary Normalization & Statistics

### Step A: Disclosed vs. Predicted Separation
- **Employer-Disclosed Salaries:**
  1. API postings where `(salary_min is not None or salary_max is not None)` AND `salary_is_predicted is False`.
  2. Plus `text_extracted_salaries` from `BatchExtraction` for postings whose API salary fields were `None`.
- **Predicted Salaries:** API postings where `salary_is_predicted is True`. Track count separately (`predicted_salary_count`), do NOT mix into employer-disclosed median/IQR.

### Step B: Period Normalization (Annualizing)
Convert every salary value to **annual**:
- Explicit period (from text extraction):
  - `hourly` -> `amount * 2080`
  - `daily` -> `amount * 260`
  - `monthly` -> `amount * 12`
  - `annual` -> `amount`
- Heuristic guard for API salaries (when Adzuna occasionally returns hourly rates in US/UK/CA/AU):
  - For `USD`, `GBP`, `EUR`, `CAD`, `AUD`, `SGD`:
    - If `0 < val < 250`: treat as **hourly** (`val * 2080`), log in assumptions.
    - If `250 <= val < 1500`: treat as **daily** (`val * 260`).
    - If `1500 <= val < 15000`: treat as **monthly** (`val * 12`).
  - For `INR`:
    - If `0 < val < 100`: likely LPA (Lakhs Per Annum) -> `val * 100_000`.
    - If `10_000 <= val < 150_000`: treat as **monthly** (`val * 12`).
- Reject extreme outliers (e.g., `< 5,000 USD` or `> 1,000,000 USD` after annualization; scale proportionally for `INR`: `< 100,000 INR` or `> 30,000,000 INR`).

### Step C: Currency Consistency
- All salary statistics MUST be reported in ONE currency (`target_currency = parsed_request.currency`).
- Maintain a static, transparent FX table (`FX_RATES_TO_USD`) in `metrics.py` (documented in `assumptions` whenever conversion occurs).
- For each posting with a valid range `[min_val, max_val]`, compute its midpoint `(min_val + max_val) / 2` (or use the single available bound if only one is present).

### Step D: Exact Quartile Math
Using Python `statistics.quantiles` (or sorted linear interpolation):
- If `len(midpoints) >= 3`:
  - `p25` (25th percentile)
  - `median` (P50)
  - `p75` (75th percentile)
  - `min_salary`, `max_salary`
- If `1 <= len(midpoints) < 3`:
  - Compute `median`, set `p25 = min(midpoints)`, `p75 = max(midpoints)`, and mark compensation confidence as `Low`.
- If `len(midpoints) == 0`:
  - Set salary metrics to `None` and `pay_status = "insufficient_data"`.
- Always compute:
  - `disclosed_count = len(midpoints)`
  - `disclosure_rate_pct = round((disclosed_count / total_postings) * 100, 1)` (0.0 if `total_postings == 0`).

---

## 3. Demand, Recency & Employer Aggregation
- `total_postings = len(deduped_postings)`
- Parse `created_at` ISO timestamps relative to `datetime.now(timezone.utc)`:
  - `posted_last_7_days`
  - `posted_last_14_days`
  - `posted_last_30_days`
  - `posted_older_than_30_days`
- **Top Hiring Employers:**
  - Normalize company names (trim whitespace, ignore `"Unknown"`, `"Confidential"`, `""` for top-employer ranking while counting them separately as `undisclosed_employer_count`).
  - Return top 8 employers as `[{"company": name, "count": n, "share_pct": pct}]`.

---

## 4. Canonical Skill Consolidation (Once Per Posting)
Maintain a deterministic `SKILL_ALIASES` dictionary in `app/analysis/metrics.py` to guarantee consistent merging across parallel batches:
```python
SKILL_ALIASES = {
    "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "psql": "PostgreSQL",
    "k8s": "Kubernetes", "kubernetes": "Kubernetes",
    "js": "JavaScript", "javascript": "JavaScript",
    "ts": "TypeScript", "typescript": "TypeScript",
    "py": "Python", "python3": "Python", "python": "Python",
    "aws": "AWS", "amazon web services": "AWS",
    "gcp": "Google Cloud (GCP)", "google cloud": "Google Cloud (GCP)", "google cloud platform": "Google Cloud (GCP)",
    "azure": "Microsoft Azure", "ms azure": "Microsoft Azure",
    "powerbi": "Power BI", "power bi": "Power BI",
    "ms excel": "Excel", "microsoft excel": "Excel", "excel": "Excel",
    "sql server": "SQL Server", "mssql": "SQL Server", "t-sql": "SQL Server",
    "node": "Node.js", "nodejs": "Node.js", "node.js": "Node.js",
    "react": "React", "reactjs": "React", "react.js": "React",
    "nextjs": "Next.js", "next.js": "Next.js",
    "golang": "Go", "go": "Go",
    "ci/cd": "CI/CD", "cicd": "CI/CD",
    "ml": "Machine Learning", "machine learning": "Machine Learning",
    "llm": "LLMs", "llms": "LLMs", "large language models": "LLMs",
    "docker": "Docker", "terraform": "Terraform", "snowflake": "Snowflake",
    "databricks": "Databricks", "spark": "Apache Spark", "pyspark": "Apache Spark",
    "tableau": "Tableau", "looker": "Looker", "dbt": "dbt", "airflow": "Apache Airflow",
}
```
- For each posting in `batch_results`:
  - Map every extracted skill through `canonicalize_skill(s)`.
  - Convert to a `set` so each skill is counted **at most once per posting**.
- Aggregate into `top_skills`: top 15 skills sorted by `count` descending:
  `[{"skill": "SQL", "count": 42, "share_pct": 70.0}, ...]`

---

## 5. Deterministic Confidence Ceiling Engine
Compute and include `confidence_ceilings` in `aggregated_metrics`:
```python
def compute_confidence_ceilings(total_postings: int, disclosed_count: int, disclosure_rate_pct: float) -> dict:
    # Demand & Skills
    if total_postings >= 30:
        volume_conf = "High"
    elif total_postings >= 10:
        volume_conf = "Medium"
    else:
        volume_conf = "Low"

    # Compensation
    if disclosed_count >= 15 and disclosure_rate_pct >= 25.0:
        comp_conf = "High"
    elif disclosed_count >= 5 or (disclosed_count >= 3 and disclosure_rate_pct >= 10.0):
        comp_conf = "Medium"
    else:
        comp_conf = "Low"

    return {
        "demand": volume_conf,
        "skills": volume_conf,
        "compensation": comp_conf,
        "market_dynamics": volume_conf,
    }
```
In `generate_brief_node`, clamp every `Insight.confidence` so it NEVER exceeds `confidence_ceilings[insight.category]`.

---

## 6. Markdown Renderer (`app/analysis/renderer.py`)
`render_brief_markdown(brief: MarketBrief, metrics: dict) -> str` produces a clean, client-ready Markdown document with:
1. Title header: `# Talent Market Brief: {brief.role} — {brief.location}`
2. Metadata badge line: `**Hiring Outlook:** {brief.hiring_outlook} | **Postings Analyzed:** {brief.run_notes.postings_analyzed} | **Currency:** {brief.currency}`
3. `## Executive Summary`
4. `## Hiring Outlook` (badge + one-line reason)
5. `## Key Market Insights` (bulleted list with `[High/Medium/Low Confidence | N postings]` tags)
6. `## Compensation Snapshot` (Markdown table: P25, Median, P75, Disclosed Share %, Predicted Count)
7. `## Top Requested Skills` (Markdown table: Skill, Postings, % of Market)
8. `## Top Hiring Employers` (Markdown table: Employer, Active Postings)
9. `## Recommendations` (Suggested Job Title, Recommended Salary Band, Top Skills to Lead With)
10. `## Run Notes & Methodology` (Questions asked, user answers, postings fetched vs. analyzed, retries used, assumptions, API errors)
