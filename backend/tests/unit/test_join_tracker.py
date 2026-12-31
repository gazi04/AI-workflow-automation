from utils.build_adjacency_list import build_adjacency_list
from utils.join_tracker import JoinTracker
from workflow.schemas.edges import Edge


def _tracker(start: str, *edges: tuple) -> JoinTracker:
    """Each edge is (source, target) or (source, target, handle)."""
    return JoinTracker(
        start,
        build_adjacency_list(
            [
                Edge(
                    id=f"e{i}",
                    source=edge[0],
                    target=edge[1],
                    sourceHandle=edge[2] if len(edge) > 2 else None,
                )
                for i, edge in enumerate(edges)
            ]
        ),
    )


def _all(_edge) -> bool:
    return True


def _none(_edge) -> bool:
    return False


def _handle(name):
    return lambda edge: edge.sourceHandle == name


def test_node_with_one_parent_is_ready_at_once():
    joins = _tracker("t", ("t", "a"), ("t", "b"))
    assert joins.settle("t", _all) == ["a", "b"]


def test_join_waits_for_the_longer_branch():
    joins = _tracker("t", ("t", "a"), ("t", "b"), ("b", "c"), ("a", "j"), ("c", "j"))
    assert joins.settle("t", _all) == ["a", "b"]
    assert joins.settle("a", _all) == []
    assert joins.settle("b", _all) == ["c"]
    assert joins.settle("c", _all) == ["j"]


def test_join_runs_when_the_other_branch_is_skipped():
    # c is never reached, so everything on its branch is skipped too.
    joins = _tracker(
        "t",
        ("t", "a"),
        ("t", "if"),
        ("if", "c", "true_path"),
        ("c", "d"),
        ("d", "j"),
        ("a", "j"),
    )
    joins.settle("t", _all)
    assert joins.settle("a", _all) == []
    assert joins.settle("if", _handle("false_path")) == ["j"]


def test_join_is_skipped_when_no_branch_reaches_it():
    joins = _tracker("t", ("t", "a"), ("t", "b"), ("a", "j"), ("b", "j"), ("j", "k"))
    joins.settle("t", _all)
    assert joins.settle("a", _none) == []
    assert joins.settle("b", _none) == []


def test_edges_from_another_trigger_do_not_block_a_join():
    joins = _tracker("t1", ("t1", "j"), ("t2", "x"), ("x", "j"))
    assert joins.settle("t1", _all) == ["j"]


def test_both_condition_outputs_into_one_node_run_it_once():
    joins = _tracker(
        "t", ("t", "if"), ("if", "j", "true_path"), ("if", "j", "false_path")
    )
    joins.settle("t", _all)
    assert joins.settle("if", _handle("true_path")) == ["j"]


def test_long_skipped_chain_does_not_recurse():
    chain = [(f"n{i}", f"n{i + 1}") for i in range(5000)]
    joins = _tracker("t", ("t", "n0"), *chain, ("t", "j"), ("n5000", "j"))
    assert joins.settle("t", lambda e: e.target == "j") == ["j"]
