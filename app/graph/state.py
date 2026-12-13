import operator
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field, StringConstraints, model_validator

CountryCode = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z]{2}$")]
Currency = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[a-zA-Z]{3}$")]
WorkMode = Literal["remote", "hybrid", "onsite", "any"]
Confidence = Literal["High", "Medium", "Low"]


class HiringRequest(BaseModel):
    role: str = Field(description="Specific job title, or an empty string if unknown")
    location: str = Field(description="City, metro, or remote market, or an empty string if unknown")
    country_code: CountryCode = "us"
    seniority: str | None = None
    work_mode: WorkMode | None = "any"
    currency: Currency = "USD"


class IntakeAssessment(BaseModel):
    parsed_request: HiringRequest
    is_clear: bool
    ambiguity_reasons: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list, max_length=3)


class RefinedRequestOutput(BaseModel):
    parsed_request: HiringRequest
    assumptions: list[str] = Field(default_factory=list)


class SearchPlan(BaseModel):
    title_variants: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] = Field(
        min_length=1, max_length=4, description="Primary job title and close market synonyms"
    )
    location_query: str = Field(description="Adzuna 'where' query or empty for a country-wide search")
    country_code: CountryCode
    max_days_old: int = Field(default=30, ge=7, le=180)
    target_postings: int = Field(default=100, ge=20, le=300)
    rationale: str


class JobPosting(BaseModel):
    id: str
    title: str
    company: str
    location: str
    description: str
    salary_min: float | None = Field(default=None, allow_inf_nan=False)
    salary_max: float | None = Field(default=None, allow_inf_nan=False)
    salary_is_predicted: bool = False
    currency: Currency = "USD"
    created_at: str = ""
    url: str = ""
    search_variant: str = ""


class TextSalaryExtraction(BaseModel):
    posting_id: str
    min_amount: float | None = Field(default=None, allow_inf_nan=False)
    max_amount: float | None = Field(default=None, allow_inf_nan=False)
    currency: Currency = "USD"
    period: Literal["annual", "monthly", "daily", "hourly"] = "annual"


class PostingSkillExtraction(BaseModel):
    posting_id: str
    skills: list[str] = Field(default_factory=list)


class BatchExtraction(BaseModel):
    batch_id: int = Field(ge=0)
    posting_count: int = Field(ge=0)
    posting_skills: list[PostingSkillExtraction] = Field(default_factory=list)
    text_extracted_salaries: list[TextSalaryExtraction] = Field(default_factory=list)
    extraction_failed: bool = False


class Insight(BaseModel):
    category: Literal["demand", "compensation", "skills", "market_dynamics"]
    finding: str
    confidence: Confidence
    evidence_count: int = Field(ge=0)


class Recommendations(BaseModel):
    suggested_job_title: str
    salary_band: str
    top_skills_to_lead_with: list[str] = Field(max_length=7)


class RunNotes(BaseModel):
    questions_asked: list[str] = Field(default_factory=list)
    user_answers: str | None = None
    raw_postings_fetched: int = Field(default=0, ge=0)
    postings_analyzed: int = Field(default=0, ge=0)
    retries_used: int = Field(default=0, ge=0, le=2)
    assumptions: list[str] = Field(default_factory=list)
    api_errors: list[str] = Field(default_factory=list)


class MarketBrief(BaseModel):
    role: str
    location: str
    currency: Currency
    summary: str
    insights: list[Insight] = Field(min_length=3, max_length=8)
    recommendations: Recommendations
    hiring_outlook: Literal["Favourable", "Competitive", "Hard to fill"]
    hiring_outlook_reason: str
    run_notes: RunNotes = Field(default_factory=RunNotes)

    @model_validator(mode="after")
    def include_required_dimensions(self) -> "MarketBrief":
        if not {"demand", "compensation", "skills"}.issubset(item.category for item in self.insights):
            raise ValueError("The brief needs each of demand, compensation, and skills")
        return self


class BatchWorkerInput(TypedDict):
    batch_id: int
    postings: list[JobPosting]
    target_role: str
    target_currency: str


class MarketScoutState(TypedDict, total=False):
    user_id: str
    raw_input: str | HiringRequest
    user_preferences: dict[str, str]
    explicit_preferences: dict[str, str]
    parsed_request: HiringRequest
    is_clear: bool
    clarifying_questions: list[str]
    user_answers: str | None
    assumptions: Annotated[list[str], operator.add]
    search_plan: SearchPlan
    plan_approved: bool
    fetch_messages: Annotated[list[AnyMessage], add_messages]
    raw_postings: list[JobPosting]
    deduped_postings: list[JobPosting]
    retry_count: int
    location_broadened: bool
    api_errors: Annotated[list[str], operator.add]
    batch_results: Annotated[list[BatchExtraction], operator.add]
    aggregated_metrics: dict[str, Any]
    market_brief: MarketBrief
    markdown_brief: str
