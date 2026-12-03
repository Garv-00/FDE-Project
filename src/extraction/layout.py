"""Text with positions (PLAN.md M4). Every document becomes a list of Segments, so the extractor can point
back to the page and box each value came from. PDFs use their text layer; scans and image-only PDF pages go
through OCR (RapidOCR, ONNX, runs locally on CPU)."""

import io
import math
from dataclasses import dataclass
from functools import lru_cache

import pypdfium2 as pdfium
from PIL import Image

OCR_VERSION = "rapidocr-3-nocls"


@dataclass(frozen=True)
class Segment:
    page: int
    text: str
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 as fractions of the page, origin top-left
    conf: float  # 1.0 for a PDF text layer, the recogniser's score for OCR

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2

    @property
    def h(self) -> float:
        return self.bbox[3] - self.bbox[1]


@lru_cache(maxsize=1)
def _ocr_engine():
    import logging

    from rapidocr import RapidOCR

    logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    # no 180° text-direction classifier: on short numbers it flips digits (899 -> 668); scans are near-upright
    return RapidOCR(params={"Global.use_cls": False})


def ocr_image(img: Image.Image, page: int = 1) -> list[Segment]:
    import numpy as np

    img = img.convert("RGB")
    w, h = img.size
    r = _ocr_engine()(np.asarray(img))
    if r.boxes is None:
        return []
    # Scans are skewed by a degree or two, enough to split a table row; undo it with the median text-line angle.
    angles = sorted(math.atan2(b[1][1] - b[0][1], b[1][0] - b[0][0]) for b in r.boxes if b[1][0] - b[0][0] > w / 10)
    a = -angles[len(angles) // 2] if angles else 0.0
    cos, sin, cx, cy = math.cos(a), math.sin(a), w / 2, h / 2
    out = []
    for box, txt, score in zip(r.boxes, r.txts, r.scores):
        pts = [(cx + (x - cx) * cos - (y - cy) * sin, cy + (x - cx) * sin + (y - cy) * cos) for x, y in box]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out.append(Segment(page, txt.strip(), tuple(float(v) for v in (min(xs) / w, min(ys) / h, max(xs) / w, max(ys) / h)),
                           round(float(score), 3)))
    return out


def pdf_segments(data: bytes) -> list[Segment]:
    out = []
    for n, page in enumerate(pdfium.PdfDocument(data), 1):
        w, h = page.get_size()
        tp = page.get_textpage()
        segs = []
        for i in range(tp.count_rects()):
            left, bottom, right, top = tp.get_rect(i)
            text = tp.get_text_bounded(left, bottom, right, top).strip()
            if text:
                segs.append(Segment(n, text, (left / w, 1 - top / h, right / w, 1 - bottom / h), 1.0))
        if not segs:  # image-only page (scanned PDF): OCR it
            segs = ocr_image(page.render(scale=2).to_pil(), n)
        out += segs
    return out


def segments(data: bytes, mime: str) -> list[Segment]:
    if mime == "application/pdf":
        return pdf_segments(data)
    if mime.startswith("image/"):
        return ocr_image(Image.open(io.BytesIO(data)))
    if mime.startswith("text/") or mime == "message/rfc822":
        return [Segment(1, line.strip(), (0, k, 1, k + 1), 1.0)
                for k, line in enumerate(data.decode("utf-8", "replace").splitlines()) if line.strip()]
    raise ValueError(f"unsupported mime type {mime}")


def rows(segs: list[Segment]) -> list[list[Segment]]:
    """Group segments into visual rows (same page, overlapping vertical centre), top to bottom, left to right."""
    out: list[list[Segment]] = []
    for s in sorted(segs, key=lambda s: (s.page, s.cy)):
        last = out[-1] if out else None
        if last and last[0].page == s.page and abs(last[0].cy - s.cy) < 0.6 * max(min(last[0].h, s.h), 1e-3):
            last.append(s)
        else:
            out.append([s])
    return [sorted(r, key=lambda s: s.bbox[0]) for r in out]


def full_text(segs: list[Segment]) -> str:
    return "\n".join(" ".join(s.text for s in r) for r in rows(segs))
