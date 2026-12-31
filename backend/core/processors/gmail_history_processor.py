import asyncio
import base64
from email.message import Message
from email.utils import parseaddr
from typing import Any
from uuid import UUID
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from core.database import db_session
from core.setup_logging import setup_logger
from gmail.schemas.message import GmailMessage, GmailMessagePart
from orchestration.services.deployment_service import DeploymentService
from processed_messages.services import ProcessedMessageService
from workflow.schemas import WorkflowExecutionConfig
from workflow.services.workflow_service import WorkflowService


# Retries per request, done by googleapiclient itself: exponential backoff on 429,
# 5xx, rate-limit 403s and dropped connections.
_GMAIL_RETRIES = 2


class SyncIncompleteError(Exception):
    """Raised when at least one message in a sync pass has to be tried again.

    Propagated out of ``fetch_and_process`` so the drain loop in
    ``GmailService.handle_gmail_update`` withholds the baseline advance and the
    next sync retries the failed message(s).
    """


class GmailHistoryProcessor:
    """
    Helper class to manage the lifecycle of the Gmail service
    and shared state for a single sync job.
    """

    def __init__(self, creds: Credentials, user_id: UUID):
        self.creds = creds
        self.user_id = user_id
        self.service: Any = None
        self._needs_retry = False

    async def __aenter__(self):
        # Discovery build does I/O and googleapiclient is synchronous — keep it
        # off the event loop, which this processor shares with the API process
        # when it runs as a webhook BackgroundTask.
        self.service = await asyncio.to_thread(
            build, "gmail", "v1", credentials=self.creds
        )
        self.logger = setup_logger("Gmail History Processor")
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.service:
            self.service.close()

    async def fetch_and_process(self, start_history_id: str) -> None:
        unique_message_ids: set[str] = set()
        page_token = None

        # Batch-level flag set by _process_single_message when a message couldn't
        # be fetched or triggered. That must not advance the sync baseline, so we
        # raise after the loop; the other messages are still processed first.
        self._needs_retry = False

        # history.list is paged; loop until there is no nextPageToken so messages
        # beyond the first page (busy mailbox / after downtime) aren't dropped.
        while True:
            history_response = await asyncio.to_thread(
                self.service.users()
                .history()
                .list(
                    userId="me",
                    startHistoryId=start_history_id,
                    pageToken=page_token,
                )
                .execute,
                num_retries=_GMAIL_RETRIES,
            )
            self._collect_message_ids(history_response, unique_message_ids)

            page_token = history_response.get("nextPageToken")
            if not page_token:
                break

        active_workflows = None
        if unique_message_ids:
            async with db_session() as db:
                active_workflows = await self._load_active_workflows(db)

        for message_id in unique_message_ids:
            await self._process_single_message(message_id, active_workflows)

        if self._needs_retry:
            raise SyncIncompleteError(
                "One or more messages could not be processed; baseline withheld for retry."
            )

    def _collect_message_ids(self, history_response, sink: set[str]) -> None:
        for history_record in history_response.get("history", []):
            if "messagesAdded" not in history_record:
                continue

            for message_item in history_record["messagesAdded"]:
                message_id = message_item["message"]["id"]
                sink.add(message_id)

    async def _load_active_workflows(self, db):
        workflows = await WorkflowService.get_by_user_id(db, self.user_id)
        active = []
        for workflow in workflows:
            if not workflow.is_active:
                continue

            try:
                workflow_config = WorkflowExecutionConfig.model_validate(
                    workflow.config
                )
            except ValidationError as e:
                # One broken workflow must not stop the user's other ones.
                self.logger.error(f"Skipping invalid workflow {workflow.id}: {e}")
                continue

            active.append((workflow, workflow_config))

        return active

    async def _process_single_message(self, message_id: str, active_workflows=None):
        """Trigger every workflow that matches one message.

        Never raises. A failure that may not happen again sets ``_needs_retry``;
        one that would happen every time is logged and skipped.
        """
        try:
            raw_message = await self._fetch_message(message_id)
        except HttpError as e:
            if e.resp.status == 404:
                self.logger.warning(
                    f"Message {message_id} not found (likely deleted). Skipping."
                )
                return
            self.logger.error(f"Gmail API error for message {message_id}: {e}")
            self._needs_retry = True
            return
        except Exception as e:
            self.logger.error(f"Failed to fetch message {message_id}: {e}")
            self._needs_retry = True
            return

        try:
            email_data = self._extract_email(message_id, raw_message)
        except Exception as e:
            # The content won't change, so reading it again would fail the same way.
            self.logger.error(f"Skipping unreadable message {message_id}: {e}")
            return

        if email_data is None:
            return

        try:
            await self._trigger_matching_workflows(email_data, active_workflows)
        except Exception as e:
            self.logger.error(f"Failed to process message {message_id}: {e}")
            self._needs_retry = True

    async def _fetch_message(self, message_id: str) -> dict[str, Any]:
        request = self.service.users().messages().get(userId="me", id=message_id)
        # Once one message has failed, Gmail is probably struggling: stop waiting on
        # the rest. The whole pass is retried later anyway.
        num_retries = 0 if self._needs_retry else _GMAIL_RETRIES
        return await asyncio.to_thread(request.execute, num_retries=num_retries)

    def _extract_email(
        self, message_id: str, raw_message: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Build the trigger payload, or None if the message isn't inbox mail."""
        message = GmailMessage.model_validate(raw_message)

        labels = message.label_ids
        if "INBOX" not in labels or "SPAM" in labels or "TRASH" in labels:
            return None

        headers = message.payload.headers

        def header(name: str) -> str:
            return next((h.value for h in headers if h.name.lower() == name), "")

        return {
            "message_id": message_id,
            "thread_id": message.thread_id,
            "subject": header("subject"),
            "from": header("from"),
            "snippet": message.snippet,
            "header_message_id": header("message-id"),
            "references": header("references"),
            "body": self._get_email_body(message.payload) or message.snippet,
        }

    async def _trigger_matching_workflows(
        self, email_data: dict[str, Any], active_workflows=None
    ) -> None:
        email_from = email_data["from"].lower()
        email_subject = email_data["subject"].lower()

        async with db_session() as db:
            workflows = active_workflows
            if workflows is None:
                workflows = await self._load_active_workflows(db)

            for workflow, workflow_config in workflows:
                start_node_ids = workflow_config.start_node_ids
                nodes = workflow_config.nodes

                matched_trigger_node_id = None

                for node_id in start_node_ids:
                    node = nodes.get(node_id)
                    if not node:
                        continue

                    node_type = node.type
                    node_config = node.config

                    if node_type == "trigger" and node_config.type == "email_received":
                        trigger_from = (
                            (node_config.config.from_email or "").strip().lower()
                        )
                        if trigger_from:
                            # Match the sender's address exactly, not as a
                            # substring — otherwise a from_email of "o.com"
                            # matches almost anything. parseaddr pulls the
                            # bare address out of a "Name <addr>" header.
                            _, sender_addr = parseaddr(email_from)
                            _, trigger_addr = parseaddr(trigger_from)
                            trigger_addr = trigger_addr or trigger_from
                            if sender_addr != trigger_addr:
                                continue

                        trigger_subject = (
                            (node_config.config.subject_contains or "").strip().lower()
                        )
                        if trigger_subject and trigger_subject not in email_subject:
                            continue

                        matched_trigger_node_id = node_id
                        break

                if not matched_trigger_node_id:
                    continue

                exists_processed_message = (
                    await ProcessedMessageService.get_by_message_id_and_workflow_id(
                        db, email_data["message_id"], workflow.id
                    )
                )

                if exists_processed_message:
                    continue

                # We pass the context directly to the deployment run
                trigger_context = {
                    "trigger_context": {
                        "original_email": email_data,
                        "matched_trigger_node_id": matched_trigger_node_id,
                    }
                }

                # Trigger first; only mark processed once the deployment is
                # successfully scheduled. On failure, flag the batch and move
                # on so the baseline is withheld and this message is retried.
                try:
                    await DeploymentService.run(workflow.id, trigger_context)
                except Exception as e:
                    self.logger.error(
                        f"Failed to trigger deployment for workflow {workflow.id}: {e}"
                    )
                    self._needs_retry = True
                    continue

                try:
                    await ProcessedMessageService.create(
                        db, email_data["message_id"], workflow.id
                    )
                except IntegrityError:
                    # The duplicate case is handled by ON CONFLICT DO NOTHING
                    # in the service. This stays as a backstop for the FK
                    # path — a workflow deleted mid-batch — so one dead
                    # workflow can't abort the whole drain.
                    await db.rollback()
                except Exception as e:
                    # The run has already started, so asking for a retry here
                    # would start it a second time.
                    self.logger.error(
                        f"Workflow {workflow.id} was triggered, but message "
                        f"{email_data['message_id']} could not be recorded: {e}"
                    )
                    await db.rollback()

    @staticmethod
    def _charset_for(part: GmailMessagePart) -> str:
        """Read the declared charset from the part's Content-Type header.

        Falls back to utf-8 when absent so non-UTF-8 bodies (latin-1,
        windows-1252) decode correctly instead of being mangled.
        """
        ct = next(
            (h.value for h in part.headers if h.name.lower() == "content-type"),
            "",
        )
        msg = Message()
        msg["content-type"] = ct
        return msg.get_content_charset() or "utf-8"

    def _decode_part(self, part: GmailMessagePart) -> str:
        """Decode a part's base64 body using its declared charset."""
        raw = base64.urlsafe_b64decode(part.body.data)  # type: ignore[union-attr,arg-type]
        try:
            return raw.decode(self._charset_for(part), errors="replace")
        except LookupError:
            # Unknown/invalid codec name — fall back to lossy utf-8.
            return raw.decode("utf-8", errors="replace")

    def _get_email_body(self, payload: GmailMessagePart) -> str:
        """
        Recursively extracts the plain text body from the email payload.
        """
        if payload.mime_type == "text/plain" and payload.body and payload.body.data:
            return self._decode_part(payload)

        for part in payload.parts:
            if part.mime_type == "text/plain" and part.body and part.body.data:
                return self._decode_part(part)

            if part.mime_type.startswith("multipart"):
                body = self._get_email_body(part)
                if body:
                    return body

        return ""
