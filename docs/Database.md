# Database

PostgreSQL, SQLAlchemy models, Alembic migrations. Taken from the models on 2026-12-30.
`core/models.py` imports every model and must load before any DB operation.

## ER diagram

```mermaid
erDiagram
    users ||--o{ connected_accounts : has
    users ||--o{ refresh_tokens : has
    users ||--o{ oauth_states : starts
    users ||--o| user_settings : has
    users ||--o{ workflows : owns
    workflows ||--o{ workflow_runs : generates
    workflows ||--o{ processed_messages : deduplicates

    users {
        uuid id PK
        string email UK
        string password_hash
        string full_name
        boolean is_active
        timestamp created_at
        timestamp updated_at
    }

    user_settings {
        uuid user_id PK,FK
        string timezone
        string default_llm_provider
        jsonb notification_preferences
        timestamp created_at
        timestamp updated_at
    }

    connected_accounts {
        uuid id PK
        uuid user_id FK
        string provider
        string provider_account_id
        boolean is_connected
        text access_token
        text refresh_token
        timestamp token_expires_at
        text scope
        jsonb metadata_account
        text last_synced_history_id
        timestamp last_synced_started_at
        text latest_observed_history_id
        boolean sync_pending
        timestamp created_at
        timestamp updated_at
    }

    refresh_tokens {
        uuid id PK
        uuid user_id FK
        string token UK
        timestamp expires_at
        boolean is_revoked
        timestamp created_at
    }

    oauth_states {
        uuid id PK
        string state
        string code_verifier
        uuid user_id FK
        string provider
        timestamp expires_at
        timestamp created_at
    }

    auth_codes {
        uuid id PK
        string code
        text access_token
        text refresh_token
        timestamp expires_at
        timestamp created_at
    }

    workflows {
        uuid id PK
        uuid user_id FK
        string name
        text description
        boolean is_active
        jsonb config
        jsonb ui_metadata
        integer version
        string webhook_secret
        timestamp created_at
        timestamp updated_at
        timestamp last_triggered_at
    }

    workflow_runs {
        uuid id PK
        uuid workflow_id FK
        uuid user_id
        uuid prefect_run_id
        jsonb trigger_data
        jsonb node_results
        string status
        integer duration_ms
        boolean failure_notified
        timestamp triggered_at
        timestamp created_at
    }

    processed_messages {
        uuid id PK
        string message_id
        uuid workflow_id FK
        timestamp processed_at
    }
```

## Notes

- `workflows.id` is the Prefect deployment ID.
- `workflows.config` holds the `execution_config`: nodes, edges and start nodes. The sender filter
  key is `from`. Rows saved before 2026-12-30 may use `from_email`; both load.
- `workflows.version` goes up on each update, but old versions are not kept.
- `connected_accounts` is unique per `(user_id, provider)`. Its tokens are Fernet-encrypted.
- The history and sync columns on `connected_accounts` are used only for Gmail.
- `refresh_tokens.token` stores a SHA-256 hash, never the token.
- `auth_codes` holds plaintext tokens for a login that must finish within 60 seconds. Used rows are
  deleted.
- `processed_messages` is unique per `(message_id, workflow_id)`, so one email triggers a workflow
  once.
- `workflow_runs.user_id` has no foreign key.
- Starter templates are Python constants in `workflow/schemas/templates.py`, not a table.
