from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4
from prefect import get_client
from prefect.exceptions import ObjectNotFound
from prefect.client.schemas.filters import (
    FlowRunFilter,
    FlowRunFilterDeploymentId,
    FlowRunFilterTags,
    LogFilter,
    LogFilterFlowRunId,
)
from prefect.client.schemas.objects import Log
from prefect.client.schemas.sorting import FlowRunSort, LogSort
from prefect.deployments import run_deployment
from prefect.client.schemas.actions import (
    DeploymentScheduleUpdate,
    DeploymentUpdate,
)
from prefect.client.schemas.schedules import CronSchedule
from prefect.schedules import Cron
from core.setup_logging import setup_logger
from orchestration.flows.master_flow import execute_automation_flow
from utils.translate_workflow_runs_schema import translate_flow_runs_schema
from workflow.schemas import (
    WorkflowRun,
)
from workflow.schemas import WorkflowSchema

logger = setup_logger("Deployment Service")

_SCHEDULE_TIMEZONE = "UTC"


class DeploymentService:
    @staticmethod
    def build_workflow_data(schema: WorkflowSchema) -> Dict[str, Any]:
        """Serialize a workflow into the `workflow_data` flow parameter.

        The master flow validates this as a full WorkflowSchema, so create and
        update must both send this shape, not a bare execution_config.
        ui_metadata is canvas-only state the worker never needs.
        """
        return schema.model_dump(mode="json", by_alias=True, exclude={"ui_metadata"})

    @staticmethod
    def _get_cron(schema: WorkflowSchema) -> Optional[str]:
        """Cron expression of the workflow's schedule trigger, if it has one.

        A deployment gets a single schedule: with several schedule nodes, the
        first one wins.
        """
        config = schema.execution_config
        for node_id in config.start_node_ids:
            node = config.nodes.get(node_id)
            if node and node.type == "trigger" and node.config.type == "schedule":
                return node.config.config.cron
        return None

    @staticmethod
    async def user_owns_run(run_id: UUID, user_id: UUID) -> bool:
        """
        Confirm a Prefect flow run belongs to the given user by checking the
        `user-{user_id}` tag stamped on every deployment at creation time.
        Returns False if the run is missing or Prefect raises.
        """
        try:
            async with get_client() as client:
                run = await client.read_flow_run(run_id)
        except Exception as e:
            logger.error(f"Could not read flow run {run_id} for ownership check: {e}")
            return False
        return f"user-{user_id}" in (run.tags or [])

    @staticmethod
    async def run(workflow_id: UUID, config: Optional[Dict[str, Any]] = None):
        """
        Run a prefect deployment
        """
        try:
            # timeout=0 returns as soon as the flow run is scheduled instead of
            # blocking until it completes. The caller treats "scheduled" (not "ran
            # to success") as the signal to mark the message processed, so a
            # workflow that later fails mid-run is never re-triggered.
            await run_deployment(workflow_id, parameters=config, timeout=0)  # type: ignore[misc]  # pyright: ignore[reportGeneralTypeIssues]
            logger.info(f"Triggering workflow {workflow_id}")
        except Exception as e:
            logger.error(f"Unexpected error occurred: \n{e}")
            raise e

    @staticmethod
    async def create_deployment_for_workflow(
        user_id: UUID, schema: WorkflowSchema
    ) -> UUID:
        """
        Dynamically registers a deployment with Prefect.
        Supports multiple triggers (DAG architecture).
        """
        cron = DeploymentService._get_cron(schema)
        schedule = Cron(cron, timezone=_SCHEDULE_TIMEZONE) if cron else None

        safe_name = schema.name.replace(" ", "-").lower()
        # Prefect upserts by deployment name, so two workflows sharing a name would
        # share one deployment (and a failed create would delete the original's).
        deployment_name = f"user-{user_id}-{safe_name}-{uuid4()}"
        workflow_data = DeploymentService.build_workflow_data(schema)

        flow_from_source = await execute_automation_flow.from_source(  # type: ignore[misc]  # pyright: ignore[reportGeneralTypeIssues]
            source=".",
            entrypoint="orchestration/flows/master_flow.py:execute_automation_flow",
        )

        deployment_id = await flow_from_source.deploy(  # pyright: ignore[reportGeneralTypeIssues]
            name=deployment_name,
            parameters={"user_id": str(user_id), "workflow_data": workflow_data},
            schedule=schedule,
            tags=["user-generated", f"user-{user_id}"],
            work_pool_name="my-process-pool",
            build=False,
        )

        logger.info(f"✅ Deployment created: {deployment_name} (ID: {deployment_id})")
        return deployment_id

    @staticmethod
    async def toggle_workflow(deployment_id: UUID, active: bool) -> Dict:
        """
        Toggles prefect deployments into active and not active states
        active=True -> Resume
        active=False -> Pause
        """
        async with get_client() as client:
            await client.update_deployment(
                deployment_id=deployment_id,
                deployment=DeploymentUpdate(paused=not active),
            )
            return {"status": "success", "is_active": active}

    @staticmethod
    async def update_workflow_config(
        deployment_id: UUID, schema: WorkflowSchema
    ) -> Dict:
        """
        Updates the parameters and the schedule of a specific Prefect deployment.
        This method is now 'leak-proof': it identifies the core parameters (user_id)
        and updates the 'workflow_data' while purging any legacy flattened keys
        that would cause a SignatureMismatchError.
        """
        cron = DeploymentService._get_cron(schema)
        # Prefect replaces the deployment's schedules with this list and drops the
        # future runs it had already created, so an empty list stops a workflow
        # that no longer has a schedule trigger. A paused deployment stays paused.
        schedules = (
            [
                DeploymentScheduleUpdate(
                    schedule=CronSchedule(cron=cron, timezone=_SCHEDULE_TIMEZONE)
                )
            ]
            if cron
            else []
        )

        async with get_client() as client:
            deployment = await client.read_deployment(deployment_id)
            current_params = deployment.parameters or {}

            # Construct a clean, nested parameter set
            updated_params = {
                "user_id": current_params.get("user_id"),
                "workflow_data": DeploymentService.build_workflow_data(schema),
                # trigger_context is usually transient, but we preserve it if present
                "trigger_context": current_params.get("trigger_context"),
            }

            # Remove keys where value is None to keep the deployment clean
            updated_params = {k: v for k, v in updated_params.items() if v is not None}

            await client.update_deployment(
                deployment_id=deployment_id,
                deployment=DeploymentUpdate(
                    parameters=updated_params, schedules=schedules
                ),
            )
            return {"status": "updated", "parameters": updated_params}

    @staticmethod
    async def delete(id: UUID):
        """
        Deletes deployment. Idempotent: a deployment that is already gone in
        Prefect is treated as a successful delete (so a stale DB row can still
        be removed, and so this is safe as a create-rollback action).
        """
        try:
            async with get_client() as client:
                await client.delete_deployment(id)
        except ObjectNotFound:
            setup_logger("DeploymentService").warning(
                f"Deployment {id} already absent in Prefect; treating delete as success."
            )

    @staticmethod
    async def get_history(user_id: UUID) -> List[WorkflowRun]:
        async with get_client() as client:
            flow_runs = await client.read_flow_runs(
                flow_run_filter=FlowRunFilter(
                    tags=FlowRunFilterTags(
                        all_=["user-generated"],
                        any_=[f"user-{user_id}", f"user_{user_id}"],
                    ),
                ),
                limit=50,
                sort=FlowRunSort.START_TIME_DESC,
            )

            return translate_flow_runs_schema(flow_runs)

    @staticmethod
    async def get_workflow_history(id: UUID) -> List[WorkflowRun]:
        async with get_client() as client:
            flow_runs = await client.read_flow_runs(
                flow_run_filter=FlowRunFilter(
                    deployment_id=FlowRunFilterDeploymentId(any_=[id]),
                    tags=FlowRunFilterTags(all_=["user-generated"]),
                ),
                limit=50,
                sort=FlowRunSort.START_TIME_DESC,
            )

            return translate_flow_runs_schema(flow_runs)

    @staticmethod
    async def get_run_logs(run_id: UUID) -> List[Log]:
        """Fetches the raw logs for a specific flow run from Prefect"""
        async with get_client() as client:
            return await client.read_logs(
                log_filter=LogFilter(flow_run_id=LogFilterFlowRunId(any_=[run_id])),
                sort=LogSort.TIMESTAMP_ASC,
            )

    @staticmethod
    async def get_latest_runs_status(
        user_id: UUID, limit: int = 5
    ) -> List[WorkflowRun]:
        """
        A lightweight fetcher specifically for the frontend polling mechanism.
        Used to detect status changes (like 'Failed') to trigger toasts.
        """
        async with get_client() as client:
            flow_runs = await client.read_flow_runs(
                flow_run_filter=FlowRunFilter(
                    tags=FlowRunFilterTags(
                        all_=["user-generated"],
                        any_=[f"user-{user_id}", f"user_{user_id}"],
                    ),
                ),
                limit=limit,
                sort=FlowRunSort.START_TIME_DESC,
            )
            return translate_flow_runs_schema(flow_runs)
