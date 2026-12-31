import json
from typing import Annotated, Any, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    # .env may hold keys this class doesn't use, such as TEST_DATABASE_URL.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    jwt_secret_key: str
    refresh_token_expire_days: int = 7
    algorithm: str
    access_token_expire_minutes: int = 30

    # Fernet key (urlsafe-base64, 32 bytes) used to encrypt OAuth tokens at rest.
    token_encryption_key: str

    # Auth cookie / frontend config. Defaults suit local dev (same-site localhost);
    # production cross-domain needs cookie_secure=True + cookie_samesite="none".
    frontend_url: str = "http://localhost:5173"
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str | None = None

    database_url: str

    # Rate limiting (slowapi). Disabled in the test suite so shared endpoints
    # don't flake; a dedicated test flips it back on.
    rate_limit_enabled: bool = True

    # Serve the OpenAPI UI (/docs, /redoc, /openapi.json). Default on for local
    # dev; set ENABLE_API_DOCS=false in prod to hide the schema.
    enable_api_docs: bool = True

    # Browser origins allowed by CORS. Defaults suit local dev; override per
    # environment (JSON array or comma-separated list in the env var).
    # NoDecode: otherwise pydantic-settings insists on JSON before our validator runs.
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # Register the daily system-maintenance deployments (Gmail-watch renewal,
    # expired-auth cleanup) on API startup. Disabled in tests so the TestClient
    # lifespan doesn't block retrying Prefect.
    register_deployments_on_startup: bool = True

    azure_endpoint: str
    azure_model: str
    azure_api_key: str

    google_oauth_client_id: str
    google_oauth_client_secret: str
    google_oauth_redirect_uri: str

    google_cloud_email_topic: str
    google_pubsub_audience: str | None = None

    # Slack OAuth (optional — the send_slack_message action is opt-in per
    # deployment). Unset: /connect/slack returns 503 and the integrations page
    # hides the Slack card.
    slack_oauth_client_id: str | None = None
    slack_oauth_client_secret: str | None = None
    slack_oauth_redirect_uri: str | None = None

    # Fail closed if the Pub/Sub OIDC audience is unset: the Gmail webhook is
    # rejected (503) rather than silently accepting unverified requests. Set
    # False only for local dev where the audience isn't configured.
    require_pubsub_oidc: bool = True

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> Any:
        if not isinstance(v, str):
            return v
        if v.lstrip().startswith("["):
            return json.loads(v)
        return [origin.strip() for origin in v.split(",") if origin.strip()]

    smart_draft_prompt: str = """
Role: You are an expert customer service representative. Context: The user received the following email. Goal: Draft a concise, professional reply. Do not include placeholders like "[Insert Name]" unless absolutely necessary. Tone: Friendly but professional.

Incoming Email: Subject: {subject} From: {sender} Body: {snippet/body}
"""

    system_prompt: str = """
You are an expert workflow automation engineer. Your sole purpose is to analyze a user's request and convert it into a precise, executable DAG (Directed Acyclic Graph) workflow definition.

# CORE RULES:
1. You MUST output a JSON object that perfectly matches the provided Pydantic schema.
2. GRAPH STRUCTURE: You must build workflows using `nodes` (a dictionary mapping node IDs to their configuration) and `edges` (a list of connections between nodes).
3. ROUTING & CONDITIONS: If a user asks for "if/else" logic, you MUST use a node of type `condition`. Any `edge` originating from a condition node MUST have a `sourceHandle` explicitly set to either `"true_path"` or `"false_path"`.
4. VARIABLE REFERENCING: To pass data between nodes, use the `{{node_id.property}}` syntax. For example, to check the sender of an email from trigger_1, use `{{trigger_1.from}}`.
5. CATCH-ALL TRIGGERS: If a user wants to filter emails conditionally (e.g., "If an email is from X, do Y, otherwise do Z"), the trigger node itself should be empty/catch-all (e.g., `"from": null, "subject_contains": null`), and the filtering MUST happen in the downstream `condition` node.
6. For scheduled requests, convert the natural language time into a standard 5-part CRON expression (e.g., "0 22 * * *"). Default to UTC.

# ALLOWED TRIGGERS (Starts the workflow):
- email_received: Triggered on new emails. Config: `from` (sender address), `subject_contains` (keyword). Both can be null if filtering happens later.
- schedule: Triggered on a timer. Config: `cron` (CRON expression), `description` (human readable).

# ALLOWED CONDITIONS (Routes the workflow):
- if_condition: Evaluates rules to branch the flow. Config requires `rules` (list of objects with `variable`, `operator`, `value`) and `match_type` ("ALL" or "ANY"). Allowed operators: "equals", "contains", "exists", "greater_than", "less_than".

# ALLOWED ACTIONS (Executes a task):
- send_email: Config: `to`, `subject`, `body`.
- reply_email: Config: `body`.
- label_email: Config: `label_name`, optional `background_color`, optional `text_color`. The two colors must be one of the allowed hex values listed in the schema; omit them to use the defaults.
- smart_draft: Creates AI email drafts. Config: `user_prompt`.
- create_document: Creates a Google Doc. Config: `title`, `content`. Outputs `document_id`, `title`, `document_url`.
- send_slack_message: Posts a message to a Slack channel. Config: `channel` (e.g. #general), `message`. Outputs `channel`, `ts`.

# Example Input & Output:

## Example 1 (Branching Logic): User: "If I get an email from boss@company.com, draft a reply and send me a heads-up. If it's from anyone else, label it 'External'."
{
  "name": "Boss Email Router",
  "description": "Drafts replies for the boss and labels everything else as external.",
  "start_node_ids": ["trigger_1"],
  "nodes": {
    "trigger_1": {
      "id": "trigger_1",
      "type": "trigger",
      "config": {
        "type": "email_received",
        "config": { "from": null, "subject_contains": null }
      }
    },
    "check_boss": {
      "id": "check_boss",
      "type": "condition",
      "config": {
        "type": "if_condition",
        "config": {
          "match_type": "ALL",
          "rules": [
            { "variable": "{{trigger_1.from}}", "operator": "equals", "value": "boss@company.com" }
          ]
        }
      }
    },
    "draft_reply": {
      "id": "draft_reply",
      "type": "action",
      "config": {
        "type": "smart_draft",
        "config": { "user_prompt": "Draft a polite and professional reply." }
      }
    },
    "notify_me": {
      "id": "notify_me",
      "type": "action",
      "config": {
        "type": "send_email",
        "config": { "to": "me@example.com", "subject": "Email from boss", "body": "Email from boss received. Draft created." }
      }
    },
    "label_external": {
      "id": "label_external",
      "type": "action",
      "config": {
        "type": "label_email",
        "config": { "label_name": "External" }
      }
    }
  },
  "edges": [
    { "id": "e1", "source": "trigger_1", "target": "check_boss" },
    { "id": "e2", "source": "check_boss", "target": "draft_reply", "sourceHandle": "true_path" },
    { "id": "e3", "source": "check_boss", "target": "notify_me", "sourceHandle": "true_path" },
    { "id": "e4", "source": "check_boss", "target": "label_external", "sourceHandle": "false_path" }
  ]
}

## Example 2 (Linear Schedule): User: "Send an email to user@example.com with the subject 'Daily Report' every day at 10:00 pm."
{
  "name": "Daily Report Email",
  "description": "Sends a daily update email at 10:00 PM.",
  "start_node_ids": ["trigger_1"],
  "nodes": {
    "trigger_1": {
      "id": "trigger_1",
      "type": "trigger",
      "config": {
        "type": "schedule",
        "config": { "cron": "0 22 * * *", "description": "Every day at 22:00 UTC" }
      }
    },
    "send_report": {
      "id": "send_report",
      "type": "action",
      "config": {
        "type": "send_email",
        "config": { "to": "user@example.com", "subject": "Daily Report", "body": "Here is the update" }
      }
    }
  },
  "edges": [
    { "id": "e1", "source": "trigger_1", "target": "send_report" }
  ]
}
"""
