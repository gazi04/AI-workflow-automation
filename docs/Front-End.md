# Frontend

SvelteKit 5 (Svelte 5 runes), `@xyflow/svelte` for the canvas, shadcn-svelte for UI components.
All API calls run in the browser and go through `src/lib/api/client.ts`.

## Routes

| Route | Purpose |
|---|---|
| `/` | Redirects to `/dashboard` |
| `/login` | Google sign-in |
| `/auth/success` | Exchanges the one-time login code for cookies |
| `/dashboard` | Workflow list: run, pause, delete, import, starter templates |
| `/dashboard/new` | Start a workflow from an AI prompt or from scratch |
| `/dashboard/edit/[id]` | Visual editor; `new` is an unsaved draft |
| `/dashboard/history` | Runs across all workflows |
| `/dashboard/agent/[id]/history` | Runs of one workflow, with logs and node results |
| `/dashboard/integrations` | Connect Google and Slack |
| `/dashboard/settings` | User settings |

## Main API calls

| Feature | Endpoint |
|---|---|
| AI generation (paused) | `POST /api/ai/interpret` |
| Node catalog | `GET /api/workflow/catalog` |
| List, create, update | `GET /api/workflow/get_workflows`, `POST /api/workflow/create`, `PATCH /api/workflow/update-config` |
| Run, pause, delete | `POST /api/workflow/run`, `PATCH /api/workflow/toggle`, `DELETE /api/workflow/delete` |
| Templates | `GET /api/workflow/templates`, `POST /api/workflow/templates/{id}/instantiate` |
| Import, export | `POST /api/workflow/import`, `GET /api/workflow/{id}/export` |
| History | `GET /api/workflow/histories`, `GET /api/workflow/{id}/history` |
| Run details | `GET /api/workflow/runs/{run_id}/audit`, `GET /api/workflow/runs/{run_id}/logs` |
| Connections | `GET /api/connection/status`, `GET /api/auth/connect/{google,slack}` |
| Gmail watch | `GET /api/webhooks/listen-to-gmail` |
| Settings | `GET` and `PATCH /api/user/settings` |

## Session

- Tokens live in HttpOnly cookies. JavaScript never sees them.
- Mutating requests copy the `csrf_token` cookie into an `X-CSRF-Token` header.
- On a 401, `client.ts` refreshes once and retries. If that fails, it logs out to `/login`.

## Known issues

- AI prompts fail because the LLM is no longer available. They will be locked (`whats_left.md` #34).
- Live updates do not work: the WebSocket is always rejected (`whats_left.md` #24).
- `npm run check` reports 10 type errors (`whats_left.md` #33).
- There are no frontend tests (`whats_left.md` #16).

## Planned earlier, never built

A `/review` queue for approving AI drafts, a persona page for the AI voice, and `GET /api/status`.
Smart drafts are saved as Gmail drafts instead.
