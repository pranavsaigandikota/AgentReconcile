"""Bounded DAG validation and conservative invalidation of model context."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass

from .model import ContextSpan, Node, Observation


@dataclass(frozen=True)
class Graph:
    nodes: tuple[Node, ...]
    spans: tuple[ContextSpan, ...]

    @classmethod
    def build(cls, nodes: Iterable[Node], spans: Iterable[ContextSpan]) -> "Graph":
        by_id: dict[str, Node] = {}
        for node in nodes:
            if not node.id or len(node.id) > 128 or node.id in by_id or len(by_id) >= 256:
                raise ValueError("Invalid, duplicate, or excessive graph nodes")
            if len(node.after) > 64 or len(node.reads) > 64:
                raise ValueError("Node dependency budget exceeded")
            if node.tool_call_id is not None and (not node.tool_call_id or len(node.tool_call_id) > 256):
                raise ValueError("Invalid tool call ID")
            if any(not item.resource or len(item.resource) > 256
                   or (item.version is not None and (not item.version or len(item.version) > 512))
                   for item in node.reads):
                raise ValueError("Invalid observation")
            by_id[node.id] = node
        ordered: list[Node] = []
        done: set[str] = set()
        visiting: set[str] = set()

        def visit(node_id: str) -> None:
            if node_id in done:
                return
            if node_id in visiting or node_id not in by_id:
                raise ValueError("Graph has a cycle or unknown dependency")
            visiting.add(node_id)
            node = by_id[node_id]
            for predecessor in node.after:
                visit(predecessor)
            visiting.remove(node_id)
            done.add(node_id)
            ordered.append(node)

        for node_id in by_id:
            visit(node_id)
        span_list = tuple(spans)
        graph = cls(tuple(ordered), span_list)
        if len(span_list) > 256 or len({span.id for span in span_list}) != len(span_list):
            raise ValueError("Invalid or excessive context spans")
        for span in span_list:
            if (not span.id or len(span.id) > 128 or span.node not in by_id or not span.observation_nodes
                    or not set(span.observation_nodes) <= graph.ancestors((span.node,))
                    or not all(by_id[node].reads for node in span.observation_nodes)
                    or (span.start_token is not None
                        and (type(span.start_token) is not int or not 0 <= span.start_token < 2**31))):
                raise ValueError("Context evidence must belong to its declared branch")
        return graph

    def ancestors(self, roots: tuple[str, ...]) -> set[str]:
        known = {node.id for node in self.nodes}
        if not set(roots) <= known:
            raise ValueError("Unknown decision root")
        relevant = set(roots) if roots else known
        for node in reversed(self.nodes):
            if node.id in relevant:
                relevant.update(node.after)
        return relevant

    def versions(self, relevant: set[str]) -> dict[str, str | None]:
        versions: dict[str, str | None] = {}
        for node in self.nodes:
            if node.id in relevant:
                for read in node.reads:
                    if read.resource in versions and versions[read.resource] != read.version:
                        versions[read.resource] = None
                    else:
                        versions[read.resource] = read.version
        return versions

    def impact(self, changed: set[str]) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        dirty: set[str] = set()
        # Dirty context consumers and all their descendants are recomputed, without carrying old spans.
        for node in self.nodes:
            if any(read.resource in changed for read in node.reads) or dirty.intersection(node.after):
                dirty.add(node.id)
        return (tuple(sorted(dirty)), tuple(sorted({node.id for node in self.nodes} - dirty)),
                tuple(sorted(span.id for span in self.spans if span.node in dirty)))

    def tool_calls(self, changed: set[str]) -> tuple[str, ...]:
        """Tool calls whose own results observed a changed resource."""
        return tuple(sorted({node.tool_call_id for node in self.nodes if node.tool_call_id
                             and any(read.resource in changed for read in node.reads)}))

    def truncation(self, discarded: tuple[str, ...]) -> int | None:
        offsets = [span.start_token for span in self.spans if span.id in discarded and span.start_token is not None]
        return min(offsets) if offsets else None

    def wire(self) -> dict:
        return asdict(self)

    @classmethod
    def from_wire(cls, graph: dict) -> "Graph":
        return cls.build(
            (Node(n["id"], tuple(n.get("after", ())), tuple(Observation(**o) for o in n.get("reads", ())),
                  n.get("tool_call_id"))
             for n in graph["nodes"]),
            (ContextSpan(s["id"], s["node"], tuple(s["observation_nodes"]), s.get("start_token"))
             for s in graph.get("spans", ())),
        )
