"""Fill the demo page from a real deck: python scripts/build_site.py L02.apkg

Writes site/cards.json and site/clips/. Cards come out in lecture order.
"""
import html
import json
import re
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
SYMBOLS = {r"\Theta": "Θ", r"\cdot": "·", r"\log": "log", r"\sum": "∑", r"\ ": " "}


def math(tex):
    """The few formulas a deck like this uses, as plain HTML. Stops on anything else."""
    out = re.sub(r"\\text\{([^}]*)\}", r"\1", tex.strip())
    for k, v in SYMBOLS.items():
        out = out.replace(k, v)
    out = re.sub(r"\^\{([^}]*)\}|\^(\w)", lambda m: f"<sup>{m[1] or m[2]}</sup>", out)
    out = re.sub(r"_\{([^}]*)\}|_(\w)", lambda m: f"<sub>{m[1] or m[2]}</sub>", out)
    if re.search(r"[\\{}]", out):
        raise SystemExit(f"cannot show this formula: {tex}")
    return f"<i class=math>{out}</i>"


def show(field):
    field = re.sub(r"\\\((.*?)\\\)", lambda m: math(m[1]), field)
    return re.sub(r"(\w)\^(\w)", r"\1<sup>\2</sup>", field)      # powers written as plain text


def main(apkg):
    (SITE / "clips").mkdir(parents=True, exist_ok=True)
    cards = []
    with zipfile.ZipFile(apkg) as z, tempfile.TemporaryDirectory() as tmp:
        media = {name: key for key, name in json.loads(z.read("media")).items()}
        db = sqlite3.connect(z.extract("collection.anki2", tmp))
        rows = [r[0].split("\x1f") for r in db.execute("SELECT flds FROM notes")]
        db.close()
        for first, second, quote, where, sound, _ in rows:
            name = re.fullmatch(r"\[sound:(.+)\]", sound)[1]
            start = int(name.split("_")[2]) / 100
            gap = re.search(r"\{\{c1::(.*?)\}\}(?!\})", first)
            if gap:
                front = show(first[:gap.start()] + "\0" + first[gap.end():]).replace("\0", "<b class=gap></b>")
                back = show(first[:gap.start()] + "\0" + first[gap.end():]).replace("\0", f"<b class=answer>{show(gap[1])}</b>")
            else:
                front, back = show(first), show(second)
            clip = f"{int(start * 100)}.mp3"
            (SITE / "clips" / clip).write_bytes(z.read(media[name]))
            cards.append({"at": start, "where": where, "cloze": bool(gap), "front": front, "back": back,
                          "extra": show(second) if gap else "", "quote": html.unescape(quote), "clip": clip})
    cards.sort(key=lambda c: c["at"])
    (SITE / "cards.json").write_text(json.dumps(cards, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(len(cards), "cards")


if __name__ == "__main__":
    main(sys.argv[1])
