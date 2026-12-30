# History and Decisions

What was built, and the reasons that still matter. Open work is in [whats_left.md](whats_left.md).
This replaces the old status reports, plans and bug write-ups.

## Timeline

| When | What changed |
|---|---|
| 2025 to February 2026 | Google login, Gmail notifications, AI generation, simple linear workflows, first editor |
| March | Run history and logs, integrations page, catalog built from the backend schemas, workflows as graphs with variables and conditions |
| April | Condition editing, AI chat in the editor, the current workflow schema |
| June | Security and Gmail reliability fixes, live events, per-node run records, webhook trigger |
| July | Performance fixes, rate limiting, stale-login cleanup, static analysis fixes |
| August | Workflow import, settings page, node lighting, error paths, templates, Google Docs action |
| September | Slack action and connection, Google login callback cleaned up and tested |
| December | Review found that every run failed; five bugs fixed. AI features paused |

## Decisions

### Workflow engine
- **Graphs replaced linear lists**, because branches need nodes and edges.
- **The catalog comes from the Pydantic schemas**, so a new node type needs no frontend change.
- **Unfinished node types are hidden, not removed.** Removing one from the union would break saved
  workflows that use it.
- **Each level of the graph is submitted together**, so independent branches run in parallel.
- **Deployment names end in a unique ID.** Prefect matches deployments by name, so two workflows with
  the same name used to share one.

### Error paths
- **An extra edge, not a try/catch node.** It reuses how conditions route and adds no node type.
- **A handled failure does not fail the run**, because the user planned for it.
- **Error paths start only after Prefect's retries are used up.**

### Gmail
- **Notifications that arrive during a sync are deferred, not dropped.** The account is marked
  `sync_pending`, and the running sync fetches again before it finishes. Gmail's history is
  cumulative, so one more pass finds everything. A row lock prevents two syncs at once.
- **An expired history position is reset to the newest one.** Gmail keeps about a week of history and
  returns 404 for older positions. Without the reset, syncing stayed stuck. Older mail is not fetched.
- **A message is recorded as processed after its run is triggered.** A failed trigger can then be
  retried. Recording it first would be one query shorter, but could lose mail. **Do not merge the
  check and the insert.**
- **The watch is renewed daily**, because Google ends it after 7 days.

### Login and security
- **Login state lives in the database**, so it expires and works with several API processes.
- **Tokens never appear in a URL.** The login redirect carries a one-time code instead.
- **Tokens are kept in HttpOnly cookies**, refresh tokens are stored as hashes, and Google and Slack
  tokens are encrypted.
- **Another user's workflow returns 404, not 403**, so its existence is not revealed.
- **The Gmail webhook refuses requests if it is not configured**, instead of accepting all of them.

### Google and Slack connections
- **Google Docs uses the `drive.file` scope**, so the app cannot read the user's other documents.
- **Missing scopes are detected.** Google does not widen an existing grant, so without this check
  users would get 403 errors while their account looked healthy.
- **Slack has its own login routes.** The Google callback also signs the user in, so it could not be
  shared. Slack tokens do not refresh, so reconnecting is judged differently.
- **Slack is optional.** Without its settings it is hidden.

### Live updates
- **Events use Postgres `LISTEN/NOTIFY`.** The worker is a separate process and cannot reach the API's
  sockets. This needed no new service and replaced polling for every open tab.

### Templates
- **They are Python constants, checked when the app starts**, so a broken one cannot reach a user.
- **They are created paused**, because they contain placeholder values such as `you@example.com`.

### AI
- **Paused on 2026-12-30** because the LLM is no longer available. It is off by a server setting, not a
  button, because users cannot make it work. [Plan](plans/ai_feature_lock.md).

## Lessons

- **Mocking both sides of a boundary hid the worst bug.** From April to December the API and the flow
  disagreed about the deployment data, while the tests passed.
  `test_deploy_to_run_contract.py` now covers it.
- **The WebSocket tests used a login method that browsers do not use** (#24). Test the way the client
  really connects.
