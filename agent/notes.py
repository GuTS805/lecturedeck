"""Text from PDF, txt and md notes. Scanned PDFs are not supported (no OCR)."""
from pypdf import PdfReader

from .errors import CannotUse
from .transcript import Segment, Word, number


def read(path):
    if path.suffix.lower() == ".pdf":
        try:
            pages = [(f"p. {n}", p.extract_text() or "") for n, p in enumerate(PdfReader(path).pages, 1)]
        except Exception as e:      # a broken PDF can fail in many ways inside the library
            raise CannotUse("We could not open this PDF. It may be damaged or locked with a password.") from e
    else:
        pages = [("", path.read_text(encoding="utf-8-sig", errors="replace"))]
    segments = [Segment([Word(w) for w in line.split()], place)
                for place, text in pages for line in text.splitlines() if line.strip()]
    if sum(len(s.words) for s in segments) < 20:
        raise CannotUse("We found almost no text in this file. Photos and scanned pages do not work yet.")
    return number(segments)
