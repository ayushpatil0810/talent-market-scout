import sqlite3
from uuid import uuid4

import streamlit as st
from langgraph.types import Command
from pydantic import ValidationError

from app.analysis.renderer import markdown_text, money
from app.graph.builder import inspect_interrupt, open_graph
from app.graph.state import SearchPlan

DEMO_REQUESTS = {
    "Clear": "Data Analyst, Bangalore",
    "Ambiguous": "Engineer, Texas",
    "Niche": "Quantum Compiler Engineer, Boise",
}


def _new_run() -> None:
    st.session_state.update(thread_id=str(uuid4()), status="idle", hiring_request="")


def _fill_request(request: str) -> None:
    st.session_state.hiring_request = request


def _show_brief(state: dict) -> None:
    brief = state["market_brief"]
    notes = brief.run_notes
    metrics = state["aggregated_metrics"]
    outlook, postings, median_pay, disclosure = st.columns(4)
    outlook.metric("Hiring outlook", brief.hiring_outlook)
    postings.metric("Postings analyzed", notes.postings_analyzed)
    median_pay.metric("Median annual pay", money(metrics["median"], brief.currency))
    disclosure.metric("Pay disclosure", f"{metrics['disclosure_rate_pct']:.1f}%")
    st.markdown(state["markdown_brief"])
    json_column, markdown_column = st.columns(2)
    json_column.download_button("Download JSON", brief.model_dump_json(indent=2), "brief.json", mime="application/json")
    markdown_column.download_button("Download Markdown", state["markdown_brief"], "brief.md", mime="text/markdown")

    with st.expander("Evidence & Run Trace (Audit Trail)"):
        st.write(f"{notes.raw_postings_fetched} raw postings · {notes.postings_analyzed} analyzed · {notes.retries_used} search retries")
        if notes.api_errors:
            st.markdown("**API errors**")
            for error in notes.api_errors:
                st.write(error)
        st.markdown("**Confidence ceilings**")
        st.json(metrics["confidence_ceilings"])
        st.markdown("**Sample postings**")
        evidence = [{"Title": row.title, "Employer": row.company, "Location": row.location,
                     "Posting": row.url if row.url.startswith(("https://", "http://")) else None}
                    for row in state["deduped_postings"][:10]]
        if evidence:
            st.dataframe(evidence, hide_index=True, column_config={"Posting": st.column_config.LinkColumn("Posting")})
        else:
            st.caption("No relevant postings were available to inspect.")
        st.markdown("**Market brief JSON**")
        st.json(brief.model_dump(mode="json"), expanded=False)


def _invoke(graph, graph_input, config) -> None:
    with st.spinner("Scouting the market…"):
        graph.invoke(graph_input, config)
        pause = inspect_interrupt(graph, config)
    st.session_state.status = {"clarification": "paused_clarify", "plan_approval": "paused_plan"}.get(
        pause["type"] if pause else None, "complete"
    )
    st.rerun()


def main() -> None:
    st.set_page_config(page_title="Talent Market Scout", layout="wide")
    st.title("Talent Market Scout")
    if "thread_id" not in st.session_state:
        _new_run()
    status = st.session_state.status
    config = {"configurable": {"thread_id": st.session_state.thread_id,
                               "auto_approve_plan": st.session_state.get("auto_approve_plan", False)}}

    try:
        with open_graph() as graph:
            with st.sidebar:
                st.button("New Run", on_click=_new_run)
                user_id = st.text_input("User ID", value="default_csm", key="user_id", disabled=status != "idle").strip()
                auto_approve = st.checkbox("Auto-approve search plan", key="auto_approve_plan", disabled=status != "idle")
                config["configurable"]["auto_approve_plan"] = auto_approve
                saved = graph.store.get((user_id, "preferences"), "defaults") if user_id else None
                if saved and saved.value.get("default_currency"):
                    st.caption(f"Saved currency · {saved.value['default_currency']}")
                if saved and saved.value.get("default_work_mode"):
                    st.caption(f"Saved work mode · {saved.value['default_work_mode']}")
                for label, example in DEMO_REQUESTS.items():
                    st.button(f"{label}: {example}", on_click=_fill_request, args=(example,), disabled=status != "idle")

            if status == "idle":
                with st.form("hiring_request_form"):
                    request = st.text_area("Hiring request", key="hiring_request",
                                           placeholder="Data Analyst, Bangalore")
                    submitted = st.form_submit_button("Scout Market", type="primary")
                if submitted:
                    if request.strip() and user_id:
                        _invoke(graph, {"raw_input": request.strip(), "user_id": user_id}, config)
                    else:
                        st.error("Enter a hiring request and user ID to start.")
                return

            pause = inspect_interrupt(graph, config)
            if pause and pause["type"] == "clarification":
                st.header("Clarify the hiring request")
                for index, question in enumerate(pause["questions"], start=1):
                    st.markdown(f"{index}. {markdown_text(question)}")
                with st.form(f"clarification_{st.session_state.thread_id}"):
                    answer = st.text_area("Your answers")
                    submitted = st.form_submit_button("Resume Analysis", type="primary")
                if submitted:
                    _invoke(graph, Command(resume=answer), config)
            elif pause and pause["type"] == "plan_approval":
                plan = pause["search_plan"]
                st.header("Review the search plan")
                st.write(plan["rationale"])
                st.caption(f"Adzuna market · {plan['country_code'].upper()}")
                with st.form(f"search_plan_{st.session_state.thread_id}"):
                    titles = st.text_input("Title variants, separated by commas", value=", ".join(plan["title_variants"]))
                    location = st.text_input("Search location", value=plan["location_query"], placeholder="Country-wide")
                    days = st.number_input("Maximum posting age in days", min_value=7, max_value=180, value=plan["max_days_old"])
                    submitted = st.form_submit_button("Approve & Fetch Postings", type="primary")
                if submitted:
                    edits = {"title_variants": [title.strip() for title in titles.split(",") if title.strip()],
                             "location_query": location.strip(), "max_days_old": days}
                    try:
                        SearchPlan.model_validate(plan | edits)
                    except ValidationError:
                        st.error("Enter one to four title variants and a posting age between 7 and 180 days.")
                    else:
                        _invoke(graph, Command(resume=edits), config)
            else:
                state = graph.get_state(config).values
                if state.get("market_brief"):
                    _show_brief(state)
                else:
                    st.error("The saved run is unavailable. Use New Run to start another search.")
    except (OSError, sqlite3.Error, ValidationError):
        st.error("Could not load the run. Check the .env settings and access to the local SQLite database.")


if __name__ == "__main__":
    main()
