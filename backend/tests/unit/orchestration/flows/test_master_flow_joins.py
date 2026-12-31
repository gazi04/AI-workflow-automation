"""A node with several incoming branches must wait for all of them (#26)."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from orchestration.flows.master_flow import execute_automation_flow

FLOW = "orchestration.flows.master_flow"


def _send(node_id: str, body: str = "x") -> dict:
    return {
        "id": node_id,
        "type": "action",
        "config": {
            "type": "send_email",
            "config": {"to": "a@example.com", "subject": node_id, "body": body},
        },
    }


def _condition(node_id: str, equals: str) -> dict:
    return {
        "id": node_id,
        "type": "condition",
        "config": {
            "type": "if_condition",
            "config": {
                "rules": [
                    {"variable": "yes", "operator": "equals", "value": equals},
                ]
            },
        },
    }


def _workflow(nodes: list[dict], edges: list[tuple]) -> dict:
    trigger = {
        "id": "t",
        "type": "trigger",
        "config": {"type": "manual", "config": {}},
    }
    return {
        "name": "Joins",
        "description": "",
        "execution_config": {
            "start_node_ids": ["t"],
            "nodes": {n["id"]: n for n in [trigger, *nodes]},
            "edges": [
                {
                    "id": f"e{i}",
                    "source": e[0],
                    "target": e[1],
                    "sourceHandle": e[2] if len(e) > 2 else None,
                }
                for i, e in enumerate(edges)
            ],
        },
    }


def _run(workflow: dict, failing: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Run the flow; returns (node id, resolved body) in execution order."""
    sent: list[tuple[str, str]] = []

    def submit(_user_id, _to, subject, body):
        sent.append((subject, body))
        future = MagicMock()
        if subject in failing:
            future.result.side_effect = RuntimeError(f"{subject} broke")
        else:
            future.result.return_value = {"id": f"id-{subject}"}
        return future

    task = MagicMock()
    task.submit.side_effect = submit
    with patch(f"{FLOW}.send_message", task):
        try:
            execute_automation_flow.fn(uuid4(), workflow)
        except RuntimeError as e:
            assert failing, e
    return sent


def test_join_sees_output_of_the_slower_branch():
    sent = _run(
        _workflow(
            [_send("a"), _send("b"), _send("c"), _send("join", "{{a.id}} {{c.id}}")],
            [("t", "a"), ("t", "b"), ("b", "c"), ("a", "join"), ("c", "join")],
        )
    )
    assert sent[-1] == ("join", "id-a id-c")
    assert [node for node, _ in sent].count("join") == 1


@pytest.mark.parametrize("equals", ["yes", "no"])
def test_join_runs_once_when_a_condition_skips_a_branch(equals):
    sent = _run(
        _workflow(
            [_send("a"), _condition("if", equals), _send("c"), _send("join")],
            [
                ("t", "a"),
                ("t", "if"),
                ("if", "c", "true_path"),
                ("a", "join"),
                ("c", "join"),
            ],
        )
    )
    expected = ["a", "c", "join"] if equals == "yes" else ["a", "join"]
    assert [node for node, _ in sent] == expected


def test_join_still_runs_when_a_longer_branch_fails():
    sent = _run(
        _workflow(
            [_send("a"), _send("b"), _send("c"), _send("join")],
            [("t", "a"), ("t", "b"), ("b", "c"), ("a", "join"), ("c", "join")],
        ),
        failing=("b",),
    )
    assert [node for node, _ in sent] == ["a", "b", "join"]


def test_shared_error_handler_waits_and_sees_the_error():
    # Reached from a's failure at once, but c could still fail into it later.
    sent = _run(
        _workflow(
            [
                _send("a"),
                _send("b"),
                _send("c"),
                _send("handler", "{{a.error}} / {{c.error | 'none'}}"),
            ],
            [
                ("t", "a"),
                ("t", "b"),
                ("b", "c"),
                ("a", "handler", "error_path"),
                ("c", "handler", "error_path"),
            ],
        ),
        failing=("a", "c"),
    )
    assert sent[-1] == ("handler", "a broke / c broke")
