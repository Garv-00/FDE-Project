# Administrator guide

## Install and start

```bash
./scripts/start.sh          # creates .env with random secrets if missing, builds, starts everything
```

Open http://127.0.0.1:8000. Services (all bound to 127.0.0.1): `postgres`, `init` (one-shot: migrations,
reference data, demo documents, demo users), `api`, `worker`, `mcp`, `crm-standin`, `supplier-tool`.
The first start runs OCR and speech-to-text over the demo set and takes several minutes.

## .env settings

| Setting | Purpose |
|---|---|
| `POSTGRES_PASSWORD`, `APP_DB_PASSWORD` | Database owner and least-privilege app role |
| `APP_SECRET_KEY` | Encrypts customer-tool secrets (Fernet key). Without it, tools with secrets cannot be saved |
| `DEMO_PASSWORD` | Password of the demo users; unset = no demo users are created |
| `CRM_STANDIN_TOKEN` | Token for the local CRM stand-in |
| `COOKIE_SECURE` | `true` when served over HTTPS |
| `LLM_PROVIDER` | `none` (default), `anthropic` (needs `ANTHROPIC_API_KEY`) or `local` (OpenAI-compatible at `LLM_BASE_URL`) |
| `AGENT_MAX_COST_USD`, `AGENT_MAX_STEPS` | Per-run limits for agents |
| `AUDIO_MODEL` | Local speech model (default `base.en`) |
| `CONNECTOR_ALLOWED_HOSTS` | Hosts customer tools may live on |

Keys are read only from `.env`. Nothing in the platform asks for or stores provider keys in the database.

## Users and roles

Admin → Users. Roles:

| Role | Can |
|---|---|
| AP clerk | Work cases (correct, dispute, confirm forms), tickets, reports |
| Auditor | Approve, reject or return cases after pre-audit; audit export |
| Payments | Release or reject queued payments |
| Department staff | Work tickets for their department (warehouse, procurement, safety, finance ops) |
| Manager | Waive soft findings, reopen, approve POs, close tickets, approve tool calls |
| Admin | Users, tools, imports, CRM sync, audit export |

Separation of duties is enforced in code: whoever worked a case cannot approve it; whoever approved it cannot release
payment; whoever resolved a ticket cannot close it; nobody can change their own role. Changing a user's role or
password, or deactivating them, signs them out everywhere. Five wrong passwords lock an account for 15 minutes.

## Backups

```bash
./scripts/backup.sh                       # -> backups/<UTC timestamp>/ (database dump, original files, checksums)
./scripts/restore_test.sh backups/<dir>   # restores into a scratch database, verifies checksums and the audit chain
```

Run the restore drill after every backup you rely on. Backups are never deleted by the scripts.

## Migrations

Numbered SQL files in `scripts/migrations/` are applied once, in order, by `python -m load_reference` (the `init`
service). Each applied file's checksum is recorded; a changed file is refused. Add a new numbered file instead.

## Monitoring

- `GET /health`: database reachable, reference data loaded (no tenant data).
- `GET /metrics`: request counts by status class, outbox events by status, cases by state.
- Logs are JSON on stdout with a request id; every call is also in the audit trail.
- Events marked `dead` put their case on hold with the reason; fix the cause and use the case's **Retry** action.

## Local runs without Docker

`uv run python -m load_reference && uv run python -m load_samples`, then `uv run python -m api.app` and
`uv run python -m worker`. On hosts whose system OpenSSL configuration cannot be loaded by uv's Python (seen on
Fedora 41), export `OPENSSL_CONF=config/openssl-local.cnf` first.
