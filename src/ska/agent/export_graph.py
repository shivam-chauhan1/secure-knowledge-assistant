"""Write the Agent_Graph_Diagram: ``python -m ska.agent.export_graph``."""
from __future__ import annotations

from pathlib import Path

from ska.agent.graph import build_graph
from ska.agent.nodes import AgentDeps, AgentNodes

OUTPUT_PATH = Path(__file__).resolve().parents[3] / "docs" / "agent_graph.mmd"


def render_mermaid() -> str:
    # Only the structure is drawn; the nodes are never invoked, so no dependencies are needed.
    nodes = AgentNodes(AgentDeps(llm=None, retriever=None, request_id=""))  # type: ignore[arg-type]
    return build_graph(nodes).get_graph().draw_mermaid()


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(render_mermaid(), encoding="utf-8", newline="\n")
    print(f"wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
