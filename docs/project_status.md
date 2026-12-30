# Project Status

> Date: 2026-12-30 · Base: `main` at `15e4908`, plus **uncommitted** fixes in the working tree
> Open work and priorities live in [`whats_left.md`](whats_left.md). Update this file in place.

## Summary

The structure is sound and the feature set is broad, but a code review on 2026-12-30 found that the
main path, create a workflow and run it, was broken. Five bugs are now fixed in the working tree.
Two serious ones are still open: live updates never connect, and Gmail errors can lose mail.

**Nothing has been verified against a live Prefect server since the fixes.** The evidence is
automated tests and scripts that ran the real code with external calls mocked.

## Direction

The LLM behind text-to-workflow is no longer available. That is still the main goal, but it is
paused. The order is now: lock the AI features, fix bugs and security, then improve the visual
editor. Plan: [`plans/ai_feature_lock.md`](plans/ai_feature_lock.md).

## What works, by area

| Area | State | Notes |
|---|---|---|
| Google login, sessions | Built | HttpOnly cookies, rotating hashed refresh tokens, CSRF check |
| Slack connection | Built | Hidden when `SLACK_OAUTH_*` is unset |
| Workflow editor, templates, import/export | Built | Catalog-driven; 5 starter templates, created paused |
| AI workflow generation, smart drafts | **Not working** | The LLM is gone; to be locked behind `AI_ENABLED` (#34) |
| Running workflows | Fixed, needs live check | Every run failed validation before the fix |
| Email trigger | Partly working | Sender filter fixed; mail can still be lost (#25, #28) |
| Schedule trigger | Partly working | Runs on the cron set at creation; later edits are ignored (#27) |
| Webhook trigger | Built | A secret passed as `?secret=` is saved in run data (#30) |
| Google Sheets trigger | Not built | Hidden from the catalog |
| Conditions | Built | Flat ANY/ALL rules, 5 operators |
| Error paths | Fixed | Handlers also ran on success before the fix |
| Branches that join | Partly working | A join runs before its slower parent if path lengths differ (#26) |
| Run history and per-node audit | Built | |
| New local setup | **Broken** | The example `CORS_ORIGINS` value stops the backend from starting (#35) |
| Live updates in the UI | **Broken** | The WebSocket is always rejected (#24) |

## Fixed on 2026-12-30 (uncommitted)

| Bug | Cause | Fix |
|---|---|---|
| Every run failed with `Invalid workflow data.` | The deployment held only `execution_config`; the flow expects a full `WorkflowSchema`. Both sides date from `77285d5` (2026-04-27) | Create and update share `DeploymentService.build_workflow_data` |
| Sender filter was dropped, so any sender matched | Stored as `from_email`, but only the alias `from` was accepted on reload | `populate_by_name` on `EmailReceivedConfig`; new saves store `from` |
| A blank sender could not be saved | The editor sends `""`, which is not a valid email | Blank now means any sender |
| Error handlers ran on success | The success path followed `error_path` edges | Those edges are skipped on success |
| Reusing a workflow name could delete the first one's deployment | Prefect upserts by name, then the failed create rolled back the shared deployment | Deployment names end in a unique ID |

The tests missed the first bug because they mocked the boundary between the API and the flow.
`backend/tests/unit/orchestration/test_deploy_to_run_contract.py` now covers it.

### Needed after deploying these fixes

1. Restart the backend and the Prefect worker.
2. Re-save every existing workflow. Old deployments keep the bad parameters until then.
3. If two workflows share a name, check that both still have a deployment. Recreate any that do not.
4. Run one workflow end to end: manual trigger → `send_email` to yourself.

## Checks

| Check | Result |
|---|---|
| Backend unit tests | 299 passed, 1 skipped, 3 xfailed |
| Backend integration tests | 146 passed (local Postgres) |
| `ruff`, `mypy`, `import-linter` | Clean |
| Frontend `npm run check` | **10 type errors in 4 files** (#33) |
| Frontend tests | None exist |
| CI | None; only local pre-commit and pre-push hooks |

## Next

See the priority table in [`whats_left.md`](whats_left.md#priority).
