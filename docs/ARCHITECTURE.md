# Architecture and data flow

## Shape

```
 Browser UI ──┐                                ┌── worker (event outbox: verify, forms, pre-audit, payment queue, tools)
 HTTP API  ───┼──> Runtime (auth, scope, rate ─┤
 MCP server ──┘     limit, audit, tx) ──> Services ──> Postgres (single source of truth, RLS per tenant)
                                           │            ├─ documents, chunks, invoices, cases, events, approvals, payments
                                           │            └─ hash-chained audit_event and case_event
                                           ├─> Parser plugins (pdf, image, audio, tabular, text) ── local OCR / speech
                                           ├─> Reference data (vendor master, contracts, ERP snapshot, OFAC list)
                                           ├─> Agents (pre-audit, chat) ── optional LLM provider (none | anthropic | local)
                                           └─> Integrations (customer tools over MCP/HTTP, CRM connector)
```

- **One database, one service layer.** API routes, MCP tools and the worker all call the same functions in
  `src/services/` through `Runtime.call`, which checks the caller's scope, rate-limits, opens a tenant transaction
  (`SET LOCAL app.tenant`, so row-level security applies) and writes an audit row even when the call fails.
- **Code decides money.** The checks engine (`src/core/`) uses `Decimal` throughout. Agents read its result; a
  model's text is never used to approve, pay or change an amount.
- **Humans sign off.** Audit approval, payment release, PO approval, waivers and reopening need a signed-in
  person with the right role. Bearer tokens (agents, services, MCP clients) are never human.

## Data flow of one item

1. **Intake** (`services/ingest.py`). Upload, API or MCP. Size/emptiness checks, then the first parser whose `sniff`
   accepts the bytes parses them (permissive text/CSV parsers are tried last). Refusals carry a code and reason.
   The file is stored by sha256; the same file twice returns the existing document (idempotent).
2. **Extract** (`extraction/`). Document type, invoice fields with page, box and confidence per field; fields below
   the confidence floor are not used by checks (hold).
3. **Case** (`services/cases.py`). In the same transaction: a case (`C-` + first 10 hex of the sha256), its class and
   department, and an outbox event `case.entered`.
4. **Workflow steps** (`services/pipeline.py`, run by the worker). Each event is claimed with a lease
   (`FOR UPDATE SKIP LOCKED`), its effects and its "done" mark commit together, retries back off, and an event that
   keeps failing puts the case `on_hold` with the reason. Steps: triage or start → verify → form → pre-audit →
   awaiting human audit → payment queue → awaiting human release.
5. **Verify** (`services/verify.py`). PO, goods received, contract, price, quantity, arithmetic, terms, duplicates,
   sanctions, returns, inventory backorders, authenticity-risk signals. Every finding has the file and page or row it
   came from. The run's inputs are hashed; approvals are bound to that hash.
6. **Human actions** (`cases.act`). The declared workflow lists who may do what in which state, with guards:
   `sod_audit` (the person who worked the case cannot approve it), `sod_release` (the approver cannot release
   payment), `fresh_checks`, `approval_valid`, `form_complete`, `clean`. Optimistic concurrency via `case.version`.
7. **Corrections and reopen.** A correction is a new row (history is never overwritten). It re-runs the checks and
   revokes approvals and queued payments that no longer match.
8. **Everything is recorded.** `case_event` (hash-chained per case history), `audit_event` (hash-chained per tenant),
   notifications, tasks, dashboards and reports all read the same tables.

## Workflows

Declared in `src/workflow/definitions.py` and served at `GET /v1/workflows`:

| Class | Department | Path |
|---|---|---|
| payment_request | accounts payable | received → verifying → (exceptions / disputed / form_review) → pre_audit → awaiting_audit → approved → payment_queued → payment_released |
| return | warehouse / AP | received → verifying → awaiting_goods → (warehouse confirms goods back) → pre_audit → awaiting_audit → approved (credit) |
| purchase_order | procurement | received → verifying → awaiting_approval → approved |
| stuck_stock | warehouse | ticket, 48h SLA |
| error | finance ops | ticket, 72h SLA |
| hazard | safety | ticket, 4h SLA, critical; the person who resolved it cannot also close it |
| other | triage | filed or reclassified by a person |

## Security

- Tenant isolation: forced RLS on every tenant table; the app role is not the owner; a missing tenant setting returns
  no rows (fails closed). Tests prove cross-tenant reads return 404.
- People: scrypt passwords, 5 failures lock 15 min, generic sign-in error, HttpOnly SameSite=Strict session cookie
  whose hash only is stored, CSRF token required on every state change, sessions revoked on role/password change.
- Machines: hashed bearer tokens with scopes; MCP over stdio or HTTP with the same token check.
- Uploads: size limits, archive-bomb checks, encrypted/legacy files refused, no file is executed; documents are
  untrusted text everywhere (UI uses textContent, agents are told content is data).
- Customer tools: host allowlist, no credentials in URLs, secrets encrypted with `APP_SECRET_KEY`, only mapped case
  fields leave (never bank numbers), approval per write call, timeouts and a circuit breaker.
- Headers: CSP `default-src 'self'`, frame-ancestors none, nosniff, no-referrer, no-store.
- Tamper-evident audit: both chains re-verified by `GET /v1/audit/export` and by the restore drill.

## Operations

`/health` (readiness), `/metrics` (Prometheus text), JSON logs with request ids, numbered migrations with checksums
(`scripts/migrations/`, refused if an applied file changes), `scripts/backup.sh` and `scripts/restore_test.sh`.
