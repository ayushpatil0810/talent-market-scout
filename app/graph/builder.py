import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.sqlite import SqliteStore

from app.config import Settings
from app.graph import edges, nodes
from app.graph.state import MarketScoutState


def _serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=[
        ("app.graph.state", model) for model in ("HiringRequest", "SearchPlan", "JobPosting", "BatchExtraction", "MarketBrief")
    ])


def build_graph(checkpointer: BaseCheckpointSaver | None = None, store: BaseStore | None = None) -> CompiledStateGraph:
    graph = StateGraph(MarketScoutState)
    for node in (nodes.intake_node, nodes.clarify_user_node, nodes.refine_request_node, nodes.plan_search_node,
                 nodes.approve_plan_node, nodes.fetch_agent_node, nodes.dedupe_filter_node, nodes.broaden_plan_node,
                 nodes.analyze_batch_worker, nodes.aggregate_metrics_node, nodes.generate_brief_node, nodes.save_memory_node):
        graph.add_node(node.__name__, node)
    graph.add_node("fetch_tools", ToolNode([nodes.search_adzuna_jobs], messages_key="fetch_messages",
                                          handle_tool_errors="The Adzuna search tool could not complete the query."))
    graph.add_edge(START, "intake_node")
    graph.add_conditional_edges("intake_node", edges.route_after_intake)
    graph.add_edge("clarify_user_node", "refine_request_node")
    graph.add_edge("refine_request_node", "plan_search_node")
    graph.add_edge("plan_search_node", "approve_plan_node")
    graph.add_edge("approve_plan_node", "fetch_agent_node")
    graph.add_conditional_edges("fetch_agent_node", edges.route_after_fetch_agent)
    graph.add_edge("fetch_tools", "fetch_agent_node")
    graph.add_conditional_edges("dedupe_filter_node", edges.route_after_dedupe,
                                ["broaden_plan_node", "analyze_batch_worker", "aggregate_metrics_node"])
    graph.add_edge("broaden_plan_node", "fetch_agent_node")
    graph.add_edge("analyze_batch_worker", "aggregate_metrics_node")
    graph.add_edge("aggregate_metrics_node", "generate_brief_node")
    graph.add_edge("generate_brief_node", "save_memory_node")
    graph.add_edge("save_memory_node", END)
    return graph.compile(checkpointer=checkpointer if checkpointer is not None else MemorySaver(serde=_serializer()),
                         store=store if store is not None else InMemoryStore())


@contextmanager
def open_graph(path: str | Path | None = None) -> Iterator[CompiledStateGraph]:
    database = Path(path if path is not None else Settings().sqlite_db_path)
    database.parent.mkdir(parents=True, exist_ok=True)
    with (closing(sqlite3.connect(database, check_same_thread=False)) as checkpoints,
          closing(sqlite3.connect(database, check_same_thread=False, isolation_level=None)) as preferences):
        yield build_graph(SqliteSaver(checkpoints, serde=_serializer()), SqliteStore(preferences))


def inspect_interrupt(graph: CompiledStateGraph, config: RunnableConfig) -> dict | None:
    return next((item.value for task in graph.get_state(config).tasks for item in task.interrupts), None)
