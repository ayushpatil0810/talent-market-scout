from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.config import Provider
from app.graph.state import MarketBrief

UserId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^/]+$")]
RunStatus = Literal["paused_clarify", "paused_plan", "complete", "error"]


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    llm_provider: Provider
    primary_model: str
    reasoning_model: str


class PreferencesResponse(BaseModel):
    user_id: UserId
    preferences: dict[str, str] = Field(default_factory=dict)


class RunOptions(BaseModel):
    user_id: UserId
    auto_approve_plan: bool = False


class StartRunRequest(RunOptions):
    raw_input: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]


class ResumeRunRequest(RunOptions):
    response: str | dict[str, Any]


class SamplePosting(BaseModel):
    id: str
    title: str
    company: str
    location: str
    url: str


class RunResponse(BaseModel):
    thread_id: str
    status: RunStatus
    interrupt_payload: dict[str, Any] | None = None
    market_brief: MarketBrief | None = None
    markdown_brief: str | None = None
    aggregated_metrics: dict[str, Any] | None = None
    sample_postings: list[SamplePosting] = Field(default_factory=list)
