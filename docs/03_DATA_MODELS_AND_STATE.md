# Data Models & Typed Graph State Specification

File location: `app/graph/state.py`

All schemas use **Pydantic v2** (`BaseModel`, `Field`) for strict validation and `.with_structured_output()` compatibility. The LangGraph state uses `TypedDict` with explicit reducers.

---

## 1. Pydantic Sub-Models

```python
from __future__ import annotations

import operator
from typing import Annotated, Any, Literal, Optional, TypedDict
from pydantic import BaseModel, Field
from langgraph.graph.message import add_messages


class HiringRequest(BaseModel):
    role: str = Field(description="Specific job role or title, e.g., 'Data Analyst', 'Senior Backend Engineer'")
    location: str = Field(description="City, metro area, or 'Remote' + country, e.g., 'Bangalore, India' or 'Austin, TX'")
    country_code: str = Field(
        default="us",
        description="ISO 2-letter Adzuna country code: us, gb, in, ca, au, de, fr, nl, sg, nz, br, pl, za, etc."
    )
    seniority: Optional[str] = Field(default=None, description="e.g., 'Entry', 'Mid', 'Senior', 'Staff', 'Lead'")
    work_mode: Optional[Literal["remote", "hybrid", "onsite", "any"]] = Field(default="any")
    currency: str = Field(default="USD", description="3-letter ISO currency code, e.g., 'USD', 'INR', 'GBP', 'EUR'")


class IntakeAssessment(BaseModel):
    parsed_request: HiringRequest
    is_clear: bool = Field(
        description="True ONLY if both role specialization and actionable location are clear enough to search."
    )
    ambiguity_reasons: list[str] = Field(
        default_factory=list,
        description="Why the request is ambiguous (empty if is_clear is True)."
    )
    clarifying_questions: list[str] = Field(
        default_factory=list,
        max_length=3,
        description="1 to 3 concise, targeted clarifying questions when is_clear is False; empty list if is_clear is True."
    )


class RefinedRequestOutput(BaseModel):
    parsed_request: HiringRequest
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit assumptions made if the user's answer was vague or partial."
    )


class SearchPlan(BaseModel):
    title_variants: list[str] = Field(
        min_length=1,
        max_length=4,
        description="1-4 realistic job title search queries to capture market postings."
    )
    location_query: str = Field(description="Location string passed to Adzuna 'where' parameter (empty string for country-wide).")
    country_code: str = Field(description="ISO 2-letter Adzuna country code.")
    max_days_old: int = Field(default=30, ge=7, le=180)
    target_postings: int = Field(default=100, ge=20, le=300)
    rationale: str = Field(description="Brief explanation of the search strategy.")


class JobPosting(BaseModel):
    id: str
    title: str
    company: str
    location: str
    description: str
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    salary_is_predicted: bool = False
    currency: str = "USD"
    created_at: str = ""
    url: str = ""
    search_variant: str = ""


class TextSalaryExtraction(BaseModel):
    posting_id: str
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    currency: str = "USD"
    period: Literal["annual", "monthly", "daily", "hourly"] = "annual"


class PostingSkillExtraction(BaseModel):
    posting_id: str
    skills: list[str] = Field(
        default_factory=list,
        description="Canonicalized skills mentioned in this posting (deduped within posting)."
    )


class BatchExtraction(BaseModel):
    batch_id: int
    posting_count: int
    posting_skills: list[PostingSkillExtraction] = Field(default_factory=list)
    text_extracted_salaries: list[TextSalaryExtraction] = Field(default_factory=list)


class Insight(BaseModel):
    category: Literal["demand", "compensation", "skills", "market_dynamics"]
    finding: str = Field(description="Concrete, evidence-backed finding referencing exact numbers from metrics.")
    confidence: Literal["High", "Medium", "Low"]
    evidence_count: int = Field(ge=0, description="Exact number of relevant postings supporting this insight.")


class Recommendations(BaseModel):
    suggested_job_title: str
    salary_band: str = Field(description="Recommended annual salary band in target currency, or caveat if pay data is scarce.")
    top_skills_to_lead_with: list[str] = Field(min_length=1, max_length=7)


class RunNotes(BaseModel):
    questions_asked: list[str] = Field(default_factory=list)
    user_answers: Optional[str] = None
    raw_postings_fetched: int = 0
    postings_analyzed: int = 0
    retries_used: int = 0
    assumptions: list[str] = Field(default_factory=list)
    api_errors: list[str] = Field(default_factory=list)


class MarketBrief(BaseModel):
    role: str
    location: str
    currency: str
    summary: str = Field(description="2-3 crisp executive sentences summarizing the talent market.")
    insights: list[Insight] = Field(min_length=3, max_length=8)
    recommendations: Recommendations
    hiring_outlook: Literal["Favourable", "Competitive", "Hard to fill"]
    hiring_outlook_reason: str = Field(description="Single concise sentence justifying the hiring outlook.")
    run_notes: RunNotes = Field(default_factory=RunNotes)
```

---

## 2. Main LangGraph State & Worker State

```python
class BatchWorkerInput(TypedDict):
    batch_id: int
    postings: list[JobPosting]
    target_role: str
    target_currency: str


class MarketScoutState(TypedDict):
    # Identity & Memory
    user_id: str
    raw_input: str
    user_preferences: dict[str, Any]

    # Step 1 & Step 2 (Intake & HITL #1)
    parsed_request: Optional[HiringRequest]
    is_clear: bool
    clarifying_questions: list[str]
    user_answers: Optional[str]
    assumptions: Annotated[list[str], operator.add]

    # Step 3 (Planning, HITL #2, Fetching, Retry Loop)
    search_plan: Optional[SearchPlan]
    plan_approved: bool
    fetch_messages: Annotated[list[Any], add_messages]
    raw_postings: list[JobPosting]
    deduped_postings: list[JobPosting]
    retry_count: int
    api_errors: Annotated[list[str], operator.add]

    # Step 4 (Parallel Map-Reduce & Pure Python Aggregation)
    batch_results: Annotated[list[BatchExtraction], operator.add]
    aggregated_metrics: Optional[dict[str, Any]]

    # Step 5 (Final Output)
    market_brief: Optional[MarketBrief]
    markdown_brief: Optional[str]
```

---

## 3. State Invariants (Enforced by Code & Tests)
1. `retry_count` starts at `0` and MUST NEVER exceed `2`.
2. `clarifying_questions` has length `0` when `is_clear == True`, and length `1..3` when `is_clear == False`.
3. `batch_results` uses `operator.add` so parallel `Send()` workers safely append without overwriting each other.
4. `market_brief.run_notes` is deterministically populated from state fields in `generate_brief_node` after LLM generation, ensuring zero hallucinated run metadata.
