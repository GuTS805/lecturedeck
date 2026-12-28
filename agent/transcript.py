"""The shape shared by recordings and notes: segments made of words."""
from dataclasses import dataclass, field


@dataclass
class Word:
    text: str
    start: float | None = None     # seconds; None for notes
    end: float | None = None


@dataclass
class Segment:
    words: list[Word]
    place: str = ""                # notes only, such as "p. 3"
    index: int = field(default=0)

    @property
    def text(self):
        return " ".join(w.text for w in self.words)


def clock(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60:02}:{s % 60:02}"


def label(segment):
    return clock(segment.words[0].start) if segment.words[0].start is not None else segment.place


def number(segments):
    for i, s in enumerate(segments):
        s.index = i
    return segments


def to_markdown(title, segments):
    lines = [f"# {title}", ""]
    for s in segments:
        lines += [f"**{label(s)}** {s.text}" if label(s) else s.text, ""]
    return "\n".join(lines)
