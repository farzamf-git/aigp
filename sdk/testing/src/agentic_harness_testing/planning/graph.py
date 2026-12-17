"""Stable dependency closure and topological ordering."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from heapq import heapify, heappop, heappush

from agentic_harness_testing.planning.errors import DependencyGraphError


class DependencyGraph:
    """Immutable normalized dependency graph with deterministic traversal."""

    def __init__(self, dependencies: Mapping[str, Iterable[str]]) -> None:
        self._dependencies = {
            node: tuple(sorted(set(values))) for node, values in sorted(dependencies.items())
        }
        unknown = sorted(
            {
                dependency
                for values in self._dependencies.values()
                for dependency in values
                if dependency not in self._dependencies
            }
        )
        if unknown:
            raise DependencyGraphError(f"unknown dependency nodes: {unknown}")
        self.topological_order()

    @property
    def nodes(self) -> tuple[str, ...]:
        """Return all graph nodes in stable lexical order."""

        return tuple(self._dependencies)

    def dependencies_of(self, node: str) -> tuple[str, ...]:
        """Return direct dependencies for ``node``."""

        self._require_nodes((node,))
        return self._dependencies[node]

    def closure(self, selected: Iterable[str]) -> tuple[str, ...]:
        """Return selected nodes and all transitive dependencies in topo order."""

        seeds = tuple(sorted(set(selected)))
        self._require_nodes(seeds)
        included: set[str] = set()
        pending = list(reversed(seeds))
        while pending:
            node = pending.pop()
            if node in included:
                continue
            included.add(node)
            pending.extend(reversed(self._dependencies[node]))
        return self.topological_order(included)

    def topological_order(self, selected: Iterable[str] | None = None) -> tuple[str, ...]:
        """Return a stable topological order, breaking independent ties lexically."""

        included = set(self._dependencies if selected is None else selected)
        self._require_nodes(included)
        missing_dependencies = sorted(
            {
                dependency
                for node in included
                for dependency in self._dependencies[node]
                if dependency not in included
            }
        )
        if missing_dependencies:
            raise DependencyGraphError(
                f"selected graph is not dependency-complete: {missing_dependencies}"
            )

        dependants: dict[str, list[str]] = {node: [] for node in included}
        indegree: dict[str, int] = {}
        for node in included:
            dependencies = self._dependencies[node]
            indegree[node] = len(dependencies)
            for dependency in dependencies:
                dependants[dependency].append(node)
        ready = [node for node, count in indegree.items() if count == 0]
        heapify(ready)
        ordered: list[str] = []
        while ready:
            node = heappop(ready)
            ordered.append(node)
            for dependant in sorted(dependants[node]):
                indegree[dependant] -= 1
                if indegree[dependant] == 0:
                    heappush(ready, dependant)
        if len(ordered) != len(included):
            cyclic = sorted(node for node, count in indegree.items() if count > 0)
            raise DependencyGraphError(f"dependency cycle detected among: {cyclic}")
        return tuple(ordered)

    def _require_nodes(self, nodes: Iterable[str]) -> None:
        unknown = sorted(set(nodes) - self._dependencies.keys())
        if unknown:
            raise DependencyGraphError(f"unknown graph nodes: {unknown}")
