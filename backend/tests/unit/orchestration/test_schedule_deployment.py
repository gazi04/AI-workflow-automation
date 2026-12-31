"""Schedule trigger → Prefect schedule, when a workflow is created and edited."""

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from prefect.client.schemas.actions import DeploymentUpdate
from prefect.schedules import Schedule
from pydantic import ValidationError

from orchestration.services.deployment_service import DeploymentService
from workflow.schemas import WorkflowSchema


def _schedule_schema(cron: str = "0 9 * * *") -> WorkflowSchema:
    return _schema({"type": "schedule", "config": {"cron": cron}})


def _schema(trigger_config: dict) -> WorkflowSchema:
    return WorkflowSchema.model_validate(
        {
            "name": "Daily Digest",
            "description": "",
            "execution_config": {
                "start_node_ids": ["t1"],
                "nodes": {
                    "t1": {
                        "id": "t1",
                        "type": "trigger",
                        "config": trigger_config,
                    },
                    "a1": {
                        "id": "a1",
                        "type": "action",
                        "config": {
                            "type": "send_email",
                            "config": {
                                "to": "x@example.com",
                                "subject": "s",
                                "body": "b",
                            },
                        },
                    },
                },
                "edges": [{"id": "e1", "source": "t1", "target": "a1"}],
            },
        }
    )


async def test_schedule_trigger_creates_cron_schedule():
    flow_mock = MagicMock()
    flow_mock.deploy = AsyncMock(return_value=uuid4())

    with patch(
        "orchestration.services.deployment_service.execute_automation_flow"
    ) as flow_cls:
        flow_cls.from_source = AsyncMock(return_value=flow_mock)
        await DeploymentService.create_deployment_for_workflow(
            uuid4(), _schedule_schema("0 9 * * *")
        )

    schedule = flow_mock.deploy.await_args.kwargs["schedule"]
    assert isinstance(schedule, Schedule)
    assert schedule.cron == "0 9 * * *"


async def _update_payload(schema: WorkflowSchema) -> dict:
    """The body sent to Prefect when a workflow is saved with this definition."""
    client = MagicMock()
    client.read_deployment = AsyncMock(
        return_value=MagicMock(parameters={"user_id": "u1", "workflow_data": {}})
    )
    client.update_deployment = AsyncMock()
    with patch("orchestration.services.deployment_service.get_client") as get_client:
        get_client.return_value.__aenter__ = AsyncMock(return_value=client)
        get_client.return_value.__aexit__ = AsyncMock(return_value=False)
        await DeploymentService.update_workflow_config(uuid4(), schema)

    update = client.update_deployment.await_args.kwargs["deployment"]
    assert isinstance(update, DeploymentUpdate)
    # Prefect's client sends only the fields that were set.
    return update.model_dump(mode="json", exclude_unset=True)


async def test_editing_the_cron_updates_the_schedule():
    payload = await _update_payload(_schedule_schema("30 14 * * *"))

    assert len(payload["schedules"]) == 1
    schedule = payload["schedules"][0]["schedule"]
    assert (schedule["cron"], schedule["timezone"]) == ("30 14 * * *", "UTC")
    nodes = payload["parameters"]["workflow_data"]["execution_config"]["nodes"]
    assert nodes["t1"]["config"]["config"]["cron"] == "30 14 * * *"


async def test_removing_the_schedule_trigger_removes_the_schedule():
    payload = await _update_payload(_schema({"type": "manual", "config": {}}))

    # Must be sent as an empty list; leaving it out would keep the old schedule.
    assert payload["schedules"] == []


async def test_saving_does_not_resume_a_paused_workflow():
    assert "paused" not in await _update_payload(_schedule_schema())


@pytest.mark.parametrize("cron", ["", "every day", "99 9 * * *", "0 9 * *"])
def test_invalid_cron_is_rejected(cron):
    with pytest.raises(ValidationError, match="Invalid cron"):
        _schedule_schema(cron)
