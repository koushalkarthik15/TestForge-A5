"""Compile effectful boundary nodes around a serialized, validated FunctionState."""

from collections.abc import Callable
from typing import Any, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from testforge.core.config import Settings
from testforge.core.models import FunctionState
from testforge.graph.routing import route


class Envelope(TypedDict):
    state: dict[str, Any]


def build_graph(
    nodes: dict[str, Callable[[FunctionState], FunctionState]],
    settings: Settings,
    checkpointer: SqliteSaver,
) -> Any:
    """Checkpoint only JSON primitives; do not deserialize arbitrary model objects."""
    graph = StateGraph(Envelope)

    def wrap(operation: Callable[[FunctionState], FunctionState]) -> Callable[[Envelope], Envelope]:
        def apply(envelope: Envelope) -> Envelope:
            state = FunctionState.model_validate(envelope["state"])
            return {"state": operation(state).model_dump(mode="json")}

        return apply

    for name, operation in nodes.items():
        graph.add_node(name, RunnableLambda(wrap(operation)))
    graph.add_edge(START, "writer")
    for name in ("writer", "validate", "autofix", "critic"):
        graph.add_conditional_edges(
            name,
            lambda envelope: (
                route(FunctionState.model_validate(envelope["state"]), settings).destination
            ),
            {stage: stage for stage in nodes},
        )
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)
