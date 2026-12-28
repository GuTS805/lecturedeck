"""Fill the sample on the home page from a real deck: python scripts/build_site.py L02.apkg"""
import html
import json
import re
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.cards import CLOZE  # noqa: E402

SITE = Path(__file__).resolve().parent.parent / "site"


def main(apkg):
    (SITE / "clips").mkdir(parents=True, exist_ok=True)
    cards = []
    with zipfile.ZipFile(apkg) as z, tempfile.TemporaryDirectory() as tmp:
        media = {name: key for key, name in json.loads(z.read("media")).items()}
        db = sqlite3.connect(z.extract("collection.anki2", tmp))
        rows = [[html.unescape(f) for f in r[0].split("\x1f")] for r in db.execute("SELECT flds FROM notes")]
        db.close()

        for first, second, quote, where, sound, _ in rows:
            name = re.fullmatch(r"\[sound:(.+)\]", sound)[1]
            start = int(name.split("_")[2])
            gap = CLOZE.search(first)
            (SITE / "clips" / f"{start}.mp3").write_bytes(z.read(media[name]))
            cards.append({"cloze": bool(gap), "question": first, "answer": gap[2] if gap else second,
                          "extra": second if gap else "", "quote": quote, "where": where, "at": start / 100,
                          "clip": f"{start}.mp3"})
    cards.sort(key=lambda c: c["at"])
    (SITE / "cards.json").write_text(json.dumps(cards, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(len(cards), "cards")


if __name__ == "__main__":
    main(sys.argv[1])
