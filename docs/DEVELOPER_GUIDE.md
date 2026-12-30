# Developer Guide

Users build workflows as graphs of triggers, conditions and actions. The backend stores each graph,
deploys it to Prefect, and a Prefect worker runs it.

## 1. Architecture

| Part | Technology | Job |
|---|---|---|
| Frontend | SvelteKit 5, `@xyflow/svelte` | Visual editor, dashboard, history |
| API | FastAPI | Auth, workflow CRUD, webhooks, WebSocket |
| Database | PostgreSQL, SQLAlchemy, Alembic | Users, connections, workflows, run records |
| Orchestration | Prefect server and worker | Schedules and runs workflows |
| AI | Azure AI Inference | Turns text into a workflow. **Paused**, see [the plan](plans/ai_feature_lock.md) |

How a workflow runs:

1. The user saves a workflow. The API creates a Prefect deployment, then stores the row under the
   same ID. If the database write fails, the deployment is removed.
2. A trigger fires: a manual run, a cron schedule, a webhook call or a Gmail notification.
3. The Prefect worker runs `execute_automation_flow` in `orchestration/flows/master_flow.py`.
4. The worker publishes node events with Postgres `NOTIFY`. The API has one `LISTEN` thread
   (`core/event_listener.py`) that forwards them over a WebSocket. **Known issue:** browsers cannot
   connect yet ([#24](whats_left.md)).
5. The run's node results are saved in `workflow_runs`.

For Gmail, a Pub/Sub push reaches `POST /api/webhooks/gmail`. `GmailHistoryProcessor` fetches the new
messages and matches them against active workflows. `processed_messages` stops one email from
triggering the same workflow twice.

## 2. Code layout

```text
backend/
├── ai/                  # Prompt-to-workflow and smart drafts (paused)
├── auth/                # Login, sessions, Google and Slack connections
├── core/                # Settings, database, cookies, encryption, event listener, Gmail processor
├── gmail/               # Gmail service and all webhook routes
├── orchestration/       # Prefect flows, tasks and the deployment service
├── processed_messages/  # Email deduplication
├── user/                # Users and settings
├── utils/               # Catalog, conditions, variable resolution
└── workflow/            # Workflow schemas, routes, services, run records, templates
website/src/
├── lib/                 # Components, API client, stores, types
└── routes/              # Pages, see Front-End.md
```

- Each domain is layered `routes → services → schemas → models`. `import-linter` enforces this.
- `core/models.py` imports every ORM model. Import it before any database work.
- In requests, get a session with `Depends(get_db)`. In flows and scripts, use `db_session()`.

## 3. The workflow schema

`WorkflowSchema` holds the name, description, `is_active`, `execution_config` and optional
`ui_metadata` (canvas positions, not used when running).

`execution_config` holds:

- `nodes`: a dictionary keyed by node ID
- `edges`: source and target pairs, with an optional `sourceHandle`
- `start_node_ids`: the triggers

Saving is rejected with 422 if the graph has a cycle or an unreachable node, or if it lacks a
connected trigger or an action or condition.
An `error_path` edge must start at an action or a condition.

| `sourceHandle` | Followed when |
|---|---|
| none | The action succeeded |
| `true_path`, `false_path` | The condition gave that result |
| `error_path` | The node failed |

### Node types

| Kind | Types |
|---|---|
| Triggers | `manual`, `schedule`, `email_received`, `webhook` |
| Conditions | `if_condition` |
| Actions | `send_email`, `reply_email`, `label_email`, `smart_draft`, `create_document`, `send_slack_message` |

- `new_sheet_row` is in the schema but hidden, because nothing runs it.
- `reply_email`, `label_email` and `smart_draft` need an email trigger.
- `create_document` can only reach files this app created (`drive.file` scope).
- `send_slack_message` needs the `SLACK_OAUTH_*` settings and a connected workspace.

## 4. How a run works

- The flow walks the graph breadth-first. It submits a whole level before waiting for any result, so
  branches at the same depth run in parallel.
- `run_context` holds `trigger` and `node_outputs`. Each output is also available under its node ID.
- `{{node_id.field}}` is replaced by `utils/resolve_variables.py`. The result is always text. Add a
  fallback with `{{node_id.field | "default"}}`. Without one, a missing path raises
  `VariableResolutionError`.
- Prefect retries a task before the node counts as failed.
- With an `error_path` edge, a failure is *handled*: the handler runs and can use
  `{{failed_node.error}}`, and Prefect marks the run completed. Without one, the node's children are
  skipped and the run fails.
- The saved status is `success`, `partial` (some failed or were handled) or `failed`.

**Deployment contract:** the flow expects a full `WorkflowSchema` as `workflow_data`. Always build it
with `DeploymentService.build_workflow_data`. A bare `execution_config` makes every run fail.
`tests/unit/orchestration/test_deploy_to_run_contract.py` guards this.

## 5. Adding a node type

1. Add a Pydantic model to the union in `workflow/schemas/trigger.py`, `action.py` or
   `condition_nodes.py`.
2. Describe it in `model_config` with `json_schema_extra`: `category`, `icon`, `outputs`. Fields can
   set a `widget`, such as `color` or `password`.
3. Add the behavior to `master_flow.py`. Actions call a `@task` in `orchestration/tasks/`.
4. Add tests. For an action, include one that runs it through the flow.

The editor builds its palette and forms from `GET /api/workflow/catalog`, so it needs no change.
Mark a type `"status": "coming_soon"` to hide it until it works.

If a node needs a new Google scope, add it to `auth/scopes.py`. Connected users are then asked to
reconnect, because Google does not widen an existing grant.

## 6. Local setup

Needs Docker, Python 3.13+ with `uv`, and Node.js 20.19+ or 22.12+.

1. Copy `backend/.env.example` to `backend/.env` and fill it in. See [Deployment.md](Deployment.md).
   Write `CORS_ORIGINS=["http://localhost:5173"]`; the example value does not load (#35).
   `AZURE_*` must be set for the backend to start, but placeholders are fine while AI is paused.
2. Copy `website/.env.example` to `website/.env`. `PUBLIC_API_URL` must be reachable from the browser.
3. Start everything, then migrate:
   ```bash
   docker compose up -d
   docker compose exec backend uv run alembic upgrade head
   ```

| Service | Address |
|---|---|
| Frontend | http://localhost:5173 |
| API and its docs | http://localhost:8000/docs |
| Prefect | http://localhost:4200 |
| PostgreSQL | `localhost:5433` |
| Container logs (Dozzle) | http://localhost:8081 |
| pgAdmin, optional | http://localhost:8888, start with `docker compose --profile tools up -d pgadmin` |

To run the API or frontend outside Docker, stop that container first, then use `uv run uvicorn
main:app --reload` in `backend/` or `npm run dev` in `website/`.

## 7. Checks

```bash
cd backend
uv run pytest tests/unit
uv run pytest tests/integration    # needs PostgreSQL
uv run ruff check . && uv run mypy . && uv run lint-imports

cd ../website
npm run check && npm run lint
```

- Tests must never call Gmail, Google, Slack or Prefect for real. Mock them.
- Integration tests use `TEST_DATABASE_URL` if set. Otherwise they fall back to `localhost` when the
  configured host does not resolve.
- `.pre-commit-config.yaml` runs formatting on commit and type, dependency, layering and security
  checks on push. There is no CI yet.
