# User guide

Open http://127.0.0.1:8000, choose your company, and sign in. What you see depends on your role.

## Everyone

- **Home**: your queue in numbers (to approve, to release, overdue, on hold) and what changed recently.
- **Work queue**: every case you may see, most urgent first. Filter by type, state, department, or "mine only".
  Red "Overdue" means the due date has passed.
- **Search** (top bar): finds cases and passages in documents. Every passage shows its file and page.
- **Ask** (top bar): ask a question in plain words ("why is C-… on hold?", "which invoices mention a late fee?").
  Every answer cites its sources; click a citation to open it. The assistant only reads what you may read and cannot
  change anything.
- **Notifications**: assignments, things waiting for you, failures. Click to open the case.
- **Add documents**: drag files in (PDF, photo or scan, Excel, CSV, text, voice note). Each file becomes a case
  within seconds. A refused file says why (for example "password-protected", "programs are never accepted").

## A case

The header shows what the case is, who owns it, its due date and its state in plain words ("Ready for an auditor
to approve, reject or return").

- The **dashed blue box** is the system's recommendation (ready to pay, hold, reject). It informs; a person decides.
- **Human decisions** are shown as signed stamps with the person's name. Buttons you may not use are greyed out
  with the reason ("Only auditors can do this", "You corrected this case, so someone else must approve it").
- **Evidence**: the document page with each extracted field outlined; amber dashed boxes are low confidence. For
  spreadsheets, text and voice notes, each line shows where it came from (cell, row, or time in the recording).
- **Form review**: the company form filled from the document. Amber fields are uncertain: check them against the
  evidence and use **Correct** if wrong. Corrections never erase the original: both are kept, and the checks run again.
- **Checks**: each finding says what is wrong, why, and where (file and page). Soft findings can be waived by a
  manager with a reason; hard findings (a sanctions match or an exact duplicate) cannot.
- **History**: every step, who took it, when and why. It cannot be edited.
- **Agent pre-audit**: the facts the assistant gathered for the auditor, step by step. It never approves.

## By role

- **AP clerk**: work the queue, correct fields, confirm forms, dispute with suppliers, reject what is clearly wrong.
- **Auditor**: open **Audit queue**, review evidence and checks, then Approve, Reject or Return to clerk. You
  cannot approve a case you worked on. If the case changes after your approval, the approval is withdrawn
  automatically and the case comes back to you.
- **Payments**: **Payments** lists audited invoices. Release (after paying in your payment system) or Reject with a
  reason. You cannot release a payment you approved. The platform never moves money and never pays twice.
- **Department staff** (warehouse, procurement, safety, finance ops): **Tasks** shows tickets for your department:
  stuck stock, returned goods to confirm, hazards (4-hour target), errors. Resolve with a note; for hazards a
  second person closes.
- **Manager**: waive soft findings, reopen rejected cases, approve purchase orders, approve tool calls and supplier
  master changes made by others.
- **Admin**: users, connected tools, imports, CRM sync. Granting a sign-off role or resetting someone else's password
  needs a second administrator.

## Reports

**Reports**: cases, exceptions, payments, approvals and ageing, each downloadable as Excel. Auditors and admins can
export the full audit trail; the export re-checks that no history entry was altered.
