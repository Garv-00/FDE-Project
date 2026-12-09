"""PDF parser plugin: native text layer with positions; pages without text (scans) go through OCR (RapidOCR,
ONNX, local CPU) in a worker process with a time limit. Corrupt, encrypted, empty, oversized and unreadable PDFs
are refused with a reason (ingest.errors)."""

import math
import os
import pickle
import subprocess
import sys
from pathlib import Path

import pypdfium2 as pdfium

from ingest.errors import IngestError
from ingest.registry import Limits, register
from ingest.schema import ParsedDocument, Segment

OCR_VERSION = "rapidocr-3-nocls"
PDFIUM_PASSWORD_ERROR = 4  # FPDF_ERR_PASSWORD


class PdfParser:
    name = "pdf"
    version = f"2+{OCR_VERSION}"  # 2: full-precision boxes in the cached document
    mime = "application/pdf"
    extension = "pdf"

    def sniff(self, head: bytes) -> bool:
        return b"%PDF-" in head  # the PDF spec allows the header anywhere in the first 1024 bytes

    def parse(self, data: bytes, limits: Limits) -> ParsedDocument:
        try:
            doc = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            if getattr(e, "err_code", None) == PDFIUM_PASSWORD_ERROR:
                raise IngestError("ENCRYPTED", "The PDF is password-protected. Send an unprotected copy.") from None
            raise IngestError("CORRUPT", f"The PDF cannot be opened: {e}") from None
        try:
            n = len(doc)
            if n == 0:
                raise IngestError("CORRUPT", "The PDF has no pages.")
            if n > limits.max_pages:
                raise IngestError("TOO_MANY_PAGES", f"The PDF has {n} pages; the limit is {limits.max_pages}.")
            segs, scans = [], []
            for number, page in enumerate(doc, 1):
                text = _text_layer(page, number)
                if text:
                    segs += text
                else:  # image-only page (scanned): render for OCR
                    img = page.render(scale=2).to_pil().convert("RGB")
                    scans.append((number, img.size, img.tobytes()))
        except pdfium.PdfiumError as e:
            raise IngestError("CORRUPT", f"A page of the PDF is damaged: {e}") from None
        finally:
            doc.close()
        if scans:
            segs += [Segment(p, t, tuple(b), c) for p, t, b, c in _ocr(scans, limits.ocr_timeout_s)]
        if not segs:
            raise IngestError("NO_TEXT", "No readable text on any page (blank pages, or scans OCR could not read).")
        segs.sort(key=lambda s: s.page)  # stable: keeps reading order within a page
        return ParsedDocument(f"{self.name}/{self.version}", self.mime, n, segs, [p for p, _, _ in scans])


def _text_layer(page, number: int) -> list[Segment]:
    w, h = page.get_size()
    tp = page.get_textpage()
    out = []
    for i in range(tp.count_rects()):
        left, bottom, right, top = tp.get_rect(i)
        text = tp.get_text_bounded(left, bottom, right, top).strip()
        if text:
            out.append(Segment(number, text, (left / w, 1 - top / h, right / w, 1 - bottom / h), 1.0))
    return out


# ---------------- OCR in a worker subprocess (so a stuck page can be killed at the time limit) ----------------
SRC = Path(__file__).resolve().parents[1]


def _ocr(pages: list, timeout: float) -> list[tuple]:
    # shortcut: one short-lived worker per document (~2 s model load); keep a resident worker if bulk OCR gets slow
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    proc = subprocess.Popen([sys.executable, "-m", "parsers.pdf"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, cwd=SRC)
    try:
        out, err = proc.communicate(pickle.dumps(pages), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise IngestError("OCR_TIMEOUT", f"OCR of {len(pages)} scanned page(s) took longer than {timeout:g}s.") from None
    if proc.returncode != 0:
        raise RuntimeError(f"OCR worker failed: {err.decode(errors='replace')[-500:]}")
    return pickle.loads(out)  # our own worker's output, not user data


_engine = None


def _ocr_pages(pages: list) -> list[tuple]:
    """Runs in the worker. -> [(page, text, bbox, conf)]"""
    global _engine
    import logging

    import numpy as np
    from PIL import Image
    from rapidocr import RapidOCR

    if _engine is None:
        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        # no 180° text-direction classifier: on short numbers it flips digits (899 -> 668); scans are near-upright
        _engine = RapidOCR(params={"Global.use_cls": False})
    out = []
    for number, size, raw in pages:
        img = Image.frombytes("RGB", size, raw)
        w, h = img.size
        r = _engine(np.asarray(img))
        if r.boxes is None:
            continue
        # Scans are skewed by a degree or two, enough to split a table row; undo it with the median text-line angle.
        angles = sorted(math.atan2(b[1][1] - b[0][1], b[1][0] - b[0][0]) for b in r.boxes if b[1][0] - b[0][0] > w / 10)
        a = -angles[len(angles) // 2] if angles else 0.0
        cos, sin, cx, cy = math.cos(a), math.sin(a), w / 2, h / 2
        for box, txt, score in zip(r.boxes, r.txts, r.scores):
            pts = [(cx + (x - cx) * cos - (y - cy) * sin, cy + (x - cx) * sin + (y - cy) * cos) for x, y in box]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            if txt.strip():
                out.append((number, txt.strip(), [float(min(xs) / w), float(min(ys) / h), float(max(xs) / w), float(max(ys) / h)],
                            round(float(score), 3)))
    return out


register(PdfParser())

if __name__ == "__main__":  # OCR worker: pickled pages on stdin -> pickled segments on stdout
    sys.stdout.buffer.write(pickle.dumps(_ocr_pages(pickle.loads(sys.stdin.buffer.read()))))
