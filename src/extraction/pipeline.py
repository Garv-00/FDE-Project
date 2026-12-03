"""Intake pipeline for one document: text with positions -> type -> (invoices) fields. The slow part (OCR) is
cached by content hash + OCR version, so it runs once per file (PLAN.md §6 cost: cache by sha256); classification
and extraction are cheap and re-run, so changing them never needs a re-OCR."""

import hashlib
import json
from pathlib import Path

from extraction.classify import classify
from extraction.invoice import EXTRACTOR_VERSION, extract_invoice, extract_invoice_csv
from extraction.layout import OCR_VERSION, Segment, segments

VERSION = f"{EXTRACTOR_VERSION}+{OCR_VERSION}+classify-1"


def cached_segments(data: bytes, mime: str, cache: Path | None) -> list[Segment]:
    hit = cache / f"{hashlib.sha256(data).hexdigest()}-{OCR_VERSION}.json" if cache else None
    if hit and hit.exists():
        return [Segment(s["page"], s["text"], tuple(s["bbox"]), s["conf"]) for s in json.loads(hit.read_text())]
    segs = segments(data, mime)
    if hit:
        hit.parent.mkdir(parents=True, exist_ok=True)
        hit.write_text(json.dumps([s.__dict__ for s in segs]))
    return segs


def process(data: bytes, mime: str, subject: str = "", body: str = "", cache: Path | None = None) -> dict:
    segs = cached_segments(data, mime, cache)
    out = {"version": VERSION, "classification": classify(segs, mime, subject, body), "extraction": None}
    if out["classification"]["doc_type"] == "invoice":
        out["extraction"] = extract_invoice_csv(data) if mime == "text/csv" else extract_invoice(segs)
    return json.loads(json.dumps(out, default=str))  # Decimals -> strings
