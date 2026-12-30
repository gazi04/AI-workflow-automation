# Plan: Google Sheets Trigger

> Status: not started · #3 in [`whats_left.md`](../whats_left.md)

## Today

`new_sheet_row` is in the `Trigger` union but nothing runs it. It once appeared in the editor, and
workflows using it deployed and then never ran. Since 2026-08-24 it is marked `coming_soon`, which
hides it from the editor. The AI prompt does not mention it, and a test checks that.

It stays in the union so that saved or imported workflows that use it still load.

## What it needs

1. **Scope:** add `spreadsheets.readonly` to `auth/scopes.py` and enable the Google Sheets API.
   Connected users will be asked to reconnect.
2. **One poller for all workflows**, registered like `renew_gmail_watches`
   (`scripts/register_renewal.py`). A cron on each workflow's own deployment will not work, because it
   cannot carry the row data.
3. **State:** a position per workflow and spreadsheet, and a key per row to avoid repeats. Copy the
   `processed_messages` pattern: a unique constraint, with the row recorded after the run is
   triggered. This needs a table, a migration and an entry in `core/models.py`.
4. **Triggering:** call `DeploymentService.run` with a trigger context, as
   `core/processors/gmail_history_processor.py` does.
5. **The flow:** handle the row data in `master_flow.py`, next to `original_email` and
   `webhook_payload`.
6. Remove the `coming_soon` mark.

`reply_email`, `label_email` and `smart_draft` need an email, so they will not work with this trigger.
No new package is needed.
