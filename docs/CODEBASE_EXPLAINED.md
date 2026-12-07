# The codebase in plain language

Think of the platform as a careful office with one filing cabinet.

**The filing cabinet** is the Postgres database. Every document, case, check, correction, approval, payment, task
and message lives there and nowhere else. Each company (tenant) has its own drawer: the database itself refuses to
show one company's papers to another.

**The front desk** has three windows that all lead to the same clerks: the web pages (`src/api/static/`), the HTTP
API (`src/api/app.py`) and the AI-agent window, MCP (`src/mcp_server/`). Whoever comes to a window must show who
they are; the desk checks what they may do, writes it in the logbook, and only then passes the request on
(`src/services/runtime.py`).

**The clerks** are the services in `src/services/`. There is one clerk per job:
- `ingest.py` receives a file, checks it is safe, stores it and opens a case.
- `cases.py` keeps each case moving: it knows the rules for who may do what, and when.
- `verify.py` runs the checks against purchase orders, deliveries, contracts, prices and earlier invoices.
- `forms.py` fills the company forms and marks the fields it is unsure about.
- `people.py` signs people in and out; `rbac.py` says what each role may do.
- `work.py` answers "what's on my desk?": queues, dashboards, reports and the audit export.
- `excel.py` reads and writes spreadsheets; `events.py` is the in-tray for work to do next.

**The readers** in `src/parsers/` turn any file into text with a location: PDFs, scans and photos (read with OCR on
this computer), voice notes (transcribed on this computer), spreadsheets, CSV and text. A new kind of file is one
new reader plugged in; nothing else changes.

**The rule book** is `src/workflow/definitions.py`. For each kind of case (payment request, return, purchase order,
stuck stock, error, hazard, other) it lists the steps, who may take each step and the conditions, for example
"the person who prepared this cannot approve it". The code follows the book; it cannot skip a page.

**The calculator** is `src/core/`. It decides whether an invoice is ready to pay, should be held, or rejected, using
exact decimal arithmetic. Only it decides; no AI does.

**The assistants** in `src/agents/` write the pre-audit summary and answer questions with references. They can
only read, must cite their sources, and are stopped if they go over their step or cost limit. Without an AI
provider configured they still work, giving factual summaries built from the records.

**The outside connections** in `src/integrations/` let a customer plug in their own tools and copy records to a CRM,
under strict rules: only approved addresses, only the fields you allow, approval before anything is changed, and a
failing tool never stops the office.

**The night porter** is `src/worker.py`: it picks up queued work (checks, forms, pre-audits, payment queueing)
and does it, one item at a time, so that nothing is done twice and nothing is lost if the power goes.

**The logbooks** are two chains of entries where each entry includes a fingerprint of the one before
(`audit_event`, `case_event`). Changing an old entry breaks the chain, and the audit export shows where.

**The tests** in `tests/` play the part of auditors: they try to approve their own work, read another company's
papers, pay twice, slip in a forged file, and check the office refuses every time.
