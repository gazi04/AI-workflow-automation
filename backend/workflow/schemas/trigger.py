from prefect.schedules import Cron
from pydantic import BaseModel, ConfigDict, Field, EmailStr, field_validator
from typing import Any, Literal, Optional, Union, Annotated


class ManualConfig(BaseModel):
    description: str = "Triggered manually via the UI"


class EmailReceivedConfig(BaseModel):
    # Older rows were stored under the field name ("from_email"); without this the
    # reload only accepts the "from" alias and silently drops the sender filter.
    model_config = ConfigDict(populate_by_name=True)

    from_email: Optional[EmailStr] = Field(None, alias="from")
    subject_contains: Optional[str] = None

    # The editor submits an untouched or cleared input as "", meaning "any sender".
    @field_validator("from_email", mode="before")
    @classmethod
    def _blank_sender_is_no_filter(cls, v: Any) -> Any:
        return None if isinstance(v, str) and not v.strip() else v


class NewSheetRowConfig(BaseModel):
    spreadsheet_id: str


class ScheduleConfig(BaseModel):
    cron: str = Field(..., json_schema_extra={"widget": "cron", "example": "0 9 * * *"})
    description: str = "Runs on a schedule"

    @field_validator("cron")
    @classmethod
    def validate_cron(cls, v: str) -> str:
        # Prefect's own check, so whatever passes here can also be deployed.
        return Cron(v).cron or v


class WebhookConfig(BaseModel):
    description: str = "Triggered by an HTTP request"


class ManualTrigger(BaseModel):
    type: Literal["manual"]
    config: ManualConfig

    model_config = ConfigDict(
        json_schema_extra={
            "category": "General",
            "icon": "lucide-hand",
            "outputs": ["description"],
        }
    )


class EmailReceivedTrigger(BaseModel):
    type: Literal["email_received"]
    config: EmailReceivedConfig

    model_config = ConfigDict(
        json_schema_extra={
            "category": "Communication",
            "icon": "lucide-mail",
            "outputs": ["from", "subject", "body", "id", "thread_id"],
        }
    )


class NewSheetRowTrigger(BaseModel):
    type: Literal["new_sheet_row"]
    config: NewSheetRowConfig

    model_config = ConfigDict(
        json_schema_extra={
            "category": "Data",
            "icon": "lucide-file-spreadsheet",
            "outputs": ["spreadsheet_id", "row_data"],
            # No poller fires this trigger, so a workflow built on it deploys
            # and then never runs. Gated out of the catalog until the Sheets
            # executor exists — see docs/plans/sheets_trigger.md.
            "status": "coming_soon",
        }
    )


class ScheduleTrigger(BaseModel):
    type: Literal["schedule"]
    config: ScheduleConfig

    model_config = ConfigDict(
        json_schema_extra={
            "category": "General",
            "icon": "lucide-calendar",
            "outputs": ["timestamp"],
        }
    )


class WebhookTrigger(BaseModel):
    type: Literal["webhook"]
    config: WebhookConfig

    model_config = ConfigDict(
        json_schema_extra={
            "category": "Developer",
            "icon": "lucide-webhook",
            "outputs": ["body", "headers", "query"],
        }
    )


Trigger = Annotated[
    Union[
        EmailReceivedTrigger,
        ManualTrigger,
        NewSheetRowTrigger,
        ScheduleTrigger,
        WebhookTrigger,
    ],
    Field(discriminator="type"),
]
