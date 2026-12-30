# What's Left

> Updated 2026-12-30. Open work only. Finished items and past decisions are in
> [HISTORY.md](HISTORY.md). Numbers are never reused, so gaps are closed items.

"Reproduced" means the real code was run with external calls mocked. "From reading" means it has not
been reproduced yet.

## Priority

| Rank | Item | Why |
|---|---|---|
| 1 | Lock the AI features (#34) and fix `.env.example` (#35) | AI fails for everyone; a new setup cannot start |
| 2 | WebSocket login (#24) | Small fix; all live updates depend on it |
| 3 | Lost mail (#25, #28) | Emails are skipped silently |
| 4 | Secrets in logs and run data (#30) | Small fix; login tokens are logged in plaintext |
| 5 | CI (#15), after the frontend type errors (#33) | Everything else regresses without a gate |
| 6 | Cron edits (#27) and joins (#26) | Workflows run at the wrong time or fail |
| 7 | Remaining security (#31, #32) | Needed before real users |
| 8 | Real task queue (#9) | A restart drops Gmail syncs in progress |
| 9 | Nested conditions (#5), then versioning (#6) | Plans are ready |
| Paused | AI provider and its blocking call (#29) | Waits for a new LLM |

## Bugs

### 24. Live updates never connect: High (reproduced)
The browser relies on the HttpOnly `access_token` cookie, but `websocket_endpoint` in
`workflow_router.py` only reads `?token=`. Every socket closes with 1008 and retries every 5 seconds.
Toasts, node lighting and failure replay do not work. Tests pass because they send `?token=`. When
accepting the cookie, also check the `Origin` header.

### 25. Gmail errors lose mail: High (reproduced)
`_process_single_message` in `gmail_history_processor.py` logs and swallows every non-404 error. After
a 503 or 429 the sync position still moves on, so that message is never retried. Temporary errors
should hold the position back, as `_trigger_failed` does. A permanently bad message must not block the
mailbox forever.

### 26. Joins run before their slower parent: Medium (reproduced)
`master_flow.py` runs a node when its *first* parent finishes. If branches differ in length, the join
runs early and `{{slow_node.x}}` fails. A node should wait until every parent has finished or been
skipped.

### 27. Editing a cron does not change the schedule: High (from reading)
`DeploymentService.update_workflow_config` updates only the parameters. The Prefect schedule stays as
created. This also affects templates, whose cron is meant to be edited.

### 28. The Gmail position is reset outside a sync: High (from reading)
`/webhooks/listen-to-gmail` (called on every dashboard load), Google login and the daily watch renewal
all overwrite `last_synced_history_id`. Mail not yet synced is skipped. Set it only when it is `None`.

### 29. `/ai/interpret` blocks the server: Medium, paused with AI (from reading)
The handler is `async` but calls the synchronous Azure client. Use `asyncio.to_thread` or a plain
`def` handler.

### 33. Frontend type-check fails: Low
`npm run check` reports 10 errors in 4 files: `FlowCanvas.svelte`, `dashboard/+layout.svelte`,
`dashboard/agent/[id]/history/+page.svelte` and `dashboard/edit/[id]/+page.svelte`.

### 35. `.env.example` stops the backend from starting: High (reproduced)
`CORS_ORIGINS=http://localhost:5173` fails to parse, because `cors_origins` is a list and needs JSON.
The comment in `core/config.py` says a comma-separated list works; it does not. Either accept that form
or change the example to `["http://localhost:5173"]`.

## Security

### 30. Secrets reach logs and storage: High (from reading)
- `echo=True` in `core/database.py` logs SQL with its values, including the plaintext tokens in
  `auth_codes`.
- The webhook trigger strips secret headers but keeps `?secret=`, which is saved in
  `workflow_runs.trigger_data`.

### 31. The Pub/Sub check does not verify the sender: Medium (from reading)
`_verify_pubsub_token` checks the signature and audience, but not which service account sent the
request. Check the `email` and `email_verified` claims. The call also blocks the event loop.

### 32. OAuth `state` is not tied to a browser: Medium (from reading)
One browser can finish a login or Slack connection that another started. Bind `state` to a cookie.

## Features

### 34. Lock the AI features: High
Put them behind `AI_ENABLED`, off by default. [Plan](plans/ai_feature_lock.md).

### 3. Google Sheets trigger: about a week
Hidden until it works. [Plan](plans/sheets_trigger.md).

### 5. Nested conditions and more operators: 4 to 5 days
[Plan](plans/nested_conditions.md).

### 6. Workflow versioning: 1 to 2 days without rollback
[Plan](plans/workflow_versioning.md).

### 7. Wait nodes: 2 weeks or more
Pause a run, save its state, and resume on an outside event, such as a reply to an email.

## Engineering

### 8. Give the trigger context a schema: about a day
It is an informal, double-nested dictionary; see the todo in `master_flow.py`. Make it a Pydantic model.

### 9. Use a real task queue: 3 to 4 days
Gmail syncs and webhook triggers run as FastAPI `BackgroundTasks`, so a restart drops them and nothing
retries. The cheapest fix is to hand the work to Prefect instead of adding Celery or Redis.

### 10. Store live events: 1 to 2 days
Only failures are saved and replayed. If nobody is connected, `node_started` and `node_completed` are
lost. Do #24 first.

### 12. Narrow the broad `except Exception` handlers: about a day
There are 18 in `workflow_router.py` alone. They turn specific errors into generic 500s.

### 13. Remove duplicate reply code: about an hour
Reply headers are built twice in `orchestration/tasks/gmail_tasks.py`.

### 14. Remaining todos: about 2 hours
Exception handling in `user_service.py` and `auth_service.py`, a provider enum, and old security notes
in `auth_service.py` that need checking against the current cookie login.

### 15. CI: about a day
Run ruff, mypy, import-linter, both test suites with PostgreSQL, and the frontend checks.

### 16. Frontend tests: 3 to 4 days
There are none. Start with the `workflowStore` run status and the 401 retry in `client.ts`.

### 18. Slow start: about an hour
`main.py` imports Prefect through `scripts.register_renewal`, adding about 4.6 seconds (measured in
August). Import it when needed.

### 20. Small leftovers
- Confirm the login-data cleanup deployment exists in each environment.
- The ruff `I` and `UP` rules are off; turning them on touches about 1,000 places.

### 36. Keep types in variables: Low
`resolve_variables` turns every value into text. A field that is only `{{node.field}}` could keep its
number, boolean or object. Check existing callers first.

## Ideas, not scheduled

- **Editor:** save incomplete drafts without deploying; a test run with sample data
- **Templates:** a page to browse them, a preview, and user-made templates
- **Error handling:** retry settings per node, one handler for a whole workflow, retry from a failed
  node
- **Slack:** a channel picker, message formatting, Slack triggers
- **Google Docs:** append to a document, choose a folder
- **Gmail:** archive and forward actions, decoding by the email's declared charset, catching up after
  more than a week offline
- **Conditions:** more than two outputs
- **History:** show what each `{{variable}}` resolved to
- **AI, once it is back:** a queue to approve drafts, a voice or persona setting, voice input
- **Code structure:** reduce the import cycles between domains such as `auth`, `core` and `gmail`
