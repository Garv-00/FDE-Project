# Integration guide

Three ways in, one way out:

| You want to | Use |
|---|---|
| Send documents from another system | `POST /v1/documents` (multipart `file`) with a bearer token, or the MCP tool `document_ingest` |
| Let an AI agent read cases and evidence | The MCP server (`:8765/mcp`, or stdio with `ASSURANCE_TOKEN`) |
| Have the platform call your system during a workflow | "Add your tool" (below) |
| Keep a CRM in step | The CRM connector (`src/integrations/crm.py`) |

## Tokens

```bash
uv run python -m load_reference token <tenant> <name> <role>     # role: agent | analyst | approver | auditor
```

The plaintext is printed once; only its hash is stored. A token is never a person: tokens can read, ingest and
work cases, but approval, payment release, waivers and reopening always need a signed-in human.

## MCP tools

Version 1 tools (frozen; `tests/snapshots/mcp_tools.json` fails the build if one changes): `intake_*`,
`document_ingest`, `documents_search`, `invoice_*`, `contract_*`, `erp_*`, `vendor_*`, `assurance_evaluate_invoice`,
`reference_status`. Version 0.3 adds: `case_search`, `case_status`, `case_verification`, `form_get`, `case_action`,
`task_list`, `report_get`, `payment_queue`, `assistant_ask`. New behaviour gets a new tool name; existing contracts
do not change.

## Add your tool (customer tools)

An administrator connects a tool server in **Admin → Tools** in five steps: connect (URL, optional secret) → test and
discover tools → choose tools and map case fields to their inputs → choose read or write access → enable on a
workflow step (workflow + state). The same is available over the API (`/v1/connectors…`).

Rules the platform enforces, whatever the tool says about itself:

- The host must be on `CONNECTOR_ALLOWED_HOSTS` (`.env`). No user name or password in the URL.
- Your secret is stored encrypted (`APP_SECRET_KEY`) and sent only as `Authorization: Bearer <secret>` to your host.
- Only fields you map are sent. Shareable fields: `case_id, workflow, state, department, priority, title,
  supplier_id, supplier_name, invoice_number, invoice_date, po_number, total, currency, recommendation`. Bank details
  and tokens are never shareable.
- A tool that is not marked read-only, or any tool when access is "write", waits for a manager or administrator to
  approve each call (and the requester cannot approve their own call).
- Every call has a timeout (1–60 s), is recorded (`connector_call`), and appears in the case history. Three failures in
  five minutes pause the tool. A failing tool never stops the workflow or other cases.
- Results are stored and shown as untrusted data. They are never executed and never used to decide money.

### Writing a tool server (template)

`src/integrations/example_supplier_tool.py` is a complete MCP example (≈50 lines): two read-only tools and one
write tool. Copy it, then:

1. Give every tool typed parameters (they become the input schema the mapping screen shows).
2. Mark tools that only read with `ToolAnnotations(readOnlyHint=True)`; anything else will require approval.
3. Check the bearer secret if you set one.
4. Return JSON-serialisable results under 20 KB.

Run it: `uv run python -m integrations.example_supplier_tool --port 8090` → URL `http://127.0.0.1:8090/mcp`.

A plain HTTP tool works too (kind `http`): `GET {base}/tools` returns
`{"tools": [{"name", "description", "input_schema", "read_only"}]}`, and `POST {base}/tools/{name}` with the mapped
arguments as JSON returns the result.

## CRM connector

`CrmConnector` is two methods (`upsert(entity, id, body)`, `list(entity)`). `StandInCrm` is the working reference
implementation against the local stand-in (`python -m integrations.crm_standin`, token `CRM_STANDIN_TOKEN`). Sync
(`POST /v1/crm/sync`, admin) sends suppliers (accounts), contacts and case activity, never bank details. Only
records whose content hash changed are sent, so a failed sync is simply run again. The product database stays the
source of truth; the CRM receives copies.

## Excel

`GET /v1/excel/{suppliers|contacts}` exports. Text that a spreadsheet would run as a formula is prefixed with `'`.
`POST /v1/excel/{entity}/preview` validates each row and labels it new, same, conflict or invalid; nothing is written.
`POST /v1/imports/{batch_id}/commit` applies new rows and only the conflicts you resolved with "file". Formulas in
uploaded workbooks are never evaluated. Every supplier change is versioned in `supplier_change`.
