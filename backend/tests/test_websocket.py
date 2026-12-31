from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from auth.utils import create_access_token
from core.config_loader import settings
from core.cookies import ACCESS_COOKIE
from main import app

ROUTER = "workflow.routes.workflow_router"
USER_ID = str(uuid4())


@pytest.fixture
def replay():
    """Patch what the endpoint loads on connect; yields the run service mock."""

    @asynccontextmanager
    async def fake_db_session():
        yield AsyncMock()

    with (
        patch(
            f"{ROUTER}.DeploymentService.get_latest_runs_status",
            new=AsyncMock(return_value=[]),
        ),
        patch(f"{ROUTER}.db_session", fake_db_session),
        patch(f"{ROUTER}.WorkflowRunService") as run_service,
    ):
        run_service.get_undelivered_failures = AsyncMock(return_value=[])
        run_service.mark_notified = AsyncMock()
        yield run_service


def _token(user_id: str = USER_ID) -> str:
    return create_access_token({"sub": user_id, "email": "ws@example.com"})


def _cookie_headers(origin: str | None, token: str | None = None) -> dict:
    headers = {"cookie": f"{ACCESS_COOKIE}={token or _token()}"}
    if origin is not None:
        headers["origin"] = origin
    return headers


def _connect(headers: dict | None = None, query: str = ""):
    return TestClient(app).websocket_connect(
        f"/api/workflow/ws/workflows/{USER_ID}{query}", headers=headers or {}
    )


def _assert_rejected(headers: dict | None = None, query: str = "") -> None:
    with pytest.raises(WebSocketDisconnect) as exc, _connect(headers, query):
        pass
    assert exc.value.code == 1008


def test_browser_connects_with_its_cookie(replay):
    with _connect(_cookie_headers(settings.cors_origins[0])) as websocket:
        assert websocket.receive_json() == {"type": "workflow_update", "data": []}


def test_frontend_url_is_an_allowed_origin(replay):
    with (
        patch.object(settings, "frontend_url", "https://app.example.com"),
        _connect(_cookie_headers("https://app.example.com")) as websocket,
    ):
        assert websocket.receive_json()["type"] == "workflow_update"


@pytest.mark.parametrize("origin", ["https://evil.example", "null", None])
def test_cookie_from_another_origin_is_rejected(origin, replay):
    _assert_rejected(_cookie_headers(origin))


def test_non_browser_client_connects_with_a_bearer_header(replay):
    with _connect({"Authorization": f"Bearer {_token()}"}) as websocket:
        assert websocket.receive_json()["type"] == "workflow_update"


def test_rejects_missing_invalid_or_foreign_credentials(replay):
    origin = settings.cors_origins[0]
    _assert_rejected()
    _assert_rejected(_cookie_headers(origin, token="not-a-jwt"))
    _assert_rejected(_cookie_headers(origin, token=_token(str(uuid4()))))


def test_token_in_the_url_is_not_accepted(replay):
    _assert_rejected(query=f"?token={_token()}")


def test_only_the_newest_failures_are_replayed_but_all_are_marked(replay):
    records = [
        SimpleNamespace(
            id=uuid4(),
            workflow_id=uuid4(),
            prefect_run_id=uuid4(),
            node_results={
                "ok": {"status": "success"},
                "bad": {"status": "failed", "error": f"error {i}"},
            },
        )
        for i in range(8)
    ]
    replay.get_undelivered_failures.return_value = records

    with _connect(_cookie_headers(settings.cors_origins[0])) as websocket:
        websocket.receive_json()  # snapshot
        messages = [websocket.receive_json() for _ in range(5)]

    assert [m["error"] for m in messages] == [f"error {i}" for i in range(3, 8)]
    assert messages[-1]["run_id"] == str(records[-1].prefect_run_id)
    assert replay.mark_notified.await_args.args[1] == [r.id for r in records]
