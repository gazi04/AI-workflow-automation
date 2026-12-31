from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from orchestration.flows.renew_watches_flow import renew_gmail_watches

FLOW = "orchestration.flows.renew_watches_flow"
USER_A = (uuid4(), "a@example.com")
USER_B = (uuid4(), "b@example.com")


@pytest.fixture
def gmail():
    """Patch the flow around two users with a connected Google account."""
    result = MagicMock()
    result.all.return_value = [USER_A, USER_B]
    session = AsyncMock()
    session.execute.return_value = result

    @asynccontextmanager
    async def fake_db_session():
        yield session

    with (
        patch(f"{FLOW}.db_session", fake_db_session),
        patch(f"{FLOW}.GmailService") as service,
    ):
        service.watch_mailbox_for_updates = AsyncMock(return_value={"historyId": "999"})
        service.handle_gmail_update = AsyncMock()
        yield service


async def test_rewatches_and_syncs_every_connected_account(gmail):
    await renew_gmail_watches.fn()

    assert gmail.watch_mailbox_for_updates.await_count == 2
    gmail.watch_mailbox_for_updates.assert_any_await(user_id=USER_A[0])
    gmail.watch_mailbox_for_updates.assert_any_await(user_id=USER_B[0])

    # A sync, not a jump: mail between the old and new history id is processed.
    assert gmail.handle_gmail_update.await_count == 2
    gmail.handle_gmail_update.assert_any_await(USER_A[1], "999")
    gmail.handle_gmail_update.assert_any_await(USER_B[1], "999")


async def test_one_failing_account_does_not_abort_the_rest(gmail):
    gmail.watch_mailbox_for_updates.side_effect = [
        RuntimeError("boom"),
        {"historyId": "777"},
    ]

    await renew_gmail_watches.fn()

    assert gmail.watch_mailbox_for_updates.await_count == 2
    gmail.handle_gmail_update.assert_awaited_once_with(USER_B[1], "777")


async def test_failed_watch_does_not_sync(gmail):
    gmail.watch_mailbox_for_updates.return_value = None

    await renew_gmail_watches.fn()

    gmail.handle_gmail_update.assert_not_awaited()
