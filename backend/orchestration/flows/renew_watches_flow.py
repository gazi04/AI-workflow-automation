# The models are imported at the top level to resolve SQLAlchemy mapper
# string resolution and circular-import issues before any DB operation.
import core.models  # noqa: F401

from prefect import flow, get_run_logger
from sqlalchemy import select

from core.database import db_session
from core.setup_logging import setup_logger
from auth.models.connected_account import ConnectedAccount
from gmail.services.gmail_service import GmailService
from user.models.user import User


@flow(name="Renew Gmail Watches", log_prints=True)
async def renew_gmail_watches():
    """Re-arm the Gmail `users.watch` for every connected Google account.

    Gmail push subscriptions expire after ~7 days and are otherwise only armed at
    login. This flow runs daily and blindly re-watches every connected account.
    `users.watch` is idempotent — each call resets the 7-day clock and returns a
    fresh historyId — so no expiration bookkeeping is needed.

    Each account is then synced up to that historyId. This retries messages an
    earlier sync failed on, and keeps a quiet mailbox's history id from expiring.
    """
    # Prefect's run logger surfaces output in the run logs; fall back to the local
    # logger when there is no Prefect run context (e.g. unit tests calling .fn).
    try:
        logger = get_run_logger()
    except Exception:
        logger = setup_logger("Renew Gmail Watches")

    async with db_session() as db:
        result = await db.execute(
            select(User.id, User.email)
            .join(ConnectedAccount, ConnectedAccount.user_id == User.id)
            .where(
                ConnectedAccount.provider == "google",
                ConnectedAccount.is_connected.is_(True),
            )
        )
        users = result.all()

    logger.info(f"Re-watching {len(users)} connected Google account(s)")

    for user_id, email in users:
        try:
            resp = await GmailService.watch_mailbox_for_updates(user_id=user_id)
            if resp and resp.get("historyId"):
                await GmailService.handle_gmail_update(email, resp["historyId"])
                logger.info(f"Re-watched account for user {user_id}")
            else:
                logger.warning(f"Re-watch returned no historyId for user {user_id}")
        except Exception as e:
            # One bad account must not abort the rest of the batch.
            logger.error(f"Re-watch failed for user {user_id}: {e}")
