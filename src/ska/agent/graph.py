"""Assemble the Agent StateGraph.

The graph is compiled without a checkpointer, so every invocation starts from
fresh state and nothing carries over between requests.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from ska.agent.nodes import (
    GRADE_NEXT_GENERATE,
    GRADE_NEXT_REWRITE,
    ROUTE_NEXT_REFUSE,
    ROUTE_NEXT_RETRIEVE,
    VALIDATE_NEXT_RESPOND,
    AgentDeps,
    AgentNodes,
    AgentState,
    after_grade,
    after_route,
    after_validate,
)

# "route" is already a state key, so the node needs a different id.
ROUTE_NODE = "route_question"


def build_graph(nodes: AgentNodes):
    """Wire the nodes and conditional edges of the design diagram and compile."""
    g = StateGraph(AgentState)
    g.add_node(ROUTE_NODE, nodes.route)
    g.add_node("retrieve", nodes.retrieve)
    g.add_node("grade", nodes.grade)
    g.add_node("rewrite", nodes.rewrite)
    g.add_node("generate", nodes.generate)
    g.add_node("validate", nodes.validate)
    g.add_node("refuse", nodes.refuse)

    g.add_edge(START, ROUTE_NODE)
    g.add_conditional_edges(
        ROUTE_NODE,
        after_route,
        {ROUTE_NEXT_REFUSE: "refuse", ROUTE_NEXT_RETRIEVE: "retrieve"},
    )
    g.add_edge("retrieve", "grade")
    # after_grade allows one rewrite: attempt 1 -> rewrite, attempt 2 -> refuse
    g.add_conditional_edges(
        "grade",
        after_grade,
        {
            GRADE_NEXT_GENERATE: "generate",
            GRADE_NEXT_REWRITE: "rewrite",
            ROUTE_NEXT_REFUSE: "refuse",
        },
    )
    g.add_edge("rewrite", "retrieve")
    g.add_edge("generate", "validate")
    g.add_conditional_edges(
        "validate",
        after_validate,
        {VALIDATE_NEXT_RESPOND: END, ROUTE_NEXT_REFUSE: "refuse"},
    )
    g.add_edge("refuse", END)
    return g.compile()  # no checkpointer: fresh state per invocation


def build_agent(deps: AgentDeps):
    return build_graph(AgentNodes(deps))


def run_agent(deps: AgentDeps, question: str, team: str) -> dict:
    """Run one question for ``team`` from a fresh state and return the final state."""
    return build_agent(deps).invoke({"question": question, "team": team})
