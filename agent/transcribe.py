"""Deepgram speech to text, with a time for every word."""
import json
import math
import os

from . import audio
from .errors import CannotUse
from .transcript import Segment, Word, number

MAX_BODY = 30 * 1024 * 1024     # the gateway accepts 32 MB
MAX_SECONDS = 100 * 60          # keeps a request inside the gateway's 120 second timeout
CHUNK = 30 * 60


def parse(response, offset=0.0):
    segments = []
    for u in response["results"]["utterances"]:
        words = [Word(w.get("punctuated_word") or w["word"], w["start"] + offset, w["end"] + offset)
                 for w in u["words"]]
        if words:
            segments.append(Segment(words))
    return segments


def listen(gateway, path):
    language = os.environ.get("DEEPGRAM_LANGUAGE", "multi")
    params = [("model", "nova-3"), ("language", language), ("smart_format", "true"),
              ("utterances", "true"), ("paragraphs", "true")]
    if language == "multi":
        params += [("language_hint", "en"), ("language_hint", "hi")]
    return gateway.request("POST", "deepgram", "/v1/listen", params=params, data=path.read_bytes(),
                           headers={"Content-Type": "audio/ogg"}, retries=2).json()


def transcribe(gateway, opus, work):
    """Each reply is saved, so a crash never pays for the same audio twice."""
    total = audio.duration(opus)
    if opus.stat().st_size <= MAX_BODY and total <= MAX_SECONDS:
        parts = [(0.0, opus)]
    else:
        parts = []
        count = math.ceil((total - 1) / CHUNK)      # a tail under a second joins the last part
        for n in range(count):
            part = work / f"part{n}.ogg"
            audio.cut(opus, part, n * CHUNK, CHUNK + (n == count - 1))
            parts.append((float(n * CHUNK), part))
    segments = []
    for n, (offset, part) in enumerate(parts):
        saved = work / f"deepgram{n}.json"
        if not saved.exists():
            tmp = saved.with_suffix(".tmp")
            tmp.write_text(json.dumps(listen(gateway, part), ensure_ascii=False), encoding="utf-8")
            tmp.replace(saved)
        segments += parse(json.loads(saved.read_text(encoding="utf-8")), offset)
    if not segments:
        raise CannotUse("We could not hear any speech in this recording.")
    return number(segments)
