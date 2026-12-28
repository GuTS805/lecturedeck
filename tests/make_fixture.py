"""Writes fixtures/deepgram_sample.json: invented speech in the shape of a Deepgram reply."""
import json
from pathlib import Path

LINES = [
    "Good morning everyone, attendance baad mein lenge.",
    "Aaj hum deadlock padhenge, that is a state where every process waits for another process.",
    "Mutual exclusion means only one process can use a resource at a time.",
    "Circular wait का मतलब है कि हर process अगले process के resource का wait करता है.",
    "Banker's algorithm grants a request only if the system stays in a safe state.",
    "The time complexity of the safety algorithm is m times n squared.",
]


def build():
    t, utterances = 1.0, []
    for line in LINES:
        words = []
        for w in line.split():
            words.append({"word": w.lower().strip(".,"), "punctuated_word": w, "start": round(t, 2),
                          "end": round(t + 0.35, 2), "confidence": 0.99})
            t += 0.4
        utterances.append({"start": words[0]["start"], "end": words[-1]["end"], "transcript": line, "words": words})
        t += 0.6
    return {"metadata": {"duration": round(t, 2)}, "results": {"channels": [], "utterances": utterances}}


if __name__ == "__main__":
    out = Path(__file__).parent / "fixtures" / "deepgram_sample.json"
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
