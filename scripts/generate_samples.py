import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.types import Command

from app.config import Settings
from app.graph import nodes
from app.graph.builder import build_graph, inspect_interrupt
from app.graph.state import (
    BatchExtraction,
    HiringRequest,
    IntakeAssessment,
    RefinedRequestOutput,
    SearchPlan,
)
from app.tools.adzuna import AdzunaSearchInput
from cli import write_run

RUNS = (
    ("clear_data_analyst_bangalore", "Data Analyst, Bangalore", None),
    ("ambiguous_engineer_texas", "Engineer, Texas", "Senior Software Engineer in Austin, TX, hybrid or remote"),
)
DEMO_NOTE = "Synthetic demo. The employers, postings, skills and salary figures are fictional and illustrate the workflow."
DEMO_SKILLS = {"in": ["SQL", "Python", "Power BI", "Tableau"], "us": ["Python", "Postgres", "AWS", "Docker"]}


def _demo_structured(schema, prompt, data, *, reasoning=False):
    if schema is IntakeAssessment:
        if data["raw_input"] == "Engineer, Texas":
            return IntakeAssessment(parsed_request=HiringRequest(role="Engineer", location="Texas"), is_clear=False,
                                    clarifying_questions=["Which engineering specialty and seniority should we target?",
                                                          "Which Texas metro or remote market should we search?"])
        return IntakeAssessment(parsed_request=HiringRequest(role="Data Analyst", location="Bangalore, India",
                                                            country_code="in", currency="INR"), is_clear=True)
    if schema is RefinedRequestOutput:
        return RefinedRequestOutput(parsed_request=HiringRequest(role="Senior Software Engineer", location="Austin, TX",
                                                                 seniority="Senior", work_mode="hybrid"))
    if schema is SearchPlan:
        if "plan" in data:
            return SearchPlan.model_validate(data["plan"])
        request = data["request"]
        is_india = request["country_code"] == "in"
        return SearchPlan(title_variants=[request["role"], "BI Analyst" if is_india else "Senior Software Developer"],
                          location_query="Bangalore" if is_india else "Austin", country_code=request["country_code"],
                          rationale="Sample the primary title and a close market synonym.")
    if schema is BatchExtraction:
        return BatchExtraction(batch_id=data["batch_id"], posting_count=len(data["postings"]), posting_skills=[
            {"posting_id": row["posting_id"], "skills": row["description"].split(", ")}
            for row in data["postings"]
        ])
    raise nodes.ModelInvocationError("Synthetic demos use the deterministic brief renderer.")


@tool(args_schema=AdzunaSearchInput)
def search_adzuna_jobs(what: str, country_code: str = "us", where: str = "", max_days_old: int = 30,
                       page: int = 1, results_per_page: int = 50) -> str:
    """Return fictional postings for the offline sample only."""
    count = 18 if country_code == "in" else 9
    skills = DEMO_SKILLS[country_code]
    currency, base, step = ("INR", 550_000, 30_000) if country_code == "in" else ("USD", 105_000, 3_000)
    now = datetime.now(UTC)
    rows = []
    for index in range(count):
        employer = index if index < 10 else index - 10
        location = where if index < 10 else f"{where} metro"
        salary = base + step * index if index % 5 != 0 else None
        description = ", ".join([skills[0], skills[1], skills[2 + index % 2]])
        rows.append({"id": f"demo-{country_code}-{index}", "title": what, "company": f"Fictional Employer {employer + 1}",
                     "location": location, "description": description, "salary_min": salary,
                     "salary_max": salary + 4 * step if salary else None, "salary_is_predicted": index % 7 == 1,
                     "currency": currency, "created_at": (now - timedelta(days=index, hours=12)).isoformat(),
                     "search_variant": what})
    # Both approved variants see identical IDs. This fixture exercises cross-query deduplication.
    return json.dumps({"status": "ok", "query": {"what": what, "where": where, "page": page},
                       "total_available": count, "fetched_count": len(rows), "postings": rows, "error": None})


def _execute(graph, *, synthetic: bool) -> list[tuple[str, dict]]:
    results = []
    for name, request, simulated_answer in RUNS:
        config = {"configurable": {"thread_id": str(uuid4()), "auto_approve_plan": False}}
        graph.invoke({"raw_input": request, "user_id": "sample_runner",
                      "assumptions": [DEMO_NOTE] if synthetic else []}, config)
        payload = inspect_interrupt(graph, config)
        if simulated_answer is not None:
            if not payload or payload["type"] != "clarification":
                raise RuntimeError(f"Expected the ambiguous run to ask clarifying questions: {request}")
            graph.invoke(Command(resume=simulated_answer), config)
            payload = inspect_interrupt(graph, config)
        if not payload or payload["type"] != "plan_approval":
            raise RuntimeError(f"Expected the search plan approval pause for {request}")
        state = graph.invoke(Command(resume="approve"), config)
        notes = state["market_brief"].run_notes
        if not synthetic and notes.api_errors and notes.raw_postings_fetched == 0:
            raise RuntimeError(f"Live search failed for {request}. {' '.join(notes.api_errors)}")
        if synthetic:
            state["markdown_brief"] = f"> **Synthetic demo** · {DEMO_NOTE.removeprefix('Synthetic demo. ')}\n\n{state['markdown_brief']}"
        results.append((name, state))
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the two Market Scout sample runs.")
    parser.add_argument("--synthetic", action="store_true", help="Generate clearly labeled samples without API calls")
    parser.add_argument("--output-dir", type=Path, default=Path("samples"))
    args = parser.parse_args()
    try:
        if args.synthetic:
            with (patch.object(nodes, "_structured", _demo_structured),
                  patch.object(nodes, "_fetch_model", return_value=AIMessage(content="Use the approved demo variants.")),
                  patch.object(nodes, "search_adzuna_jobs", search_adzuna_jobs)):
                results = _execute(build_graph(), synthetic=True)
        else:
            settings = Settings()
            keys = {"gemini": settings.google_api_key, "openai": settings.openai_api_key, "anthropic": settings.anthropic_api_key}
            if not settings.adzuna_app_id or not settings.adzuna_app_key.get_secret_value():
                raise RuntimeError("Set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env before generating live samples.")
            if not (keys[settings.llm_provider] or (settings.fallback_model and keys.get(settings.fallback_provider))):
                raise RuntimeError("Set the API key for the configured primary or fallback model in .env.")
            results = _execute(build_graph(), synthetic=False)
        for name, state in results:
            write_run(state, args.output_dir / name, source="synthetic_demo" if args.synthetic else "adzuna")
            print(f"Wrote {args.output_dir / name}")
    except (OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
