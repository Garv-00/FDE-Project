# Honest report — platform build (branch `fde-v3`, 2026-12-03)

## What works, verified

Run end to end on the Docker stack started with `./scripts/start.sh` (all 7 services healthy), signed in as real
users through the HTTP API:
auditor approves → the worker queues the payment (5175.00) → the auditor is refused release (403) → payments releases →
CRM sync sends 335 records to the local stand-in → a customer MCP tool is discovered over the Docker network (3 tools)
→ the assistant answers with citations → the audit export re-verifies both hash chains.

Every input type is ingested in the demo load (PDF native/scanned/table, PNG, JPEG, WAV, MP3, OGG, CSV, TXT, XLSX);
bad files are refused with a reason (empty, corrupt, encrypted, zip bomb, too large, unsupported, programs).

Tests: see the last line of PROGRESS.md for the final full-suite count. The new suites cover sessions/CSRF/lockout,
role screens, tenant isolation, separation of duties over HTTP and for agents, optimistic concurrency, the tool
wizard rules (allowlist, approval per write call, timeout isolation), Excel conflicts and formula safety, four-eyes
master-data and user changes, write-once approvals in the database, loader re-runs keeping privileges, and a
concurrency test on the audit chain. The original regression gate (decisions on 119 native + 50 scanned PDFs,
0 unsafe approvals) still passes inside the suite.

## Accuracy (multi-format input set, held-out test split, 176 files; dev split 78 files)

Measured with `python -m datagen.eval_inputs` on a database built from scratch. "Unsafe approval" = a file
labelled hold/reject that the code recommended ready_to_pay.

| | Test | Dev |
|---|---|---|
| Unsafe approvals | **0** | **0** |
| Payment-request decisions correct | 92.6 % | 100 % |
| Exception-code recall | 100 % | 100 % |
| Tamper-risk recall (4 labelled files in total) | 100 % | 100 % |

Class accuracy by workflow (test): payment request 100 %, return 100 %, other 100 %, error 86.7 %, stuck stock 78.6 %,
hazard 80.0 %, purchase order 61.9 %.
By input type (test, class accuracy): CSV 100 %, XLSX 100 %, JPEG 100 %, PNG 90 %, PDF native 94.4 %, PDF scanned
90.9 %, TXT 87.5 %, WAV 60 %, OGG 66.7 %, MP3 75 %.

Every misclassified file went to **triage** for a person, not into a wrong automatic path. Decision misses are
all holds where the label expected ready_to_pay (safe direction): two are the tampered PDFs (the product holds
files with editing signals; the labels did not count that as a hold) and two are text invoices held as missing data (the one inspected has a
pipe-separated line table that is not parsed). Refusal-code differences: a NUL-byte text file is
refused as UNSUPPORTED_FORMAT (label: CORRUPT, which the label notes as equally defensible); an oversized PDF is
refused as CORRUPT where the label says TOO_LARGE; a decompression-bomb PNG as TOO_LARGE where the label says
UNSAFE_ARCHIVE. The files are still refused; only the reason code differs.

Weakest areas: purchase-order and stuck-stock messages, and voice notes (speech-to-text of synthetic voices
loses words such as "invoice" → "in voice"). These fall to triage.

## Security review

An independent adversarial review found 14 issues (0 critical, 1 high). Fixed:
1. (high) one admin could change supplier bank details or onboard suppliers by import → now pending until a different
   manager/admin approves;
2. waiving MISSING_DATA could let a payment through with placeholder values → not waivable; payments are never queued
   with a missing total, number, currency or supplier;
3. one admin could mint auditor/payments accounts or reset their passwords → needs a second admin;
4. customer-tool hosts are re-checked before every call, resolved addresses in link-local/metadata ranges are refused,
   query strings dropped;
5. `/metrics` no longer uses the owner database connection or exposes cross-tenant counts;
6. reopen/reject/goods-confirmed now count as working a case for separation of duties;
7. sign-off and override permissions refuse non-humans in code, whatever a token's scopes say;
8. an approved tool call must send exactly what was approved;
9. bank numbers masked in exports for non-admins and in case detail; money no longer exported as float;
10. import ids validated and CRM paths encoded (no `../`);
11. chat answers claiming approval are discarded; rejected pre-audit drafts are not stored;
13. approvals and payments are write-once in the database (triggers);
14. the audit export recomputes every hash and checks the chain is linear.

Found while testing, also fixed: re-running the loader (every container start) revoked the app role's privileges on
migrated tables; the audit/case-event chains could fork under concurrent writes (tip now kept under lock,
migration 0004). **The dev database keeps one historical fork** (audit row 5399, before the fix): the export
reports it truthfully (0 altered rows, 0 missing links, 1 fork) — history is not rewritten.

Not fixed, known limits:
- Five wrong passwords lock an account for 15 minutes, so someone can keep a user locked out (no CAPTCHA/backoff).
- `COOKIE_SECURE` defaults to false because the product runs on plain-HTTP localhost; set it true behind HTTPS.
- The customer-tool host allowlist is global, not per tenant; loopback is allowed by default for the demo tool.

## Not done / blockers

- **No LLM key** in `.env`, so `LLM_PROVIDER=none`: pre-audit and chat run in their deterministic, cited mode. The
  Anthropic and local providers are implemented and unit-checked but not exercised against a live model.
- Inventory check uses PO ordered vs received (the ERP snapshot has no stock-on-hand table).
- Payment release and reject in the browser were exercised through the API, not clicked in the UI.
- The UI was reviewed with headless-Chrome screenshots at 1440 px and 390 px; no assistive-technology audit.
- The knowledge-graph auto-update refuses to run with uncommitted changes; left as is (no commits for this build).
- On this Fedora host uv's Python cannot load the system OpenSSL config; local runs and tests need
  `OPENSSL_CONF=config/openssl-local.cnf` (Docker is unaffected).
- One junk case (C-2B9B858F59, a `.exe` accepted before the fix) remains in the dev data; data is never deleted.

## Undo

Nothing is committed. Before this build: `backups/2026-12-03-v4/` (database dump, `working.diff`, worktree archive,
HEAD). Latest backup with a passing restore drill: `backups/20261203T182743Z/`.
