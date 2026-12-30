# Setup and Deployment

For running the project locally, start with [DEVELOPER_GUIDE.md](DEVELOPER_GUIDE.md#6-local-setup).
This page covers the outside services, the settings, and what production needs.

**Not ready for production yet.** Fix the security and mail-loss items in
[whats_left.md](whats_left.md) first.

## 1. Google Cloud

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/).
2. In **APIs & Services > Library**, enable the **Gmail API**, the **Google Docs API** and the
   **Cloud Pub/Sub API**.
3. In **OAuth consent screen**, choose **External**, fill in the app details, and add these scopes
   (the list in `backend/auth/scopes.py`):
   - `gmail.readonly`, `gmail.send`, `gmail.compose`, `gmail.modify`
   - `drive.file`
   - `userinfo.profile`, `userinfo.email`, `openid`
4. Add your account as a test user. Google limits logins until it verifies the app.
5. In **Credentials**, choose **Create credentials > OAuth client ID > Web application**.

   ![The Create credentials button](images/gcp-credentials-page.png)

6. Add the redirect URI: `http://localhost:8000/api/auth/callback/google`, or the same path on your
   API domain.
7. Copy the client ID and secret into `backend/.env`. The secret is shown only once.

   ![The client ID and secret](images/download-gcp-credentials.png)

## 2. Gmail notifications

1. In **Pub/Sub > Topics**, create a topic. Put its full name, `projects/<project>/topics/<topic>`,
   in `GOOGLE_CLOUD_EMAIL_TOPIC`.
2. Give `gmail-api-push@system.gserviceaccount.com` the **Pub/Sub Publisher** role on the topic.
3. Google needs a public HTTPS address. Locally, use a tunnel such as `ngrok http 8000`.
4. Create a **Push** subscription with the endpoint `https://<api-domain>/api/webhooks/gmail`. Turn on
   authentication and choose a service account.
5. Set `GOOGLE_PUBSUB_AUDIENCE` to the subscription's audience. This is the endpoint URL unless you
   changed it.

If the audience is missing, the webhook answers 503 and email triggers stop. Set
`REQUIRE_PUBSUB_OIDC=false` for local development only: with no audience set, it makes the webhook
accept unverified requests.

Google stops sending notifications after 7 days unless the watch is renewed. A daily Prefect
deployment does this. The API registers it at startup.

## 3. Slack (optional)

1. Create an app at <https://api.slack.com/apps> and add the bot scope `chat:write`.
2. Register the redirect URL `<api>/api/auth/callback/slack`.
3. Set `SLACK_OAUTH_CLIENT_ID`, `SLACK_OAUTH_CLIENT_SECRET` and `SLACK_OAUTH_REDIRECT_URI`.

Without these, Slack is hidden and the API still starts.

## 4. Settings

`backend/.env.example` lists the backend settings. These need care:

| Setting | Note |
|---|---|
| `DATABASE_URL` | Must start with `postgresql+asyncpg://`. Use host `postgres` inside Docker |
| `JWT_SECRET_KEY` | `python -c "import secrets; print(secrets.token_hex(32))"` |
| `TOKEN_ENCRYPTION_KEY` | A Fernet key; the command is in `.env.example`. If it is lost, users must reconnect their accounts |
| `AZURE_*` | Required to start. Use placeholders while AI is paused |
| `CORS_ORIGINS` | Must be a JSON list, such as `["https://app.example.com"]`. The example value does not load (#35) |
| `PREFECT_API_URL` | Set by Docker Compose; set it yourself outside Docker |
| `PUBLIC_API_URL` | In `website/.env`; the API address as seen from the browser |

## 5. Production checklist

The Compose file is for development: it reloads code, mounts the source and uses default passwords.
The frontend image only has a development target. Production needs its own setup.

- [ ] HTTPS for the frontend and the API
- [ ] `FRONTEND_URL`, `CORS_ORIGINS`, `PUBLIC_API_URL` and both OAuth redirect URLs use real domains
- [ ] `COOKIE_SECURE=true`, plus `COOKIE_SAMESITE=none` if the frontend and API are on different sites
- [ ] `REQUIRE_PUBSUB_OIDC=true` and `GOOGLE_PUBSUB_AUDIENCE` set
- [ ] `ENABLE_API_DOCS=false`
- [ ] New database passwords; PostgreSQL, Prefect, pgAdmin and Dozzle not public
- [ ] Secrets kept in a secret manager, and never committed
- [ ] A production build of the frontend with a chosen SvelteKit adapter
- [ ] Migrations run: `uv run alembic upgrade head`
- [ ] The Prefect worker running on `my-process-pool`
- [ ] Database backups, and a safe copy of `TOKEN_ENCRYPTION_KEY`
- [ ] Google app verification done
- [ ] One workflow tested end to end

## 6. Troubleshooting

| Problem | Check |
|---|---|
| OAuth redirect mismatch | `GOOGLE_OAUTH_REDIRECT_URI` matches the Google Console exactly |
| Gmail webhook returns 503 | `GOOGLE_PUBSUB_AUDIENCE` is set |
| Gmail webhook returns 401 | The subscription sends a token, and its audience matches |
| No email triggers | The topic has the publisher role, the watch is active, the workflow is active |
| "Action Required" on an integration | Reconnect the account; it lacks a scope or its token was revoked |
| Runs stay pending | The Prefect worker is running on `my-process-pool` |
| Runs fail with `Invalid workflow data.` | Open the workflow and save it again |
| CORS errors | `CORS_ORIGINS` includes the frontend address |

Logs: `docker compose logs -f backend prefect-worker`.
