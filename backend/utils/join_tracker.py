from collections import Counter
from typing import Callable, Dict, List

from workflow.schemas.edges import Edge


class JoinTracker:
    """Decides when each node of a workflow run is ready to execute.

    A node with several incoming edges is a join: it must wait until every one of
    them is settled, meaning its source either took the edge or can never take it.
    It then runs if at least one edge was taken, and is skipped otherwise.
    """

    def __init__(self, start_node_id: str, adjacency_list: Dict[str, List[Edge]]):
        self._adjacency_list = adjacency_list
        # Only edges reachable from this run's trigger can ever settle. Counting
        # one that belongs to another trigger would leave its target waiting forever.
        self._unsettled: Counter[str] = Counter()
        self._activated: set[str] = set()

        reachable = {start_node_id}
        stack = [start_node_id]
        while stack:
            for edge in adjacency_list.get(stack.pop(), []):
                self._unsettled[edge.target] += 1
                if edge.target not in reachable:
                    reachable.add(edge.target)
                    stack.append(edge.target)

    def settle(self, node_id: str, taken: Callable[[Edge], bool]) -> List[str]:
        """Settle a finished node's outgoing edges; return the nodes now ready.

        Call exactly once per node. A node none of whose incoming edges were taken
        is skipped, which settles its own edges as not taken in turn.
        """
        ready: List[str] = []
        pending = [
            (edge, taken(edge)) for edge in self._adjacency_list.get(node_id, [])
        ]
        # Grows while iterating as skipped nodes add their own edges.
        for edge, is_taken in pending:
            if is_taken:
                self._activated.add(edge.target)

            self._unsettled[edge.target] -= 1
            if self._unsettled[edge.target] > 0:
                continue

            if edge.target in self._activated:
                ready.append(edge.target)
            else:
                pending.extend(
                    (e, False) for e in self._adjacency_list.get(edge.target, [])
                )
        return ready
