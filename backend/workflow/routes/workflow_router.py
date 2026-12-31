from typing import List
from uuid import UUID
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
    WebSocket,
    WebSocketDisconnect,
)
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from jwt import PyJWTError

from auth.dependencies import get_current_user
from core.config_loader import settings
from core.cookies import ACCESS_COOKIE
from core.database import get_db, db_session
from core.setup_logging import setup_logger
from auth.utils import decode_access_token
from orchestration.services import DeploymentService
from user.models import User
from utils.catalog_introspector import build_catalog
from workflow.schemas.catalog import WorkflowCatalog
from workflow.schemas.templates import (
    WorkflowTemplateSummary,
    get_template,
    list_templates,
)
from workflow.schemas import WorkflowSchema, WorkflowExecutionConfig
from workflow.schemas.ui_metadata_workflow import UIMetadata
from workflow.schemas.workflow_run import WorkflowRun, WorkflowRunDetail
from workflow.schemas import (
    RunWorkflowRequest,
    UpdateWorkflowRequest,
    ToggleWorkflowRequest,
)
from workflow.models.workflow import Workflow
from workflow.services import WorkflowService, WorkflowRunService
from core.websocket_manager import manager


logger = setup_logger("Workflow Router")

workflow_router = APIRouter(prefix="/workflow", tags=["Workflow"])

# Failures replayed when a client connects; older ones stay in the run history.
_MAX_REPLAYED_FAILURES = 5


@workflow_router.get("/catalog", response_model=WorkflowCatalog)
def get_catalog():
    """
    Returns a structured manifest of all available trigger and action nodes,
    including their field definitions and UI metadata (category, icon).
    Designed for the frontend catalog-driven editor to consume.
    """
    try:
        return build_catalog()
    except Exception as e:
        logger.error(f"Failed to build workflow catalog: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate workflow catalog.",
        ) from e


@workflow_router.get("/templates", response_model=List[WorkflowTemplateSummary])
def get_templates(user: User = Depends(get_current_user)):
    """
    Returns the curated starter workflows shown to users with an empty dashboard.

    Summaries only — the full definition never leaves the backend, since the
    client instantiates by id.
    """
    return [template.summary() for template in list_templates()]


@workflow_router.post("/templates/{template_id}/instantiate")
async def instantiate_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Create a workflow for the current user from a starter template.

    Shares the import path: the copy lands **paused** so its placeholder values
    (label names, recipients, cron) are reviewed in the editor before it can fire.
    """
    template = get_template(template_id)
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown workflow template '{template_id}'.",
        )

    schema = template.definition.model_copy(deep=True)
    schema.is_active = False

    try:
        return await _persist_new_workflow(db, user, schema, is_active=False)
    except Exception as e:
        logger.error(f"Error instantiating template {template_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not create the workflow from the template.",
        ) from e


@workflow_router.get("/get_workflows")
async def get_workflows(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    """
    Get a list of the all the workflows from the current user
    """
    try:
        return await WorkflowService.get_by_user_id(db, user.id)
    except Exception as e:
        logger.error(f"Error fetching workflows: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not fetch the workflow.",
        ) from e


@workflow_router.get("/get_workflow/{workflow_id}")
async def get_workflow(
    workflow_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        workflow = await WorkflowService.get_by_id_and_user(db, workflow_id, user.id)
        if workflow is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )
        return workflow
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching workflow {workflow_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not fetch the workflow {workflow_id}.",
        ) from e


@workflow_router.post("/run")
async def run_workflow(
    request: RunWorkflowRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        workflow = await WorkflowService.get_by_id_and_user(
            db, request.deployment_id, user.id
        )
        if workflow is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )
        return await DeploymentService.run(request.deployment_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error running workflow {request.deployment_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not run the workflow {request.deployment_id}",
        ) from e


@workflow_router.patch("/toggle")
async def toggle_workflow(
    request: ToggleWorkflowRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Pause or Resume a Prefect deployment and updates the status of the workflow in the database.
    """
    try:
        if (
            await WorkflowService.get_by_id_and_user(db, request.deployment_id, user.id)
            is None
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )

        await WorkflowService.update_is_active(
            db, request.deployment_id, request.status
        )

        result = await DeploymentService.toggle_workflow(
            deployment_id=request.deployment_id, active=request.status
        )

        await db.commit()  # we commit the database changes here because of sequential dependencies between service and manager
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error toggling workflow {request.deployment_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not toggle workflow {request.deployment_id}.",
        ) from e


async def _persist_new_workflow(
    db: AsyncSession,
    user: User,
    schema: WorkflowSchema,
    *,
    is_active: bool,
) -> Workflow:
    """Register a Prefect deployment for the schema and save the backing DB row.

    On DB failure the orphaned deployment is rolled back. When ``is_active`` is
    False the deployment is also paused so it can't fire before review.
    """
    deployment_id = None
    try:
        deployment_id = await DeploymentService.create_deployment_for_workflow(
            user.id, schema
        )

        webhook_secret = (
            WorkflowService.generate_webhook_secret()
            if WorkflowService.schema_has_webhook_trigger(schema)
            else None
        )

        new_workflow = await WorkflowService.create(
            db=db,
            workflow_id=deployment_id,
            user_id=user.id,
            schema=schema,
            webhook_secret=webhook_secret,
            is_active=is_active,
        )

        if not is_active:
            # Deployments are created active; pause so an imported schedule
            # trigger can't fire before the user reviews it.
            await DeploymentService.toggle_workflow(deployment_id, active=False)

        return new_workflow
    except Exception:
        # The Prefect deployment is created before the DB row; if the DB write
        # failed, roll back the now-orphaned deployment so its schedule can't
        # fire with no backing workflow.
        if deployment_id is not None:
            try:
                await DeploymentService.delete(deployment_id)
                logger.info(f"Rolled back orphan deployment {deployment_id}")
            except Exception as cleanup_err:
                logger.error(
                    f"Failed to roll back orphan deployment {deployment_id}: {cleanup_err}"
                )
        raise


@workflow_router.post("/create")
async def create_workflow(
    schema: WorkflowSchema,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Register a new workflow in Prefect and save it to the local database.
    """
    try:
        return await _persist_new_workflow(db, user, schema, is_active=True)
    except Exception as e:
        logger.error(f"Error creating workflow: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not create the workflow.",
        ) from e


@workflow_router.post("/import")
async def import_workflow(
    schema: WorkflowSchema,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Create a workflow from an exported definition (the /export JSON).

    Pydantic already validates the DAG (cycles/reachability) on parse; a
    malformed body returns 422. Imported workflows land **paused** so a foreign
    schedule/webhook trigger can't fire before the user reviews it.
    """
    schema.is_active = False
    try:
        return await _persist_new_workflow(db, user, schema, is_active=False)
    except Exception as e:
        logger.error(f"Error importing workflow: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not import the workflow.",
        ) from e


@workflow_router.patch("/update-config")
async def update_workflow_config(
    request: UpdateWorkflowRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Update the parameters/config of a specific Prefect deployment and also it's workflow corresponding entity.
    """
    try:
        if (
            await WorkflowService.get_by_id_and_user(db, request.deployment_id, user.id)
            is None
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )

        await WorkflowService.update_config(
            db, request.deployment_id, request.workflow_schema
        )

        result = await DeploymentService.update_workflow_config(
            deployment_id=request.deployment_id,
            new_params=DeploymentService.build_workflow_data(request.workflow_schema),
        )

        await db.commit()  # we commit the config update here because of sequential dependencies between service and manager
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating config for {request.deployment_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not update the workflow {request.deployment_id}.",
        ) from e


@workflow_router.delete("/delete")
async def delete_workflow(
    deployment_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Deletes a workflow from the database and deletes it's deployment from Prefect
    """
    try:
        if await WorkflowService.get_by_id_and_user(db, deployment_id, user.id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )

        await WorkflowService.delete_by_id(db, deployment_id)
        await DeploymentService.delete(deployment_id)
        await db.commit()  # to actually commit the changes to the database
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting workflow {deployment_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not delete workflow.",
        ) from e


@workflow_router.get("/histories", response_model=List[WorkflowRun])
async def get_workflow_histories(user: User = Depends(get_current_user)):
    """Fetches the history of all the deployments of the user"""
    try:
        return await DeploymentService.get_history(user.id)
    except Exception as e:
        logger.error(f"Error fetching deployment historeis for user {user.id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not fetch the workflow histories.",
        ) from e


@workflow_router.get("/{deployement_id}/history", response_model=List[WorkflowRun])
async def get_workflow_history(
    deployement_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fetches only the history for a specific deployment"""
    try:
        if (
            await WorkflowService.get_by_id_and_user(db, deployement_id, user.id)
            is None
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )

        return await DeploymentService.get_workflow_history(deployement_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching history for deployment {deployement_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not fetch the history of the workflow.",
        ) from e


@workflow_router.get("/{workflow_id}/export")
async def export_workflow(
    workflow_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Export a workflow's full definition as a downloadable JSON file."""
    try:
        workflow = await WorkflowService.get_by_id_and_user(db, workflow_id, user.id)
        if workflow is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workflow not found.",
            )

        schema = WorkflowSchema(
            name=workflow.name,
            description=workflow.description or "",
            is_active=workflow.is_active,
            execution_config=WorkflowExecutionConfig(**workflow.config),
            ui_metadata=UIMetadata(**workflow.ui_metadata)
            if workflow.ui_metadata
            else None,
        )

        return JSONResponse(
            content=jsonable_encoder(schema.model_dump(mode="json")),
            headers={
                "Content-Disposition": f'attachment; filename="{workflow.name}.json"'
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error exporting workflow {workflow_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Could not export the workflow {workflow_id}.",
        ) from e


@workflow_router.get("/runs/{run_id}/audit", response_model=WorkflowRunDetail)
async def get_run_audit(
    run_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Returns the persisted per-node execution audit for a run.

    `run_id` is the Prefect run id (the same value the history list rows carry).
    Surfaces node_results / trigger_data that Prefect introspection lacks.
    """
    record = await WorkflowRunService.get_by_prefect_run_id(db, run_id, user.id)
    if record is None:
        # 404 (not 403): don't leak another user's run; also covers runs that
        # predate the audit table or have no prefect_run_id.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Run audit not found.",
        )
    return record


@workflow_router.get("/runs/{run_id}/logs")
async def get_run_logs(run_id: UUID, user: User = Depends(get_current_user)):
    """
    Fetches the full terminal logs for a specific execution.
    Used when a user clicks the 'Eye' icon or 'View Logs' button.
    """
    try:
        if not await DeploymentService.user_owns_run(run_id, user.id):
            # 404 (not 403) so we don't leak the existence of another user's run.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Run not found.",
            )

        return await DeploymentService.get_run_logs(run_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching logs for run {run_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not retrieve logs for this run.",
        ) from e


def _websocket_token(websocket: WebSocket) -> str | None:
    """Access token from the browser's cookie, else from a bearer header.

    Browsers attach cookies to a WebSocket opened by any site, and neither CORS nor
    the CSRF middleware covers the handshake. So a cookie only counts when the
    request comes from our own frontend.
    """
    cookie = websocket.cookies.get(ACCESS_COOKIE)
    if cookie is not None:
        origin = websocket.headers.get("origin")
        if origin in (*settings.cors_origins, settings.frontend_url):
            return cookie
        logger.warning(f"WebSocket rejected: origin {origin!r} is not allowed")
        return None

    scheme, _, token = websocket.headers.get("authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else None


@workflow_router.websocket("/ws/workflows/{user_id}")
async def websocket_endpoint(websocket: WebSocket, user_id: str):
    # The user_id is taken from the verified token, never the path: reject if the
    # token is missing/invalid or doesn't match the path.
    token = _websocket_token(websocket)
    if not token:
        await websocket.close(code=1008)
        return
    try:
        payload = decode_access_token(token)
    except PyJWTError:
        await websocket.close(code=1008)
        return

    token_user_id = payload.get("sub")
    if token_user_id is None or token_user_id != user_id:
        await websocket.close(code=1008)
        return

    await manager.connect(user_id, websocket)
    uid = UUID(user_id)
    try:
        # Initial run snapshot so a (re)connecting client isn't blank. Sent to this
        # socket only: the user's other tabs already have it.
        try:
            latest_runs = await DeploymentService.get_latest_runs_status(uid)
            await manager.send_personal_message(
                {
                    "type": "workflow_update",
                    "data": [run.model_dump(mode="json") for run in latest_runs],
                },
                websocket,
            )
        except Exception as e:
            logger.error(f"Initial run snapshot failed for user {user_id}: {e}")

        # Replay failures that occurred while this user had no socket connected.
        # Live per-node events now arrive via the Postgres LISTEN listener
        # (core/event_listener.py) — no per-connection poll loop.
        try:
            async with db_session() as db:
                failed_runs = await WorkflowRunService.get_undelivered_failures(db, uid)
                for record in failed_runs[-_MAX_REPLAYED_FAILURES:]:
                    for node_id, result in (record.node_results or {}).items():
                        if result.get("status") != "failed":
                            continue
                        await manager.send_personal_message(
                            {
                                "type": "node_failed",
                                "workflow_id": str(record.workflow_id),
                                # The history page looks runs up by Prefect id.
                                "run_id": str(record.prefect_run_id or record.id),
                                "node_id": node_id,
                                "error": result.get("error"),
                            },
                            websocket,
                        )
                if failed_runs:
                    await WorkflowRunService.mark_notified(
                        db, [record.id for record in failed_runs]
                    )
        except Exception as e:
            logger.error(f"Failure replay failed for user {user_id}: {e}")

        # Keep the socket open; the global listener pushes live events. Reading
        # blocks until the client disconnects (and drains any pings/messages).
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        logger.warning(f"WebSocket disconnected for user {user_id}")
    finally:
        manager.disconnect(user_id, websocket)
