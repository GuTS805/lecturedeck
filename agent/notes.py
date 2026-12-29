"""Text from PDF, txt and md notes. Scanned PDFs are not supported (no OCR)."""
from pypdf import PdfReader

from .errors import CannotUse
from .transcript import Segment, Word, number


def read(path, most_pages=None):
    if path.suffix.lower() == ".pdf":
        try:
            found = PdfReader(path).pages
            if most_pages and len(found) > most_pages:      # counting is quick, reading them all is not
                raise CannotUse(f"We can take a PDF of at most {most_pages} pages. Please split it into parts.")
            pages = [(f"p. {n}", p.extract_text() or "") for n, p in enumerate(found, 1)]
        except CannotUse:
            raise
        except Exception as e:      # a broken PDF can fail in many ways inside the library
            raise CannotUse("We could not open this PDF. It may be damaged or locked with a password.") from e
    else:
        pages = [("", path.read_text(encoding="utf-8-sig", errors="replace"))]
    segments = [Segment([Word(w) for w in line.split()], place)
                for place, text in pages for line in text.splitlines() if line.strip()]
    if sum(len(s.words) for s in segments) < 20:
        raise CannotUse("We found almost no text in this file. Photos and scanned pages do not work yet.")
    return number(segments)
