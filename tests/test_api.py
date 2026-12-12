from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_graph_flow import mock_graph as mock_graph  # noqa: PLC0414 - re-export the pytest fixture

from api.main import ApiSettings, create_app


@pytest.fixture
def api_app(tmp_path, mock_graph):
    return create_app(ApiSettings(
        sqlite_db_path=str(tmp_path / "api.sqlite"), frontend_origin="https://scout.example",
        llm_provider="openai", primary_model="test-primary", reasoning_model="test-reasoning",
    ))


@pytest.fixture
def client(api_app):
    with TestClient(api_app) as test_client:
        yield test_client


def start(client, raw_input="Data Analyst, Bangalore", *, auto_approve=True):
    result = client.post("/api/runs", json={
        "raw_input": raw_input, "user_id": "csm", "auto_approve_plan": auto_approve,
    })
    assert result.status_code == 200, result.text
    return result.json()


def resume(client, thread_id, answer, *, auto_approve=True, user_id="csm"):
    return client.post(f"/api/runs/{thread_id}/resume", json={
        "response": answer, "user_id": user_id, "auto_approve_plan": auto_approve,
    })


def test_clear_run_completes_in_one_call(client, api_app):
    graph = api_app.state.graph
    result = start(client)
    assert result["status"] == "complete"
    assert result["interrupt_payload"] is None
    assert result["market_brief"]["run_notes"]["postings_analyzed"] == 16
    assert result["aggregated_metrics"]["total_postings"] == 16
    assert "## Executive Summary" in result["markdown_brief"]
    assert len(result["sample_postings"]) == 15
    assert {"id", "title", "company", "location", "url"} == result["sample_postings"][0].keys()
    assert client.get(f"/api/runs/{result['thread_id']}").json() == result
    assert api_app.state.graph is graph


def test_clarification_resumes_on_the_same_thread(client):
    paused = start(client, "Engineer, Texas")
    assert paused["status"] == "paused_clarify"
    assert paused["interrupt_payload"] == {
        "type": "clarification", "questions": ["Which specialty?", "Which city?"],
        "parsed_so_far": {"role": "Engineer", "location": "Texas", "country_code": "us",
                          "seniority": None, "work_mode": "any", "currency": "USD"},
    }
    thread_id = paused["thread_id"]
    assert client.get(f"/api/runs/{thread_id}").json() == paused
    reply = "Software Engineer in Austin, TX, pay in GBP"
    finished = resume(client, thread_id, reply)
    assert finished.status_code == 200, finished.text
    assert finished.json()["status"] == "complete"
    assert finished.json()["thread_id"] == thread_id
    assert finished.json()["market_brief"]["run_notes"]["user_answers"] == reply
    assert client.get("/api/preferences/csm").json() == {"user_id": "csm", "preferences": {"default_currency": "GBP"}}


def test_plan_approval_validates_and_executes_edits(client, mock_graph):
    _, counters, _ = mock_graph
    paused = start(client, auto_approve=False)
    thread_id = paused["thread_id"]
    assert paused["status"] == "paused_plan"
    assert paused["interrupt_payload"]["type"] == "plan_approval"
    assert not counters["queries"]
    assert resume(client, thread_id, {"max_days_old": 1}).status_code == 422
    assert resume(client, thread_id, {"country_code": "au"}).status_code == 422
    assert resume(client, thread_id, "approve", user_id="other").status_code == 404
    assert client.get(f"/api/runs/{thread_id}").json() == paused
    finished = resume(client, thread_id, {
        "title_variants": ["BI Analyst"], "location_query": "Bengaluru", "max_days_old": 45,
    })
    assert finished.status_code == 200, finished.text
    assert finished.json()["status"] == "complete"
    assert finished.json()["thread_id"] == thread_id
    query = counters["queries"][0]
    assert (query["what"], query["where"], query["max_days_old"]) == ("BI Analyst", "Bengaluru", "45")
    assert resume(client, thread_id, "approve").status_code == 409


def test_checkpoint_survives_a_new_server_lifespan(api_app):
    with TestClient(api_app) as first_client:
        paused = start(first_client, "Engineer, Texas", auto_approve=False)
    with TestClient(api_app) as second_client:
        thread_id = paused["thread_id"]
        assert second_client.get(f"/api/runs/{thread_id}").json() == paused
        reply = resume(second_client, thread_id, "Software Engineer in Austin, TX", auto_approve=False)
        assert reply.json()["status"] == "paused_plan"
        assert resume(second_client, thread_id, "approve").json()["status"] == "complete"


def test_health_cors_and_unknown_runs(client):
    assert client.get("/api/health").json() == {
        "status": "ok", "llm_provider": "openai", "primary_model": "test-primary", "reasoning_model": "test-reasoning",
    }
    for origin in ("http://localhost:5173", "https://scout.example"):
        response = client.options("/api/runs", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type",
        })
        assert response.status_code == 200
        assert response.headers["Access-Control-Allow-Origin"] == origin
    assert client.get(f"/api/runs/{uuid4()}").status_code == 404
    assert client.get("/api/preferences/new-user").json() == {"user_id": "new-user", "preferences": {}}
