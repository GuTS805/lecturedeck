"""Build the .apkg file."""
import hashlib
import html
import re

import genanki

from .cards import normalize

# Never change these ids: Anki would create a second copy of each note type.
CLOZE_MODEL_ID = 1735120011
BASIC_MODEL_ID = 1948260737

CSS = """
.card { font: 20px/1.5 -apple-system, "Segoe UI", Roboto, "Noto Sans", "Noto Sans Devanagari", sans-serif;
        text-align: center; color: #1f2430; background: #fff; padding: 12px; }
.cloze { font-weight: 700; color: #1a5fb4; }
.source { margin: 24px auto 0; max-width: 34em; font-size: 16px; color: #5b6270; }
.quote { font-style: italic; }
.meta { margin-top: 6px; font-size: 14px; }
.nightMode.card, .night_mode .card { color: #e6e8ee; background: #1e1f24; }
.nightMode .cloze, .night_mode .cloze { color: #8ab8ff; }
.nightMode .source, .night_mode .source { color: #a9afbd; }
"""
SOURCE = """
<div class="source">
  <div class="quote">“{{Quote}}”</div>
  <div class="meta">{{Lecture}}{{#Timestamp}} · {{Timestamp}}{{/Timestamp}}</div>
  {{Audio}}
</div>"""
CLOZE_MODEL = genanki.Model(
    CLOZE_MODEL_ID, "LectureDeck Cloze", model_type=genanki.Model.CLOZE, css=CSS,
    fields=[{"name": n} for n in ("Text", "Extra", "Quote", "Timestamp", "Audio", "Lecture")],
    templates=[{"name": "Cloze", "qfmt": "{{cloze:Text}}",
                "afmt": "{{cloze:Text}}{{#Extra}}<div>{{Extra}}</div>{{/Extra}}" + SOURCE}])
BASIC_MODEL = genanki.Model(
    BASIC_MODEL_ID, "LectureDeck Basic", css=CSS,
    fields=[{"name": n} for n in ("Front", "Back", "Quote", "Timestamp", "Audio", "Lecture")],
    templates=[{"name": "Card 1", "qfmt": "{{Front}}",
                "afmt": "{{FrontSide}}<hr id=answer>{{Back}}" + SOURCE}])


def deck_name(course, stem):
    return "::".join(["LectureDeck", *[p for p in course.split("/") if p], stem])


def deck_id(name):
    """Always the same id for the same name, in the range genanki recommends."""
    return (1 << 30) + int.from_bytes(hashlib.sha1(name.encode()).digest()[:8], "big") % (1 << 30)


def guids(cards, source):
    """One stable id per card: the lecture it belongs to, and the answer.

    `source` stays the same when a recording is replaced in Box. The question's wording and the
    place in the recording are left out on purpose: when they change, Anki updates the card and
    keeps its review history.
    """
    seen, out = {}, []
    for c in cards:
        key = (source, c.type, normalize(c.answer) or c.answer)
        seen[key] = seen.get(key, 0) + 1
        out.append(genanki.guid_for(*key, *([str(seen[key])] if seen[key] > 1 else [])))
    return out


def slug(text):
    return "-".join(normalize(text).split()) or "other"


def build(cards, clips, *, course, stem, source, dest):
    """clips: one file path per card, or None for notes."""
    name = deck_name(course, stem)
    deck = genanki.Deck(deck_id(name), name)
    lecture = html.escape(" / ".join(p for p in (course, stem) if p))
    e = lambda s: re.sub(r"\n+", "<br>", html.escape(s, quote=False))
    for card, clip, guid in zip(cards, clips, guids(cards, source), strict=True):
        tail = [e(card.quote), card.where, f"[sound:{clip.name}]" if clip else "", lecture]
        cloze = card.type == "cloze"
        deck.add_note(genanki.Note(
            model=CLOZE_MODEL if cloze else BASIC_MODEL, guid=guid,
            fields=[e(card.question), e(card.extra) if cloze else e(card.answer), *tail],
            tags=[f"lecture::{slug(f'{course} {stem}')}", f"topic::{slug(card.topic)}", f"kind::{card.kind}"]))
    tmp = dest.with_name("tmp-" + dest.name)
    media = sorted({str(c) for c in clips if c})
    genanki.Package(deck, media_files=media).write_to_file(str(tmp))
    tmp.replace(dest)
