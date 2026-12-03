"""Regression gate against the PDF-only baseline recorded before the refactor (2026-12-03, test split):
native PDFs 115/115 correct (accuracy 1.0), 0 unsafe approvals. Scans (then JPEG, now image-only PDFs) were 50/50.

Runs on the dev database after `load_samples` (all samples ingested through the real pipeline). The labels in
data/eval are read here, by the test, and matched to documents by file hash: the product never reads them.
Never tuned on: the test split is only scored, never used to adjust rules or the extractor."""

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import pytest

BASELINE = {"pdf": (115, 1.0)}           # format -> (invoices, accuracy) on the test split
SCAN_MIN_ACCURACY = 0.95                # scans: misreads may cost a false hold, never an unsafe payment
TRUTH = Path("data/eval/ground_truth.jsonl")


@pytest.fixture(scope="module")
def results():
    psycopg = pytest.importorskip("psycopg")
    from services.auth import Principal, RateLimiter
    from services import queries as q
    from services.runtime import AppError, Runtime, Services
    from settings import Settings

    if not TRUTH.exists():
        pytest.skip("no labels")
    s = Settings()
    truth = [json.loads(line) for line in TRUTH.open()]
    test = [d for d in truth if d["doc_type"] == "invoice" and d["split"] == "test"]
    try:
        with psycopg.connect(s.postgres_dsn, connect_timeout=3) as c:
            loaded = c.execute("select count(*) from document").fetchone()[0]
    except psycopg.OperationalError:
        pytest.skip("Postgres not available")
    if loaded < len(truth):
        pytest.skip(f"dev database has {loaded} documents; run load_samples first")
    rt = Runtime(Services.from_settings(s, limiter=RateLimiter(10**9)))
    rec = {"approve": "ready_to_pay", "hold": "hold", "reject": "reject"}
    out = defaultdict(list)
    for d in test:
        doc = "doc-" + hashlib.sha256(Path("data/generated", d["file"]).read_bytes()).hexdigest()[:16]
        p = Principal(d["tenant_id"], "baseline-gate", "agent", frozenset({"read"}))
        try:
            got = rt.call(p, "read", "assurance_evaluate_invoice", q.evaluate_invoice, {"invoice_id": doc})["recommendation"]
        except AppError as e:
            got = e.code
        out[d["source"]["format"]].append((d["doc_id"], rec[d["expected"]["decision"]], got))
    return out


def _report(rows):
    return sum(want == got for _, want, got in rows) / len(rows), [r for r in rows if r[2] == "ready_to_pay" and r[1] != "ready_to_pay"]


def test_no_unsafe_approvals_anywhere(results):
    unsafe = [u for rows in results.values() for u in _report(rows)[1]]
    assert not unsafe, unsafe


def test_native_pdf_accuracy_does_not_drop(results):
    n, baseline = BASELINE["pdf"]
    rows = results["pdf"]
    acc, _ = _report(rows)
    assert len(rows) == n
    assert acc >= baseline, [r for r in rows if r[1] != r[2]]


def test_scanned_pdf_accuracy(results):
    acc, _ = _report(results["scan_pdf"])
    assert len(results["scan_pdf"]) == 50
    assert acc >= SCAN_MIN_ACCURACY, [r for r in results["scan_pdf"] if r[1] != r[2]]
