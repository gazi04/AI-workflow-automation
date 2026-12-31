from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

from orchestration.flows.cleanup_auth_flow import cleanup_expired_auth


@asynccontextmanager
async def fake_db_session(session):
    yield session


async def test_purges_every_auth_table():
    session = AsyncMock()
    # Each model's filtered delete returns a rowcount.
    mock_result = MagicMock(rowcount=3)
    session.execute = AsyncMock(return_value=mock_result)

    with patch(
        "orchestration.flows.cleanup_auth_flow.db_session",
        side_effect=lambda: fake_db_session(session),
    ):
        await cleanup_expired_auth.fn()

    # One filtered delete + commit per table (OAuthState, RefreshToken).
    assert session.execute.call_count == 2
    assert session.commit.call_count == 2
    session.rollback.assert_not_called()


async def test_one_table_failure_does_not_abort_the_rest():
    session = AsyncMock()
    # First table's delete raises; the other must still run.
    session.execute = AsyncMock(
        side_effect=[
            RuntimeError("boom"),
            MagicMock(rowcount=7),
        ]
    )

    with patch(
        "orchestration.flows.cleanup_auth_flow.db_session",
        side_effect=lambda: fake_db_session(session),
    ):
        await cleanup_expired_auth.fn()

    # Both tables attempted; the failing one rolled back, the other committed.
    assert session.execute.call_count == 2
    session.rollback.assert_called_once()
    assert session.commit.call_count == 1
