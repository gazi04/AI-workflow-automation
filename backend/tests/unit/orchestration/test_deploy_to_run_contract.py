"""Contract between what the API hands to Prefect and what the master flow accepts.

The two sides are mocked apart in the other tests, so a payload-shape mismatch
goes unnoticed there. Here the captured parameters go into the real flow.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from orchestration.flows.master_flow import execute_automation_flow
from orchestration.services.deployment_service import DeploymentService
from workflow.routes.workflow_router import update_workflow_config
from workflow.schemas.trigger import EmailReceivedConfig
from workflow.schemas import (
    UpdateWorkflowRequest,
    WorkflowExecutionConfig,
    WorkflowSchema,
)

FLOW = "orchestration.flows.master_flow"
SERVICE = "orchestration.services.deployment_service"
ROUTER = "workflow.routes.workflow_router"


def _send_email(node_id: str) -> dict:
    return {
        "id": node_id,
        "type": "action",
        "config": {
            "type": "send_email",
            "config": {"to": f"{node_id}@example.com", "subject": "s", "body": "b"},
        },
    }


def _schema() -> WorkflowSchema:
    """trigger → main; main --error_path--> handler."""
    return WorkflowSchema.model_validate(
        {
            "name": "Boss mail",
            "description": "",
            "execution_config": {
                "start_node_ids": ["t1"],
                "nodes": {
                    "t1": {
                        "id": "t1",
                        "type": "trigger",
                        "config": {
                            "type": "email_received",
                            "config": {"from": "boss@example.com"},
                        },
                    },
                    "main": _send_email("main"),
                    "handler": _send_email("handler"),
                },
                "edges": [
                    {"id": "e1", "source": "t1", "target": "main"},
                    {
                        "id": "e2",
                        "source": "main",
                        "target": "handler",
                        "sourceHandle": "error_path",
                    },
                ],
            },
        }
    )


async def _params_from_create() -> dict:
    source = MagicMock()
    source.deploy = AsyncMock(return_value=uuid4())
    with patch(f"{SERVICE}.execute_automation_flow") as flow:
        flow.from_source = AsyncMock(return_value=source)
        await DeploymentService.create_deployment_for_workflow(uuid4(), _schema())
    return source.deploy.await_args.kwargs["parameters"]


async def _params_from_update() -> dict:
    client = MagicMock()
    client.read_deployment = AsyncMock(
        return_value=MagicMock(parameters={"user_id": str(uuid4())})
    )
    client.update_deployment = AsyncMock()
    request = UpdateWorkflowRequest(deployment_id=uuid4(), schema=_schema())
    with (
        patch(f"{SERVICE}.get_client") as get_client,
        patch(f"{ROUTER}.WorkflowService.get_by_id_and_user", AsyncMock()),
        patch(f"{ROUTER}.WorkflowService.update_config", AsyncMock()),
    ):
        get_client.return_value.__aenter__ = AsyncMock(return_value=client)
        get_client.return_value.__aexit__ = AsyncMock(return_value=False)
        await update_workflow_config(request, db=AsyncMock(), user=MagicMock())
    return client.update_deployment.await_args.kwargs["deployment"].parameters


def _run(params: dict) -> list[str]:
    """Run the real flow with captured parameters; return recipients emailed."""
    with (
        patch(f"{FLOW}.send_message") as send,
        patch(f"{FLOW}.publish_event", new=AsyncMock()),
        patch(f"{FLOW}._persist_run"),
    ):
        send.submit.return_value.result.return_value = {"id": "m1"}
        execute_automation_flow.fn(**params)
    return [call.args[1] for call in send.submit.call_args_list]


@pytest.mark.parametrize("build", [_params_from_create, _params_from_update])
def test_deployed_parameters_run_in_the_master_flow(build):
    params = asyncio.run(build())

    # The handler must stay silent: main succeeded, so its error_path is unused.
    assert _run(params) == ["main@example.com"]


def test_sender_filter_survives_db_round_trip():
    stored = _schema().execution_config.model_dump()

    reloaded = WorkflowExecutionConfig.model_validate(stored)

    assert reloaded.nodes["t1"].config.config.from_email == "boss@example.com"


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_blank_sender_means_any_sender(blank):
    """The editor submits an empty input as "", which must not be a 422."""
    assert EmailReceivedConfig.model_validate({"from": blank}).from_email is None


def test_invalid_sender_is_still_rejected():
    with pytest.raises(ValidationError):
        EmailReceivedConfig.model_validate({"from": "not-an-email"})


def test_same_workflow_name_gets_distinct_deployment_names():
    """Prefect upserts by name, so a repeated name would reuse the deployment."""

    async def deploy_twice() -> list[str]:
        source = MagicMock()
        source.deploy = AsyncMock(return_value=uuid4())
        user_id = uuid4()
        with patch(f"{SERVICE}.execute_automation_flow") as flow:
            flow.from_source = AsyncMock(return_value=source)
            for _ in range(2):
                await DeploymentService.create_deployment_for_workflow(
                    user_id, _schema()
                )
        return [call.kwargs["name"] for call in source.deploy.await_args_list]

    first, second = asyncio.run(deploy_twice())
    assert first != second
