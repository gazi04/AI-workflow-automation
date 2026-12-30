# Feature: Pause the AI Features

> Status: **Planned**, not implemented · Decided 2026-12-30 · Tracked as #34 in [`whats_left.md`](../whats_left.md)

## Decision

The LLM this project used is no longer available. The AI features will be locked behind one backend
variable, `AI_ENABLED`, off by default. Work continues on stability, security and the visual editor.

Turning text into workflows is still the goal. This is a pause, not a removal. The AI produces the
same `WorkflowSchema` the editor does, so work on the editor and engine carries over.

It is a server setting rather than a button in the UI, because users should not be able to turn on
something that cannot work.

## Today

- Every AI request fails, because the model is gone.
- The backend still refuses to start unless `AZURE_ENDPOINT`, `AZURE_MODEL` and `AZURE_API_KEY` are
  set. Until the lock is built, any placeholder values will do.

## What the lock must cover

| Place | Behavior when AI is off |
|---|---|
| `core/config.py` | `ai_enabled: bool = False`; the three Azure settings become optional |
| `POST /api/ai/interpret`, `GET /api/ai/health` | Return 503 with a clear message |
| `smart_draft` in the node catalog | Hidden, like other unavailable nodes |
| Starter template that uses `smart_draft` | Hidden, and cannot be instantiated |
| `smart_draft` in an existing workflow | Still loads and can be edited; the step fails with "AI is disabled" and does not retry |
| `/dashboard/new` | AI prompt replaced by a short notice; starting from scratch still works |
| Editor | `AIAgentChat` hidden |

The frontend needs to know the state. A small endpoint or a field on the catalog response can
provide it. `smart_draft` must stay in the `Action` union, or saved workflows that use it will not
load.

If `AI_ENABLED=true` but a provider setting is missing, the backend should fail at startup.

## Turning AI back on

1. Choose a provider and replace the client in `ai/services/ai_service.py`. All LLM calls go through
   that file. Replace the `AZURE_*` settings if the provider changes.
2. Fix the examples in `system_prompt` (`core/config.py`). They put `nodes` and `edges` at the top
   level, but `WorkflowSchema` expects them inside `execution_config`.
3. Update the prompt's trigger list. It leaves out `manual` and `webhook`.
4. Fix #29 in [`whats_left.md`](../whats_left.md), so a slow model call does not block other requests.
5. Set `AI_ENABLED=true`, then test one prompt from text to a finished run.

## Tests to add with the lock

- The backend starts with no Azure settings when AI is off.
- Both AI endpoints return 503 when AI is off.
- `smart_draft` and its template are hidden when AI is off and shown when it is on.
- A saved workflow with `smart_draft` still loads, and its run fails with the clear message.
