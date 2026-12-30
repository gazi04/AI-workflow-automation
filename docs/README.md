# Documentation

| Doc | Read it for |
|---|---|
| [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md) | Architecture, code layout, workflow schema, engine, local setup |
| [Database.md](Database.md) | Tables and what each column holds |
| [Front-End.md](Front-End.md) | Routes, API calls, session handling |
| [Deployment.md](Deployment.md) | Google and Slack setup, settings, production checklist |
| [project_status.md](project_status.md) | What works today and what was last checked |
| [whats_left.md](whats_left.md) | Open work, with priorities |
| [HISTORY.md](HISTORY.md) | What was built when, and why it was built that way |

## Plans for work not started

| Plan | Tracked as |
|---|---|
| [Lock the AI features](plans/ai_feature_lock.md) | #34 |
| [Nested conditions](plans/nested_conditions.md) | #5 |
| [Workflow versioning](plans/workflow_versioning.md) | #6 |
| [Google Sheets trigger](plans/sheets_trigger.md) | #3 |

## Keeping this folder small

- Open work goes in `whats_left.md`. Remove an item once it is done.
- A plan lives in `plans/` until it ships. Then move its lasting decisions to `HISTORY.md` and delete it.
- Update `project_status.md` in place instead of adding a new report.
