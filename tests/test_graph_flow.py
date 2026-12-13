import json
from uuid import uuid4

import httpx
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from tenacity import wait_none

from app.graph import nodes
from app.graph.builder import build_graph, inspect_interrupt, open_graph
from app.graph.state import (
    BatchExtraction,
    HiringRequest,
    IntakeAssessment,
    MarketBrief,
    RefinedRequestOutput,
    SearchPlan,
)
from app.tools.adzuna import _fetch_page, search_adzuna_jobs


def configuration(auto_approve=True):
    return {"configurable": {"thread_id": str(uuid4()), "auto_approve_plan": auto_approve}}


@pytest.fixture
def mock_graph(monkeypatch, respx_mock):
    monkeypatch.setenv("ADZUNA_APP_ID", "test-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "test-key")
    monkeypatch.setenv("MIN_POSTINGS_THRESHOLD", "15")
    monkeypatch.setenv("MAX_SEARCH_RETRIES", "2")
    monkeypatch.setenv("BATCH_SIZE", "40")
    monkeypatch.setattr(_fetch_page.retry, "wait", wait_none())
    counters = {"postings": 16, "queries": [], "batch_sizes": []}

    def respond(http_request):
        args = http_request.url.params
        counters["queries"].append(args)
        total = counters["postings"]
        title = args["what"]
        index = {"Data Analyst": 0, "BI Analyst": 2, "Business Data Analyst": 3, "Data Analytics Specialist": 4}.get(title, 0)
        if args.get("page") == "2" or http_request.url.path.endswith("/2"):
            index = 1
        start = 50 * index if total > 200 else 0
        rows = [{"id": str(i), "title": "Software Engineer" if "Engineer" in title else "Data Analyst",
                 "company": {"display_name": f"Employer {i}"}, "location": {"display_name": args.get("where", "Remote")},
                 "description": "<b>SQL</b> &amp; Python", "salary_min": 100_000, "salary_is_predicted": "0"}
                for i in range(start, min(start + 50, total))]
        return httpx.Response(200, json={"count": total, "results": rows})

    respx_mock.get(host="api.adzuna.com").mock(side_effect=respond)

    def structured(schema, prompt, data, *, reasoning=False):
        if schema is IntakeAssessment:
            ambiguous = data["raw_input"] == "Engineer, Texas"
            request = HiringRequest(role="Engineer" if ambiguous else "Data Analyst",
                                    location="Texas" if ambiguous else "Bangalore", country_code="us" if ambiguous else "in",
                                    currency="USD" if ambiguous else "INR")
            return IntakeAssessment(parsed_request=request, is_clear=not ambiguous,
                                    clarifying_questions=["Which specialty?", "Which city?"] if ambiguous else [])
        if schema is RefinedRequestOutput:
            return RefinedRequestOutput(parsed_request=HiringRequest(role="Software Engineer", location="Austin, TX"),
                                        assumptions=["Assumed Software Engineer in Austin."] if "not sure" in data["user_answers"] else [])
        if schema is SearchPlan:
            if "plan" in data:
                return SearchPlan.model_validate(data["plan"]).model_copy(update={"location_query": ""})
            request = data["request"]
            variants = [request["role"]]
            if counters["postings"] > 200:
                variants.extend(["BI Analyst", "Business Data Analyst", "Data Analytics Specialist"])
            return SearchPlan(title_variants=variants, location_query=request["location"],
                              country_code=request["country_code"], rationale="Sample near the requested location")
        if schema is BatchExtraction:
            counters["batch_sizes"].append(len(data["postings"]))
            return BatchExtraction(batch_id=data["batch_id"], posting_count=len(data["postings"]), posting_skills=[
                {"posting_id": posting["posting_id"], "skills": ["SQL", "Python", "python3"]}
                for posting in data["postings"]
            ])
        assert schema is MarketBrief
        return MarketBrief.model_validate({
            "role": "invented", "location": "invented", "currency": "USD", "summary": "There are 999 jobs.",
            "insights": [{"category": category, "finding": "Invented", "confidence": "High", "evidence_count": 999}
                         for category in ("demand", "compensation", "skills")],
            "recommendations": {"suggested_job_title": "Invented title", "salary_band": "USD 999 annually",
                                "top_skills_to_lead_with": ["Made-up skill", "SQL"]},
            "hiring_outlook": "Competitive", "hiring_outlook_reason": "Employers are advertising the role.",
        })

    def fetch(messages, remaining, plan):
        calls = [nodes._search_call(plan, plan.title_variants[0], 2, "proposed-page-2")] if counters["postings"] > 200 else []
        return AIMessage(content="", tool_calls=calls)

    monkeypatch.setattr(nodes, "_structured", structured)
    monkeypatch.setattr(nodes, "_fetch_model", fetch)
    return build_graph(MemorySaver(), InMemoryStore()), counters, respx_mock


def run(graph, config, request="Data Analyst, Bangalore", user_id="csm"):
    return graph.invoke({"raw_input": request, "user_id": user_id}, config)


def test_clear_flow_and_evidence_guard(mock_graph):
    graph, counters, _ = mock_graph
    config = configuration()
    state = run(graph, config)
    assert inspect_interrupt(graph, config) is None
    brief = state["market_brief"]
    assert isinstance(brief, MarketBrief)
    assert brief.run_notes.postings_analyzed == 16
    assert brief.run_notes.questions_asked == []
    assert [item.evidence_count for item in brief.insights] == [16, 16, 16]
    assert brief.insights[0].confidence == "Medium"
    assert "999" not in state["markdown_brief"]
    assert brief.recommendations.top_skills_to_lead_with == ["SQL", "Python"]
    assert state["raw_postings"][0].description == "SQL & Python"
    assert len(counters["queries"]) == 1
    assert state["aggregated_metrics"]["location_broadened"] is False
    assert "16 relevant postings for Data Analyst in Bangalore" in brief.summary
    assert "INR 1,200,000" in brief.summary
    assert "Python and SQL" in brief.summary


@pytest.mark.parametrize("answer", ["Software Engineer in Austin, TX", "not sure, whatever is standard"])
def test_clarification_resumes_once(mock_graph, answer):
    graph, _, _ = mock_graph
    config = configuration()
    run(graph, config, "Engineer, Texas")
    pause = inspect_interrupt(graph, config)
    assert pause["type"] == "clarification"
    assert 1 <= len(pause["questions"]) <= 3
    state = graph.invoke(Command(resume=answer), config)
    assert inspect_interrupt(graph, config) is None
    notes = state["market_brief"].run_notes
    assert notes.questions_asked == pause["questions"]
    assert notes.user_answers == answer
    if "not sure" in answer:
        assert "Assumed Software Engineer in Austin." in notes.assumptions


@pytest.mark.parametrize(("location", "answer", "country", "currency"), [
    ("Pune", "Pune", "in", "INR"), ("London", "London", "gb", "GBP"),
    ("Pune", "Pune, report pay in US dollars", "in", "USD"),
])
def test_location_clarification_corrects_stale_model_defaults(mock_graph, monkeypatch, location, answer, country, currency):
    graph, _, router = mock_graph
    structured = nodes._structured

    def stale_geography(schema, prompt, data, *, reasoning=False):
        if schema is IntakeAssessment:
            return IntakeAssessment(parsed_request=HiringRequest(role="AI Engineer Intern", location=""), is_clear=False,
                                    clarifying_questions=["Which city?"])
        if schema is RefinedRequestOutput:
            return RefinedRequestOutput(parsed_request=HiringRequest(role="AI Engineer Intern", location=location))
        return structured(schema, prompt, data, reasoning=reasoning)

    monkeypatch.setattr(nodes, "_structured", stale_geography)
    config = configuration()
    run(graph, config, "AI Engineer Intern")
    assert inspect_interrupt(graph, config)["parsed_so_far"]["country_code"] == "us"
    finished = graph.invoke(Command(resume=answer), config)
    assert (finished["parsed_request"].country_code, finished["parsed_request"].currency) == (country, currency)
    assert finished["market_brief"].currency == currency
    assert router.calls and all(f"/jobs/{country}/search/" in call.request.url.path for call in router.calls)
    assert router.calls[0].request.url.params["where"] == location


def test_intake_corrects_stale_model_geography_without_clarification(mock_graph, monkeypatch):
    graph, _, router = mock_graph
    structured = nodes._structured

    def stale_geography(schema, prompt, data, *, reasoning=False):
        if schema is IntakeAssessment:
            return IntakeAssessment(parsed_request=HiringRequest(role="Data Analyst", location="Bangalore"), is_clear=True)
        return structured(schema, prompt, data, reasoning=reasoning)

    monkeypatch.setattr(nodes, "_structured", stale_geography)
    config = configuration()
    finished = run(graph, config)
    assert inspect_interrupt(graph, config) is None
    assert (finished["parsed_request"].country_code, finished["parsed_request"].currency) == ("in", "INR")
    assert "/jobs/in/search/" in router.calls[0].request.url.path


@pytest.mark.parametrize(("retry_location", "broadened"), [("India", True), ("Karnataka", False)])
def test_retry_scope_is_reflected_in_summary_and_confidence(mock_graph, monkeypatch, retry_location, broadened):
    graph, _, router = mock_graph
    structured = nodes._structured

    def broaden(schema, prompt, data, *, reasoning=False):
        if schema is SearchPlan and data.get("retry") == 2:
            return SearchPlan.model_validate(data["plan"]).model_copy(update={"location_query": retry_location})
        return structured(schema, prompt, data, reasoning=reasoning)

    def jobs(request):
        size = 35 if request.url.params["max_days_old"] == "90" else 2
        rows = [{"id": str(i), "title": "Data Analyst", "company": {"display_name": f"Employer {i}"},
                 "location": {"display_name": "Bangalore"}, "salary_min": 600_000} for i in range(size)]
        return httpx.Response(200, json={"count": size, "results": rows})

    monkeypatch.setattr(nodes, "_structured", broaden)
    router.get(host="api.adzuna.com").mock(side_effect=jobs)
    state = run(graph, configuration())
    metrics, brief = state["aggregated_metrics"], state["market_brief"]
    assert state["retry_count"] == 2
    assert state["search_plan"].location_query == ("" if broadened else retry_location)
    assert metrics["location_broadened"] is broadened
    ceiling = "Medium" if broadened else "High"
    assert metrics["confidence_ceilings"]["demand"] == metrics["confidence_ceilings"]["compensation"] == ceiling
    assert brief.insights[0].confidence == brief.insights[1].confidence == ceiling
    assert ("national data" in brief.summary) is broadened
    assert ("city-level postings were scarce" in brief.insights[0].finding) is broadened


def test_plan_approval_applies_edits_before_api_call(mock_graph):
    graph, counters, _ = mock_graph
    config = configuration(auto_approve=False)
    run(graph, config)
    assert inspect_interrupt(graph, config)["type"] == "plan_approval"
    assert not counters["queries"]
    final = graph.invoke(Command(resume={"max_days_old": 45, "location_query": "Bengaluru"}), config)
    assert inspect_interrupt(graph, config) is None
    assert final["search_plan"].max_days_old == 45
    assert counters["queries"][0]["max_days_old"] == "45"
    assert counters["queries"][0]["where"] == "Bengaluru"


@pytest.mark.parametrize("total", [0, 3])
def test_scarce_and_empty_searches_stop_after_two_retries(mock_graph, total):
    graph, counters, _ = mock_graph
    counters["postings"] = total
    state = run(graph, configuration())
    assert state["retry_count"] == 2
    assert [query["max_days_old"] for query in counters["queries"]] == ["30", "60", "60", "90", "90"]
    assert counters["batch_sizes"] == ([3] if total else [])
    assert state["market_brief"].run_notes.postings_analyzed == total
    assert state["market_brief"].insights[0].confidence == "Low"
    if not total:
        assert "No relevant postings" in state["market_brief"].summary


def test_large_run_splits_240_unique_postings_into_six_batches(mock_graph):
    graph, counters, _ = mock_graph
    counters["postings"] = 240
    final = run(graph, configuration())
    assert final["market_brief"].run_notes.postings_analyzed == 240
    assert counters["batch_sizes"] == [40] * 6
    assert sorted(item.batch_id for item in final["batch_results"]) == list(range(6))
    assert len(counters["queries"]) == 5


@pytest.mark.parametrize("failure", [429, 401, "timeout"])
def test_adzuna_errors_are_retried_selectively_and_logged(mock_graph, failure):
    graph, _, router = mock_graph
    route = router.get(host="api.adzuna.com")
    if failure == "timeout":
        route.mock(side_effect=httpx.ReadTimeout("test timeout"))
    else:
        route.respond(failure)
    result = json.loads(search_adzuna_jobs.invoke({"what": "Data Analyst", "country_code": "in"}))
    assert result["status"] == "error" and result["postings"] == []
    assert route.call_count == (1 if failure == 401 else 3)
    state = run(graph, configuration())
    assert result["error"] in state["market_brief"].run_notes.api_errors
    assert "test-key" not in str(state["market_brief"].run_notes.api_errors)


def test_user_preferences_follow_user_across_threads(mock_graph):
    graph, _, _ = mock_graph
    run(graph, configuration(), "Data Analyst, Bangalore, in GBP", user_id="csm_1")
    second = run(graph, configuration(), user_id="csm_1")
    assert second["user_preferences"]["default_currency"] == "GBP"
    assert second["market_brief"].currency == "GBP"
    assert run(graph, configuration(), user_id="csm_2")["market_brief"].currency == "INR"


def test_sqlite_checkpoint_reopens_between_both_pauses(mock_graph, tmp_path):
    path = tmp_path / "scout.sqlite"
    config = configuration(auto_approve=False)
    with open_graph(path) as graph:
        run(graph, config, "Engineer, Texas")
    with open_graph(path) as graph:
        assert inspect_interrupt(graph, config)["type"] == "clarification"
        graph.invoke(Command(resume="Software Engineer in Austin, TX, salaries in GBP"), config)
    with open_graph(path) as graph:
        assert inspect_interrupt(graph, config)["type"] == "plan_approval"
        result = graph.invoke(Command(resume="approve"), config)
        assert result["market_brief"].currency == "GBP"
    with open_graph(path) as graph:
        assert graph.get_state(config).values["market_brief"].run_notes.postings_analyzed == 16
        assert run(graph, configuration())["market_brief"].currency == "GBP"
