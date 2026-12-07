# Demo script (about 15 minutes)

Setup: `./scripts/start.sh`, wait for `init` to finish, open http://127.0.0.1:8000, company `wwi`. The demo
password is `DEMO_PASSWORD` in `.env`. Use a private window per user to show separation of duties side by side.

1. **Intake, any format (2 min).** Sign in as `clerk`. Add documents: drop a PDF invoice, a phone photo of an invoice
   (`data/generated/wwi/inputs/*.jpg`), an Excel PO (`*.xlsx`) and a voice note (`*.wav`). Each becomes a case with
   type, department and due date. Drop `tool.exe`: refused, with the reason.
2. **Evidence (2 min).** Open the Excel case: every line shows its cell (Sheet!B3). Open the voice note: lines with
   times. Open a PDF invoice: fields outlined on the page; amber = low confidence.
3. **Checks and holds (2 min).** Work queue → filter "Exceptions". Open a bank-details-changed invoice: the finding
   says what changed and where. Open an exact duplicate (or a sanctions match): hard finding, recommendation reject, cannot be waived.
4. **Correction re-runs checks (2 min).** On a held invoice with a misread field, Correct it with a reason. History
   shows both values; checks run again; the case moves on.
5. **Separation of duties (3 min).** As `clerk`, the Approve button is grey: "Only auditors…". Sign in as `auditor`,
   Audit queue → a "Ready to pay" case → Approve. Sign in as `payments` → Payments → Release. Show that the auditor
   cannot release, and that a correction after approval withdraws the approval.
6. **Tickets (1 min).** Sign in as `safety`: a hazard ticket with a 4-hour target. Resolve it; show that the same
   person cannot close it.
7. **Assistant (1 min).** Ask "why is C-… on hold?" — answer with numbered citations to the finding and page.
8. **Add your tool (2 min).** Sign in as `admin` → Tools → Add: URL `http://supplier-tool:8090/mcp` (Docker) or
   `http://127.0.0.1:8090/mcp` (local). Test → 3 tools discovered → allow `supplier_rating`, map
   `supplier_name` → enable on payment_request / pre_audit. Request `create_followup` on a case: it waits for a
   manager's approval.
9. **Four eyes on master data (1 min).** Import a supplier sheet with a changed bank number: it waits for a second
   person (manager) before it applies.
10. **Audit (1 min).** As `auditor`, Reports → Export audit trail: both hash chains verified.
