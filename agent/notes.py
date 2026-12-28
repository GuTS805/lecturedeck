"""Text from PDF, txt and md notes. Scanned PDFs are not supported (no OCR)."""
from pypdf import PdfReader

from .transcript import Segment, Word, number


def read(path):
    if path.suffix.lower() == ".pdf":
        pages = [(f"p. {n}", p.extract_text() or "") for n, p in enumerate(PdfReader(path).pages, 1)]
    else:
        pages = [("", path.read_text(encoding="utf-8-sig", errors="replace"))]
    segments = [Segment([Word(w) for w in line.split()], place)
                for place, text in pages for line in text.splitlines() if line.strip()]
    if sum(len(s.words) for s in segments) < 20:
        raise RuntimeError("Almost no text in these notes. A scanned PDF needs OCR, which is not supported")
    return number(segments)
