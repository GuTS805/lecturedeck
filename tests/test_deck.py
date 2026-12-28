import json
import sqlite3
import zipfile

from agent import deck
from agent.audio import clip_window
from agent.cards import select
from conftest import raw


def make(tmp_path, cards):
    clip = tmp_path / "clip.mp3"
    clip.write_bytes(b"sound")
    out = tmp_path / "deck.apkg"
    deck.build(cards, [clip] * len(cards), course="OS", stem="L07-deadlocks", source="ab" * 20, dest=out)
    with zipfile.ZipFile(out) as z:
        z.extract("collection.anki2", tmp_path)
        media = json.loads(z.read("media"))
    db = sqlite3.connect(tmp_path / "collection.anki2")
    notes = db.execute("SELECT guid, flds, tags FROM notes").fetchall()
    decks = json.loads(db.execute("SELECT decks FROM col").fetchone()[0])
    db.close()
    return notes, media, decks


def test_package_has_notes_media_and_deck(tmp_path, segments):
    kept, _ = select([raw(extra="a < b"), raw(type="basic", text="", front="OS: why use banker's algorithm?",
                                             back="It avoids deadlock.", quote=segments[4].text)], segments)
    notes, media, decks = make(tmp_path, kept)
    assert len(notes) == 2 and list(media.values()) == ["clip.mp3"]
    assert "LectureDeck::OS::L07-deadlocks" in [d["name"] for d in decks.values()]
    assert "[sound:clip.mp3]" in notes[0][1] and "a &lt; b" in notes[0][1]
    assert "lecture::os-l07-deadlocks" in notes[0][2] and "kind::definition" in notes[0][2]


def test_guid_survives_a_better_wording(segments):
    one, _ = select([raw()], segments)
    two, _ = select([raw(text="Deadlock conditions: {{c1::mutual exclusion}} lets one process hold a resource.")], segments)
    assert deck.guids(one, "s") == deck.guids(two, "s") != deck.guids(one, "other")
    assert len(set(deck.guids(one + two, "s"))) == 2
    two[0].segment += 3                                # a new recording is cut into other pieces
    assert deck.guids(one, "s") == deck.guids(two, "s")


def test_clip_window():
    for start, end, total in [(0, 2, 100), (50, 53, 100), (98, 99.5, 100), (20, 60, 100)]:
        a, b = clip_window(start, end, total)
        assert 0 <= a <= start and b <= total and 10 <= round(b - a, 6) <= 25
    assert clip_window(30, 48, 100) == (29, 49)        # a long quote is heard to its end
    assert clip_window(1, 2, 4) == (0.0, 4)
