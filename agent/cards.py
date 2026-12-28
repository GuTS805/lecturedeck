"""Turn a transcript into checked cards.

The model proposes cards. The code decides: every card must carry a quote that is
really in the transcript, and the time and the quote shown on the card come from the
transcript's own words, never from the model.
"""
import logging
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from rapidfuzz import fuzz

from . import llm
from .transcript import label

log = logging.getLogger("lecturedeck.cards")

PROMPT = Path(__file__).parent.parent / "prompts" / "cards.md"
CHUNK_MINUTES, TAIL_MINUTES = 9, 3
NOTES_WORDS_PER_MINUTE = 140      # lets notes use the same limits as speech
MIN_PER_10, MAX_PER_10 = 6, 12
MIN_QUOTE_SCORE, MIN_QUOTE_WORDS = 85, 5
MAX_QUESTION_WORDS, MAX_ANSWER_WORDS = 25, 15

CLOZE = re.compile(r"\{\{c(\d+)::(.*?)\}\}(?!\})", re.S)
MATH = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]", re.S)
VAGUE = re.compile(
    r"\b(this|the|today'?s|is) (slide|lecture)\b|\b(this|today'?s) (video|recording|diagram)\b"
    r"|\b(shown|seen|drawn|heard) (in|on) the (video|recording|diagram)\b"
    r"|\bas (mentioned|discussed|shown|explained|stated)\b"
    r"|\b(professor|lecturer|instructor|speaker|sir|ma'?am) (said|says|mentions|mentioned|explains|explained|ne)\b"
    r"|\baccording to the (professor|lecturer|instructor|speaker|lecture|transcript)\b", re.I)


class Draft(BaseModel):
    """What the model must send for one card."""
    type: Literal["cloze", "basic"]
    front: str = ""
    back: str = ""
    text: str = ""
    extra: str = ""
    quote: str
    topic: str
    kind: Literal["definition", "formula", "process", "comparison", "fact"]
    importance: int = Field(ge=1, le=5)


SCHEMA = {
    "type": "object", "required": ["cards"],
    "properties": {"cards": {"type": "array", "items": {
        "type": "object",
        "required": ["type", "front", "back", "text", "extra", "quote", "topic", "kind", "importance"],
        "properties": {
            "type": {"type": "string", "enum": ["cloze", "basic"]},
            **{k: {"type": "string"} for k in ("front", "back", "text", "extra", "quote", "topic")},
            "kind": {"type": "string", "enum": ["definition", "formula", "process", "comparison", "fact"]},
            "importance": {"type": "integer", "minimum": 1, "maximum": 5}}}}}}


@dataclass
class Card:
    type: str
    question: str        # cloze text with its {{c1::...}}, or the front
    answer: str
    extra: str
    quote: str           # the transcript's words, not the model's copy
    where: str           # "12:34", "p. 3" or ""
    start: float | None
    end: float | None
    segment: int
    topic: str
    kind: str
    importance: int

    to_dict = asdict


class Reject(Exception):
    pass


def normalize(text):
    """Lower case, letters and digits of any script. Keeps Hindi vowel signs."""
    text = unicodedata.normalize("NFKC", text).lower()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split())


def close_cloze_braces(text):
    """Put a space in any '}}' that does not close a cloze, as in \\frac{a}{b^{2}}.

    Anki ends a cloze at the first '}}', so LaTeX braces would cut the answer short.
    """
    out, i, depth, inside = [], 0, 0, False
    while i < len(text):
        opening = None if inside else re.match(r"\{\{c\d+::", text[i:])
        if opening:
            out.append(opening.group())
            i += opening.end()
            inside, depth = True, 0
            continue
        c = text[i]
        if inside and c == "{":
            depth += 1
        elif inside and c == "}":
            if depth:
                depth -= 1
                if text[i + 1:i + 2] == "}":
                    c = "} "
            elif text[i:i + 2] == "}}":
                out.append("}}")
                i += 2
                inside = False
                continue
        out.append(c)
        i += 1
    return "".join(out)


def count_words(text):
    return len(MATH.sub(" x ", text).split())


def chunk(segments):
    """Split into parts of about nine minutes, only between segments."""
    chunks, current = [], []
    for s in segments:
        current.append(s)
        if minutes(current) >= CHUNK_MINUTES:
            chunks.append(current)
            current = []
    if current:
        if chunks and minutes(current) < TAIL_MINUTES:
            chunks[-1] = chunks[-1] + current
        else:
            chunks.append(current)
    return chunks


def minutes(segments):
    first, last = segments[0].words[0], segments[-1].words[-1]
    if first.start is None:
        return sum(len(s.words) for s in segments) / NOTES_WORDS_PER_MINUTE
    return (last.end - first.start) / 60


def limits(segments):
    m = minutes(segments)
    most = max(2, round(MAX_PER_10 * m / 10))
    return min(most, round(MIN_PER_10 * m / 10)), most


class Haystack:
    """A chunk's normalized text, with the way back from characters to words."""

    def __init__(self, segments):
        self.words, self.spans, parts, at = [], [], [], 0
        for s in segments:
            for w in s.words:
                n = normalize(w.text)
                if not n:
                    continue
                self.words.append((s, w))
                self.spans.append((at, at + len(n)))
                parts.append(n)
                at += len(n) + 1
        self.text = " ".join(parts)

    def find(self, quote):
        """Return the transcript words that match the quote, or raise Reject."""
        q = normalize(quote)
        if len(q.split()) < MIN_QUOTE_WORDS:
            raise Reject("quote too short")
        if len(q) > len(self.text):
            raise Reject("quote not in transcript")
        m = fuzz.partial_ratio_alignment(q, self.text)
        if m.score < MIN_QUOTE_SCORE:
            raise Reject("quote not in transcript")
        hits = [w for w, (a, b) in zip(self.words, self.spans)
                if min(b, m.dest_end) - max(a, m.dest_start) > (b - a) / 2]
        if not hits:
            raise Reject("quote not in transcript")
        return hits


def check(draft, haystack):
    """Return a Card, or raise Reject with the reason."""
    if draft.type == "cloze":
        question = close_cloze_braces(draft.text.strip())
        gaps = CLOZE.findall(question)
        if len(gaps) != 1 or question.count("{{c") != 1:
            raise Reject("cloze card without exactly one gap")
        answer = gaps[0][1].split("::")[0].strip()
        question = CLOZE.sub(lambda m: "{{c1::" + m.group(2) + "}}", question)
        shown = CLOZE.sub(" ", question)
    else:
        question, answer = draft.front.strip(), draft.back.strip()
        shown = question
        if "{{c" in question + answer:
            raise Reject("cloze gap in a basic card")
    if not normalize(shown) or not re.search(r"\w", answer):
        raise Reject("empty question or answer")
    if count_words(shown) > MAX_QUESTION_WORDS:
        raise Reject("question too long")
    if count_words(answer) > MAX_ANSWER_WORDS:
        raise Reject("answer too long")
    said = normalize(answer)
    if said and not MATH.search(answer) and f" {said} " in f" {normalize(shown)} ":
        raise Reject("question gives away the answer")
    if VAGUE.search(f"{shown} {answer}"):
        raise Reject("needs the lecture to make sense")
    hits = haystack.find(draft.quote)
    segment, first = hits[0]
    return Card(draft.type, question, answer, draft.extra.strip(), " ".join(w.text for _, w in hits),
                label(type(segment)([first], segment.place)), first.start, hits[-1][1].end,
                segment.index, draft.topic, draft.kind, draft.importance)


def answer_is_in_quote(card):
    """Only a hint for the report: a quote in Hindi, or in other words, can prove an English answer."""
    return (card.type != "cloze" or bool(MATH.search(card.answer))
            or fuzz.partial_ratio(normalize(card.answer), normalize(card.quote)) >= 80)


def plain(card):
    return normalize(CLOZE.sub(lambda m: m.group(2), card.question))


def is_duplicate(a, b):
    """Same text and same answer. Two gaps in one sentence are two different cards."""
    x, y = normalize(a.answer) or a.answer, normalize(b.answer) or b.answer
    return fuzz.ratio(plain(a), plain(b)) > 90 and fuzz.ratio(x, y) > 80


def select(raw, segments):
    """Check one chunk's raw cards. Returns (cards, [(reason, text)])."""
    haystack, kept, rejected = Haystack(segments), [], []
    for item in raw:
        shown = ""
        try:
            if isinstance(item, dict):
                shown = str(item.get("text") or item.get("front") or "")
            card = check(Draft.model_validate(item), haystack)
            if any(is_duplicate(card, k) for k in kept):
                raise Reject("duplicate")
            kept.append(card)
        except ValidationError:
            rejected.append(("wrong shape", shown))
        except Reject as e:
            rejected.append((str(e), shown))
    most = limits(segments)[1]
    ranked = sorted(kept, key=lambda c: -c.importance)
    rejected += [("over the limit for this part", c.question) for c in ranked[most:]]
    best = {id(c) for c in ranked[:most]}
    return [c for c in kept if id(c) in best], rejected


def merge(parts):
    """Join chunk results in lecture order and drop repeats across the whole lecture."""
    cards, rejected = [], []
    for kept, bad in parts:
        rejected += bad
        for c in kept:
            if any(is_duplicate(c, k) for k in cards):
                rejected.append(("duplicate", c.question))
            else:
                cards.append(c)
    cards.sort(key=lambda c: (c.segment, c.start or 0))
    return cards, rejected


def build_prompt(lecture, segments):
    least, most = limits(segments)
    text = "\n".join(f"[{label(s)}] {s.text}" if label(s) else s.text for s in segments)
    values = {"min_cards": str(least), "max_cards": str(most), "lecture": lecture, "transcript": text}
    # One pass, so braces inside the transcript or the examples are left alone.
    return re.sub(r"(?<!\{)\{(min_cards|max_cards|lecture|transcript)\}(?!\})",
                  lambda m: values[m.group(1)], PROMPT.read_text(encoding="utf-8"))


def propose(gateway, lecture, segments, tries=3):
    """Ask the model for raw cards, again if the JSON is broken."""
    prompt = build_prompt(lecture, segments)
    for attempt in range(1, tries + 1):
        try:
            cards = llm.ask_json(gateway, prompt, SCHEMA)["cards"]
            if not isinstance(cards, list):
                raise ValueError("'cards' is not a list")
            return cards
        except (ValueError, KeyError, TypeError) as e:
            if attempt == tries:
                raise RuntimeError(f"The model sent unusable JSON {tries} times: {e}") from e
            log.warning("unusable JSON from the model, asking again")
