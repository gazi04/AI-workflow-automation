import asyncio
import time
from collections import deque
from uuid import UUID
from prefect import flow, get_run_logger
from prefect.runtime import (
    deployment as prefect_deployment,
    flow_run as prefect_flow_run,
)
from typing import Dict, Any, Optional, cast
from core.setup_logging import setup_logger
from core.database import db_session
from core.events import publish_event
from orchestration.tasks import (
    create_document,
    send_message,
    reply_email,
    label_mail,
    smart_draft,
    send_slack_message,
)
from utils.build_adjacency_list import build_adjacency_list
from utils.evaluate_condition import evaluate_condition
from utils.join_tracker import JoinTracker
from utils.resolve_variables import resolve_variables
from workflow.schemas import WorkflowSchema
from workflow.schemas.action import (
    CreateDocumentConfig,
    SendEmailConfig,
    ReplyEmailConfig,
    LabelEmailConfig,
    SmartDraftConfig,
    SendSlackMessageConfig,
)
from workflow.schemas.condition_nodes import IfCondition
from workflow.schemas.edges import ERROR_HANDLE
from workflow.services import WorkflowRunService

# Loading the models ensuring that the SQLAlchemy Base registry is fully populated before any database operation
import core.models  # noqa: F401


@flow(name="Master Automation Executor", log_prints=True)
def execute_automation_flow(
    user_id: UUID,
    workflow_data: Dict[str, Any],
    trigger_context: Optional[Dict[str, Any]] = None,
    workflow_id: Optional[str] = None,
):
    """
    Executes a DAG-based workflow using a Breadth-First Search (BFS) queue.
    A node is queued only once every branch leading to it has finished or been
    skipped (see JoinTracker).
    """
    started_at = time.monotonic()
    logger = setup_logger("Master flow")
    # Prefect's run logger so node failures land in get_run_logs (History → View Logs),
    # unlike the local setup_logger which only writes to debug.log. Falls back to the
    # local logger when there is no Prefect run context (e.g. unit tests calling .fn).
    try:
        run_logger = get_run_logger()
    except Exception:
        run_logger = logger

    try:
        schema = WorkflowSchema.model_validate(workflow_data)
    except Exception as e:
        logger.error(f"Invalid workflow data for user {user_id}: {e}")
        raise Exception("Invalid workflow data.") from e

    workflow = schema.execution_config

    logger.info(f"🚀 Starting Workflow: {schema.name}")

    # ♻️ todo: refactor the trigger context into a pydantic schema
    if trigger_context and "trigger_context" in trigger_context:
        ctx_data = trigger_context["trigger_context"]
    else:
        ctx_data = trigger_context or {}

    original_email = ctx_data.get("original_email")
    # The trigger payload bound into run_context for {{node.x}} resolution.
    # Email triggers pass original_email; the generic webhook trigger passes
    # webhook_payload ({body, headers, query}). Both land at the start node.
    trigger_payload = original_email or ctx_data.get("webhook_payload")
    matched_trigger_node_id = ctx_data.get("matched_trigger_node_id")

    # Fallback for manual or scheduled triggers where the node ID might not be explicitly passed yet
    if not matched_trigger_node_id:
        matched_trigger_node_id = (
            workflow.start_node_ids[0] if workflow.start_node_ids else None
        )

    if not matched_trigger_node_id:
        logger.error("No valid starting node found for this workflow.")
        return

    queue = deque([matched_trigger_node_id])

    run_context = {"trigger": trigger_payload or {}, "node_outputs": {}}

    if matched_trigger_node_id:
        run_context[matched_trigger_node_id] = trigger_payload or {}

    email_dependent_actions = {"reply_email", "label_email", "smart_draft"}
    adjacency_list = build_adjacency_list(workflow.edges)
    joins = JoinTracker(matched_trigger_node_id, adjacency_list)

    # node_id → error string. Any entry here marks the whole run as Failed at the end.
    failed_nodes: Dict[str, str] = {}
    # node_id → error string for failures the user modelled with an error_path
    # edge. These are *handled*: the run keeps going and does not end in a raise.
    handled_nodes: Dict[str, str] = {}

    # Resolve ids once so the worker can NOTIFY per-node events that the API
    # process forwards to the user's WebSocket (core/events.py, event_listener.py).
    emit_workflow_id = _runtime_id(lambda: workflow_id or prefect_deployment.id)
    emit_run_id = _runtime_id(lambda: prefect_flow_run.id)

    # A single event loop for every async bridge call in this run (emit() fires
    # once per node event, and _persist_run() fires once at the end). asyncpg
    # connections are bound to the event loop that created them, so a fresh
    # asyncio.run() per call would hand the second call a pooled connection
    # tied to the first call's already-closed loop — reusing one loop for the
    # whole run keeps the shared `engine`'s connection pool valid throughout.
    bridge_loop = asyncio.new_event_loop()

    def emit(
        event_type, node_id, *, node_type=None, error=None, status=None, handled=None
    ):
        bridge_loop.run_until_complete(
            publish_event(
                {
                    "type": event_type,
                    "user_id": str(user_id),
                    "workflow_id": str(emit_workflow_id) if emit_workflow_id else None,
                    "run_id": str(emit_run_id) if emit_run_id else None,
                    "node_id": node_id,
                    "node_type": node_type,
                    "error": error,
                    "status": status,
                    "handled": handled,
                }
            )
        )

    def store_output(node_id: str, output: Any) -> None:
        """Record a node's output, and mirror it to the root of run_context.

        ConfigPanel offers variables as ``{{<node_id>.<field>}}`` for every node,
        so a node id has to be addressable from the context root — not only
        under ``node_outputs`` — for those hints to actually resolve.
        """
        run_context["node_outputs"][node_id] = output
        run_context[node_id] = output

    def record_failure(node_id: str, node_type: str, error: str) -> None:
        """Store the error, route it down the node's error_path if one exists,
        and classify it as handled (run survives) or not (run fails at the end).
        """
        store_output(node_id, {"error": error})

        has_handler = _has_handle(node_id, adjacency_list, ERROR_HANDLE)
        queue.extend(joins.settle(node_id, lambda e: e.sourceHandle == ERROR_HANDLE))

        if has_handler:
            handled_nodes[node_id] = error
        else:
            # No handler: prune this node's normal downstream children and let
            # the run fail at the end, as it always has.
            failed_nodes[node_id] = error

        emit(
            "node_failed",
            node_id,
            node_type=node_type,
            error=error,
            handled=has_handler,
        )

    while queue:
        # Process one BFS level (wave) at a time: submit every action node's
        # task in this wave before waiting on any of them, so independent
        # branches actually run concurrently on Prefect's default
        # ThreadPoolTaskRunner instead of one-at-a-time.
        level_size = len(queue)
        pending_actions: Dict[str, Dict[str, Any]] = {}

        for _ in range(level_size):
            current_node_id = queue.popleft()

            node = workflow.nodes.get(current_node_id)
            if not node:
                # An edge to a node that doesn't exist: skip it, but settle its
                # edges so a join further down isn't left waiting.
                queue.extend(joins.settle(current_node_id, lambda _edge: False))
                continue

            if node.type == "condition":
                emit("node_started", current_node_id, node_type="condition")
                try:
                    condition_result = evaluate_condition(
                        cast(IfCondition, node.config), run_context
                    )
                    store_output(current_node_id, {"result": condition_result})
                    emit("node_completed", current_node_id, node_type="condition")
                except Exception as e:
                    run_logger.error(
                        f"Condition node '{current_node_id}' failed to evaluate: {e}"
                    )
                    record_failure(current_node_id, "condition", str(e))
                    # Neither TRUE nor FALSE is taken; record_failure has already
                    # queued the error handler if the user connected one.
                    continue

                expected_handle = "true_path" if condition_result else "false_path"
                if not _has_handle(current_node_id, adjacency_list, expected_handle):
                    logger.info(
                        f"🚦 Path stopped at condition node '{current_node_id}'. "
                        f"Evaluated to '{expected_handle}', but no edges are connected to this path."
                    )
                queue.extend(
                    joins.settle(
                        current_node_id,
                        lambda e, handle=expected_handle: e.sourceHandle == handle,  # type: ignore[misc]
                    )
                )
                continue

            elif node.type == "action":
                # node.config is the Action model, node.config.config is the actual action data
                action_type = node.config.type
                raw_action_data = node.config.config

                emit("node_started", current_node_id, node_type="action")
                try:
                    # Resolution lives inside the try so that a reference to an
                    # already-failed node ({{failed.body}}) surfaces as this node's
                    # failure instead of crashing the whole run.
                    resolved_dict = resolve_variables(
                        raw_action_data.model_dump(), run_context
                    )
                    action_data = type(raw_action_data)(**resolved_dict)

                    if action_type in email_dependent_actions and not original_email:
                        logger.error(
                            f"Action '{action_type}' on node '{current_node_id}' requires an email trigger context but none was provided."
                        )
                        raise ValueError(
                            "Action requires an email trigger context, but none was provided."
                        )

                    # The guard above already ensures original_email is truthy
                    # whenever action_type is one of email_dependent_actions.
                    email_context = cast(Dict[str, Any], original_email)

                    if action_type == "send_email":
                        email_config = cast(SendEmailConfig, action_data)
                        future = send_message.submit(
                            user_id,
                            email_config.to,
                            email_config.subject,
                            email_config.body,
                        )

                    elif action_type == "reply_email":
                        reply_config = cast(ReplyEmailConfig, action_data)
                        future = reply_email.submit(
                            user_id, reply_config.body, email_context
                        )

                    elif action_type == "label_email":
                        label_config = cast(LabelEmailConfig, action_data)
                        future = label_mail.submit(
                            user_id, label_config.label_info, email_context
                        )

                    elif action_type == "smart_draft":
                        smart_draft_config = cast(SmartDraftConfig, action_data)
                        future = smart_draft.submit(
                            user_id, email_context, smart_draft_config.user_prompt
                        )

                    elif action_type == "create_document":
                        document_config = cast(CreateDocumentConfig, action_data)
                        future = create_document.submit(
                            user_id,
                            document_config.title,
                            document_config.content,
                        )

                    elif action_type == "send_slack_message":
                        slack_config = cast(SendSlackMessageConfig, action_data)
                        future = send_slack_message.submit(
                            user_id, slack_config.channel, slack_config.message
                        )

                    else:
                        raise NotImplementedError(
                            f"Unhandled action type: {action_type}"
                        )

                    # Don't wait here — stash the future and resolve it after the
                    # whole level has been submitted, so siblings run concurrently.
                    pending_actions[current_node_id] = {
                        "future": future,
                        "action_type": action_type,
                    }

                except Exception as e:
                    run_logger.error(
                        f"Action '{action_type}' on node '{current_node_id}' failed: {e}"
                    )
                    record_failure(current_node_id, "action", str(e))
                continue

            else:
                # Trigger nodes (and any other non-condition/action type) pass
                # straight through to their outgoing edges.
                if not adjacency_list.get(current_node_id):
                    logger.info(
                        f"🏁 Path stopped at node '{current_node_id}'. No further outgoing edges found."
                    )
                queue.extend(joins.settle(current_node_id, lambda _edge: True))

        # Resolve this level's action tasks. Every one was already submitted
        # above, so Prefect's ThreadPoolTaskRunner (the flow's default) runs
        # them concurrently — these .result() calls just wait for completion.
        for current_node_id, pending in pending_actions.items():
            action_type = pending["action_type"]
            try:
                result = pending["future"].result()
                store_output(current_node_id, result)
                emit("node_completed", current_node_id, node_type="action")

                if not _has_handle(current_node_id, adjacency_list, None):
                    logger.info(
                        f"🏁 Path stopped at node '{current_node_id}'. No further outgoing edges found."
                    )
                # error_path edges are for failures only; see record_failure.
                queue.extend(
                    joins.settle(
                        current_node_id, lambda e: e.sourceHandle != ERROR_HANDLE
                    )
                )

            except Exception as e:
                run_logger.error(
                    f"Action '{action_type}' on node '{current_node_id}' failed: {e}"
                )
                record_failure(current_node_id, "action", str(e))

    # Persist a per-node audit record so the failure is durable and the WS poll
    # loop can surface a node_failed event. Wrapped so an audit-write failure
    # never masks the real run outcome.
    _persist_run(
        run_logger,
        bridge_loop,
        user_id=user_id,
        workflow_id=workflow_id,
        trigger_data=trigger_payload or None,
        node_outputs=run_context["node_outputs"],
        failed_nodes=failed_nodes,
        handled_nodes=handled_nodes,
        duration_ms=int((time.monotonic() - started_at) * 1000),
    )

    _, overall_status = build_run_audit(
        run_context["node_outputs"], failed_nodes, handled_nodes
    )
    emit("flow_finished", None, status=overall_status)
    bridge_loop.close()

    if handled_nodes:
        handled_summary = "; ".join(
            f"{nid}: {err}" for nid, err in handled_nodes.items()
        )
        run_logger.warning(
            f"Workflow '{schema.name}' handled {len(handled_nodes)} node failure(s) "
            f"via error paths: {handled_summary}"
        )

    if failed_nodes:
        # Independent branches have finished; now fail the run so the frontend
        # (which polls Prefect run state) flags it and the user sees the reasons
        # in the run logs above.
        summary = "; ".join(f"{nid}: {err}" for nid, err in failed_nodes.items())
        run_logger.error(
            f"Workflow '{schema.name}' finished with {len(failed_nodes)} "
            f"failed node(s): {summary}"
        )
        raise RuntimeError(f"Workflow failed on node(s) — {summary}")

    logger.info(f"✅ Workflow '{schema.name}' execution completed.")


def _has_handle(
    node_id: str, adjacency_list: Dict[str, Any], handle: Optional[str]
) -> bool:
    """Whether the node has an outgoing edge on the given handle (None = success)."""
    return any(edge.sourceHandle == handle for edge in adjacency_list.get(node_id, []))


def _json_safe(value: Any) -> Any:
    """Best-effort coercion so a node output always lands in JSONB."""
    import json

    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


def build_run_audit(
    node_outputs: Dict[str, Any],
    failed_nodes: Dict[str, str],
    handled_nodes: Optional[Dict[str, str]] = None,
) -> tuple[Dict[str, Any], str]:
    """Build the per-node results map and the overall run status.

    A node is ``failed`` when it raised with no error_path edge to catch it,
    ``handled`` when the user modelled the failure with one, and ``success``
    otherwise. Only unhandled failures can make the whole run ``failed``.

    Pure (no I/O) so it can be unit-tested in isolation.
    """
    handled_nodes = handled_nodes or {}

    node_results: Dict[str, Any] = {}
    for node_id, output in node_outputs.items():
        if node_id in failed_nodes:
            node_results[node_id] = {
                "output": None,
                "status": "failed",
                "error": failed_nodes[node_id],
            }
        elif node_id in handled_nodes:
            node_results[node_id] = {
                "output": None,
                "status": "handled",
                "error": handled_nodes[node_id],
            }
        else:
            node_results[node_id] = {
                "output": _json_safe(output),
                "status": "success",
                "error": None,
            }

    success_count = len(node_outputs) - len(failed_nodes) - len(handled_nodes)
    if not failed_nodes and not handled_nodes:
        status = "success"
    elif failed_nodes and success_count <= 0:
        status = "failed"
    else:
        # Either some nodes succeeded alongside the failures, or every failure
        # was handled — the run did useful work and did not end in a raise.
        status = "partial"

    return node_results, status


def _runtime_id(accessor) -> Optional[UUID]:
    """Safely read a prefect.runtime id (returns None outside a run context)."""
    try:
        value = accessor()
        return UUID(str(value)) if value else None
    except Exception:
        return None


def _persist_run(
    run_logger,
    bridge_loop: asyncio.AbstractEventLoop,
    *,
    user_id: UUID,
    workflow_id: Optional[str],
    trigger_data: Optional[Dict[str, Any]],
    node_outputs: Dict[str, Any],
    failed_nodes: Dict[str, str],
    duration_ms: int,
    handled_nodes: Optional[Dict[str, str]] = None,
) -> None:
    # The Workflow DB id equals the Prefect deployment id; fall back to it when
    # the flow runs inside a Prefect deployment (the common path).
    resolved_workflow_id = _runtime_id(lambda: workflow_id or prefect_deployment.id)
    if not resolved_workflow_id:
        # No way to attach the record (e.g. a bare .fn unit call with no runtime);
        # skip persistence rather than violate the NOT NULL workflow_id.
        return

    node_results, status = build_run_audit(node_outputs, failed_nodes, handled_nodes)

    async def _persist():
        async with db_session() as db:
            await WorkflowRunService.create(
                db,
                workflow_id=UUID(str(resolved_workflow_id)),
                user_id=UUID(str(user_id)),
                node_results=node_results,
                status=status,
                prefect_run_id=(
                    UUID(str(prefect_flow_run.id)) if prefect_flow_run.id else None
                ),
                trigger_data=trigger_data,
                duration_ms=duration_ms,
            )

    try:
        bridge_loop.run_until_complete(_persist())
    except Exception as e:
        run_logger.error(f"Failed to persist workflow run audit record: {e}")
