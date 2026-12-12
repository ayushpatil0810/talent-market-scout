from typing import Literal

from langchain_core.messages import AIMessage
from langgraph.types import Send

from app.config import Settings
from app.graph.state import MarketScoutState


def route_after_intake(state: MarketScoutState) -> Literal["plan_search_node", "clarify_user_node"]:
    return "plan_search_node" if state["is_clear"] else "clarify_user_node"


def route_after_fetch_agent(state: MarketScoutState) -> Literal["fetch_tools", "dedupe_filter_node"]:
    last = state["fetch_messages"][-1]
    return "fetch_tools" if isinstance(last, AIMessage) and last.tool_calls else "dedupe_filter_node"


def route_to_batches(state: MarketScoutState) -> str | list[Send]:
    postings = state["deduped_postings"]
    if not postings:
        return "aggregate_metrics_node"
    size = Settings().batch_size
    request = state["parsed_request"]
    return [Send("analyze_batch_worker", {"batch_id": index, "postings": postings[start:start + size],
                                         "target_role": request.role, "target_currency": request.currency})
            for index, start in enumerate(range(0, len(postings), size))]


def route_after_dedupe(state: MarketScoutState) -> str | list[Send]:
    settings = Settings()
    if len(state["deduped_postings"]) < settings.min_postings_threshold and state["retry_count"] < settings.max_search_retries:
        return "broaden_plan_node"
    return route_to_batches(state)
