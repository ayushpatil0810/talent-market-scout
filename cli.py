import argparse
import json
import sqlite3
import sys
from pathlib import Path
from uuid import uuid4

from langgraph.types import Command
from pydantic import ValidationError

from app.graph.builder import inspect_interrupt, open_graph
from app.graph.state import MarketScoutState, SearchPlan


def write_run(state: MarketScoutState, directory: Path, *, source: str = "adzuna") -> None:
    directory.mkdir(parents=True, exist_ok=True)
    brief = state["market_brief"]
    raw_input = state["raw_input"]
    log = {
        "source": source,
        "request": raw_input if isinstance(raw_input, str) else raw_input.model_dump(mode="json"),
        "parsed_request": state["parsed_request"].model_dump(mode="json"),
        "run_notes": brief.run_notes.model_dump(mode="json"),
        "search_plan": state["search_plan"].model_dump(mode="json"),
        "aggregated_metrics": state["aggregated_metrics"],
    }
    for name, content in {
        "brief.json": brief.model_dump_json(indent=2) + "\n",
        "brief.md": state["markdown_brief"],
        "run_log.json": json.dumps(log, indent=2, ensure_ascii=False) + "\n",
    }.items():
        (directory / name).write_text(content, encoding="utf-8")


def _plan_response(payload: dict) -> str | dict:
    plan = payload["search_plan"]
    print("\nSearch plan")
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    allowed = {"title_variants", "location_query", "max_days_old"}
    while True:
        value = input("Press Enter to approve, or enter JSON overrides for the titles, location, or age: ").strip()
        if not value or value.casefold() == "approve":
            return "approve"
        try:
            edits = json.loads(value)
            if not isinstance(edits, dict) or set(edits) - allowed:
                raise ValueError("Use a JSON object with only title_variants, location_query, or max_days_old.")
            SearchPlan.model_validate(plan | edits)
            return edits
        except (ValueError, ValidationError) as error:
            print(error, file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="Scout a hiring market and create an evidence-backed brief.")
    parser.add_argument("request", help="Hiring request with a role and location")
    parser.add_argument("--user-id", default="default_csm", help="User ID for saved preferences")
    parser.add_argument("--auto-approve", action="store_true", help="Skip the search plan approval pause")
    parser.add_argument("--save-dir", type=Path, help="Write the JSON brief, Markdown brief and run log here")
    args = parser.parse_args()
    if not args.request.strip() or not args.user_id.strip():
        parser.error("The hiring request and user ID must contain text.")
    config = {"configurable": {"thread_id": str(uuid4()), "auto_approve_plan": args.auto_approve}}

    try:
        with open_graph() as graph:
            state = graph.invoke({"raw_input": args.request, "user_id": args.user_id.strip()}, config)
            while pause := inspect_interrupt(graph, config):
                if pause["type"] == "clarification":
                    print("\nClarification needed")
                    for index, question in enumerate(pause["questions"], start=1):
                        print(f"{index}. {question}")
                    reply = input("Your answers: ")
                else:
                    reply = _plan_response(pause)
                state = graph.invoke(Command(resume=reply), config)
        print(state["markdown_brief"])
        if args.save_dir:
            write_run(state, args.save_dir)
    except (EOFError, KeyboardInterrupt):
        print("\nRun cancelled.", file=sys.stderr)
        return 130
    except (OSError, sqlite3.Error) as error:
        print(f"Could not access the local run files or database. {error}", file=sys.stderr)
        return 1
    except ValidationError:
        print("Check the configuration values in .env and try again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
