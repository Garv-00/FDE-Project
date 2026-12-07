# Supplier paperwork, checked before anyone pays

**The problem.** Invoices, returns, purchase orders and warehouse problems arrive as PDFs, phone photos,
spreadsheets, emails and voice notes. People retype them, chase missing POs, and approve payments they could not
fully check. Errors and fraud slip through; audits are slow.

**What it does.** Every item becomes a case. The platform reads it (including scans, photos and voice, on your own
machine), works out what it is, sends it to the right team with a due date, checks it against purchase orders,
deliveries, contracts and earlier invoices, fills your form, and hands a cited summary to an auditor. Approved
invoices join a payment queue; a person releases each payment.

**Measured on a held-out test set of 176 mixed-format files** (synthetic data based on a public sample company's records):
- 0 unsafe approvals: no invoice that should have been held or rejected was recommended for payment.
- 100 % of expected exception codes found; 92.6 % of payment decisions matched the label, and every miss was a hold.
- Anything the system is unsure about goes to a person, never down a wrong path.

**Controls built in, not bolted on.**
- Code decides money with exact decimals; AI only summarises and answers questions, always with file and page.
- Nobody approves their own work; the approver cannot release the payment; the same invoice cannot be paid twice.
- Changing supplier bank details, or granting sign-off rights, needs a second person.
- Every change is kept; history is hash-chained and re-verified on export.
- Each company's data is isolated in the database itself.

**Fits your stack.** HTTP API, an MCP server for AI agents, an "Add your tool" screen to plug in your own systems
with approval for anything that writes, a CRM connector, and Excel import/export with preview.

**Runs where you are.** One command on a single machine; no data leaves it unless you connect a tool.
