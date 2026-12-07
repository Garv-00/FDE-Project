# Progress — Invoice, Procurement and Audit Automation Platform (branch `fde-v3`)

Updated 2026-12-03. Nothing is committed: the user chose "no commits" for this build. Undo point:
`backups/2026-12-03-v4/` (database dump, working diff, worktree archive, HEAD).

## Done

| Area | State | Where |
|---|---|---|
| Inputs | PDF (native, scanned, table-heavy), PNG/JPEG/TIFF/WEBP (local OCR), WAV/MP3/OGG/FLAC/M4A (local speech-to-text), CSV, TXT, XLSX. Bad files are refused with a code and a reason (empty, corrupt, encrypted, zip bomb, too large, unsupported). Plugins with a versioned schema (`document/v2`, v1 still readable) | `src/parsers/`, `src/ingest/` |
| Cases | One case per received item: id, hash, class (payment request, return, PO, stuck stock, error, hazard, other), low confidence goes to triage | `src/services/cases.py`, `src/extraction/case_class.py` |
| Workflows | Declared state machines per class, with guards (separation of duties, fresh checks, valid approval, form complete) | `src/workflow/definitions.py` |
| Events | Transactional outbox, idempotency keys, leases, retries with backoff, dead events put the case on hold with a reason | `src/services/events.py`, `src/services/pipeline.py`, `src/worker.py` |
| Verification | PO, goods received, contract, price, quantity, arithmetic, terms, duplicates, sanctions, returns vs received, tamper-risk signals, inventory backorders (PO ordered vs received). Code decides; every finding cites file + page/row | `src/services/verify.py`, `src/core/` |
| Corrections | Never overwrite: corrections are rows; re-verification runs; approvals bound to the checks' input hash are revoked | `cases.act("correct")` |
| Forms | Filled per workflow, each field with source and confidence; uncertain fields flagged | `src/services/forms.py` |
| Agents | Orchestrated pre-audit, chat with citations; provider-agnostic (none / Anthropic / local OpenAI-compatible); step limits, cost limit, traces, resumable runs; the LLM never decides money or signs off | `src/agents/` |
| People | Sessions (HttpOnly, SameSite=Strict, CSRF), scrypt, lockout, 6 roles, admin user management | `src/services/people.py`, `src/services/rbac.py` |
| API | Cases, actions, tasks, payments, notifications, dashboard, reports (+XLSX), audit export, workflows, chat, users, tools, CRM, Excel | `src/api/app.py` |
| MCP | v1 tools frozen by snapshot; v0.3 tools added (case search/status/verification, form, action, tasks, reports, payment queue, assistant). No sign-off tool works for tokens | `src/mcp_server/server.py` |
| Add your tool | Register MCP or HTTP tool, test, discover, map case fields, read/write access, enable on workflow step; host allowlist, encrypted secrets, approval per write call, timeouts, circuit breaker, isolated failures | `src/integrations/connectors.py`, `src/integrations/example_supplier_tool.py` |
| CRM | Supplier records + contacts; connector interface with a working reference connector against a local stand-in; idempotent sync | `src/integrations/crm.py`, `src/integrations/crm_standin.py` |
| Excel | Export (formula-injection safe) and import with preview, validation, per-row conflict resolution, versioned supplier changes | `src/services/excel.py` |
| Ops | `/health`, `/metrics`, JSON logs, migrations with checksums, backup + restore drill, one-command start | `scripts/` |
| Eval | Accuracy per input type and per workflow class, unsafe-approval count | `src/datagen/eval_inputs.py` |
| UI | Role dashboards, work and audit queues, case detail (evidence over the page, form review, checks, history, approvals, pre-audit trace), tasks, payments, notifications, search, reports, workflows help, chat with citations, upload, suppliers/CRM, users with second-admin approvals, tool wizard, import preview | `src/api/static/` |
| Agents (v0.4) | Orchestrator + 4 specialist agents (audit, procurement, payments, knowledge) over one read-only tool registry; default-deny tool policy; A2A endpoints and Agent Cards (official a2a-sdk) and A2A client for external agents; conversations stored per user; streaming Assistant screen; MCP `agent_ask`, `payments_due`, `policy_lookup`. See docs/AGENTS.md | `src/agents/` |
| Knowledge + freshness | Hybrid search (Postgres full-text + pgvector, RRF), embedding providers (none / Ollama / OpenAI-compatible), superseded contracts hidden; scheduler: embeddings, daily OFAC refresh (opt-in), master-data drop folder -> preview for an admin. Keys: docs/KEYS.md | `src/retrieval/`, `src/jobs.py` |
| Security review | 14 findings from an adversarial review: 13 fixed (#4 partly: the tool-host allowlist is still global), #12 (lockout abuse, cookie flag on HTTP) documented | `docs/REPORT.md` |

## Verified
- One-command start (`./scripts/start.sh`): 7 services healthy; end-to-end approve → queue → release on the live stack.
- Accuracy on the held-out multi-format test split: 0 unsafe approvals (details in `docs/REPORT.md`).
- Backup + restore drill passed: `backups/20261203T182743Z/`.

## Known limits
See `docs/REPORT.md` ("Honest report").

## Final test run
`OPENSSL_CONF=config/openssl-local.cnf uv run pytest`: 216 passed, 3 skipped, 0 failed (2026-12-07, after the agents build).
