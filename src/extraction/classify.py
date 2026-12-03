"""Document-type classifier (PLAN.md §5.2 intake.classify_document, M4). Rules over the document's own content
first (title, CSV header), then the e-mail it came in. The content wins: a credit note sent with the subject
"Invoice" is a credit note. Returns the signals used, so a reviewer can see why."""

import re

from extraction.layout import Segment

TYPES = ("invoice", "credit_note", "statement", "payment_reminder", "quote", "bank_change_request", "junk", "other")
TITLES = [(r"invoice|tax invoice", "invoice"), (r"credit note|credit memo", "credit_note"),
          (r"quot(e|ation)", "quote"), (r"statement( of account)?", "statement")]
BODY = [(r"bank (details|account)[^.]{0,40}(changed|updated)|updated bank details|new bank (details|account)", "bank_change_request"),
        (r"\boverdue\b|remains unpaid|payment reminder|past due", "payment_reminder"),
        (r"automatic reply|out of (the )?office|webinar|newsletter|unsubscribe|survey|top stories", "junk")]


def classify(segs: list[Segment], mime: str | None, subject: str = "", body: str = "") -> dict:
    head = segs[0].text.lower() if segs and mime == "text/csv" else ""
    if "invoice_number" in head and "line_no" in head:
        return _out("invoice", 0.99, "csv header has invoice_number + line_no")
    if "statement_date" in head:
        return _out("statement", 0.99, "csv header has statement_date")
    # Title: a short line on page 1 that is just the document type (e.g. "INVOICE", "CREDIT NOTE").
    for s in (s for s in segs if s.page == 1 and len(s.text) <= 30):
        for pat, t in TITLES:
            if re.fullmatch(pat, s.text.strip(" :"), re.I):
                return _out(t, round(0.95 * s.conf, 3), f"title '{s.text}' on page 1")
    text = " ".join(s.text for s in segs)
    if segs and re.search(r"\binvoice\b", text, re.I) and re.search(r"\btotal\b", text, re.I):
        return _out("invoice", 0.6, "mentions 'invoice' and 'total' (no title)")
    email = f"{subject}\n{body}"
    for pat, t in BODY:
        if (m := re.search(pat, email, re.I)):
            return _out(t, 0.9, f"e-mail says '{m.group(0)}'")
    return _out("other", 0.5, "no document-type signal")


def _out(t, conf, signal):
    return {"doc_type": t, "confidence": conf, "signals": [signal]}
