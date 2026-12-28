"""One lecture, from a Box file to a deck in Box.

Every step saves its result in work/<file>/ and is skipped when the result is
already there. A crash or a restart continues from the last finished step.
"""
import json
import logging
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from . import audio, cards, deck, notes, transcribe
from .transcript import to_markdown

log = logging.getLogger("lecturedeck")

AUDIO = {".mp3", ".m4a", ".mp4", ".wav", ".ogg", ".opus", ".aac", ".webm"}
NOTES = {".pdf", ".txt", ".md"}


def supported(name):
    return PurePosixPath(name).suffix.lower() in AUDIO | NOTES


def output_stem(name):
    """L07.m4a gives L07. L07.pdf gives L07-notes, so it cannot replace the recording's deck."""
    p = PurePosixPath(name)
    if p.suffix.lower() in NOTES and not p.stem.lower().endswith("notes"):
        return p.stem + "-notes"
    return p.stem


def save(path, text):
    tmp = path.with_name("tmp-" + path.name)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class Pipeline:
    def __init__(self, gateway, box, state, work, root="LectureDeck"):
        self.gw, self.box, self.state, self.work, self.root = gateway, box, state, work, root
        self._folders = None

    @property
    def folders(self):
        if self._folders is None:
            base = self.box.ensure_folder("0", self.root)
            self._folders = {n: self.box.ensure_folder(base, n) for n in ("Inbox", "Decks", "Transcripts")}
        return self._folders

    def pending(self):
        return [f for f in self.box.lectures(self.folders["Inbox"])
                if supported(f.name) and self.state.should_process(f)]

    def process(self, f):
        self.state.start(f)
        try:
            self._run(f)
        except Exception as e:
            log.exception("[%s] failed", f.name)
            self.state.set(f, status="failed", error=f"{type(e).__name__}: {e}"[:500])
            return False
        return True

    def _run(self, f):
        work = self.work / f"{f.id}-{f.sha1[:10]}"
        work.mkdir(parents=True, exist_ok=True)
        stem, ext = output_stem(f.name), PurePosixPath(f.name).suffix.lower()
        is_audio = ext in AUDIO

        source = work / f"source{ext}"
        if not source.exists():
            log.info("[%s] downloading %.1f MB from Box", f.name, f.size / 1e6)
            self.box.download(f, source)
        self.state.set(f, status="downloaded")

        opus = work / "audio.ogg"
        if is_audio:
            if not opus.exists():
                audio.compress(source, opus)
                log.info("[%s] compressed to %.1f MB", f.name, opus.stat().st_size / 1e6)
            segments = transcribe.transcribe(self.gw, opus, work)
        else:
            segments = notes.read(source)
        log.info("[%s] %d words of text", f.name, sum(len(s.words) for s in segments))
        self.state.set(f, status="transcribed")

        kept, rejected = self._cards(f, stem, segments, work)
        for reason, n in Counter(r for r, _ in rejected).most_common():
            log.info("[%s] rejected %d: %s", f.name, n, reason)
        log.info("[%s] %d cards kept, %d rejected", f.name, len(kept), len(rejected))
        if not kept:
            raise RuntimeError("No card passed the checks")
        self.state.set(f, status="carded", cards=len(kept), rejected=len(rejected))

        clips = self._clips(kept, opus, work, f.sha1) if is_audio else [None] * len(kept)
        apkg = work / "deck.apkg"
        deck.build(kept, clips, course=f.course, stem=stem, sha1=f.sha1, dest=apkg)
        self.state.set(f, status="packaged")

        title = f"{f.course} / {stem}" if f.course else stem
        save(work / "transcript.md", to_markdown(title, segments))
        save(work / "report.md", report(title, f, kept, rejected))
        texts = self.box.ensure_folder(self.folders["Transcripts"], f.course)
        self.box.upload(texts, f"{stem}.transcript.md", work / "transcript.md")
        self.box.upload(texts, f"{stem}.report.md", work / "report.md")
        deck_id = self.box.upload(self.box.ensure_folder(self.folders["Decks"], f.course), f"{stem}.apkg", apkg)
        self.state.set(f, status="uploaded", deck_file_id=deck_id)
        log.info("[%s] uploaded %s.apkg to Box", f.name, stem)
        source.unlink()       # Box still has the original
        shutil.rmtree(work / "clips", ignore_errors=True)

    def _cards(self, f, stem, segments, work):
        chunks = cards.chunk(segments)
        parts = []
        for n, part in enumerate(chunks):
            saved = work / f"cards{n}.json"
            if not saved.exists():
                log.info("[%s] writing cards, part %d of %d", f.name, n + 1, len(chunks))
                lecture = f"{f.course}: {stem}" if f.course else stem
                save(saved, json.dumps(cards.propose(self.gw, lecture, part), ensure_ascii=False, indent=1))
            parts.append(cards.select(json.loads(saved.read_text(encoding="utf-8")), part))
        return cards.merge(parts)

    def _clips(self, kept, opus, work, sha1):
        folder = work / "clips"
        folder.mkdir(exist_ok=True)
        total = audio.duration(opus)
        # Anki keeps all media in one folder, so names must be unique across lectures.
        paths = [folder / f"lecturedeck_{sha1[:10]}_{int(c.start * 100)}_{int(c.end * 100)}.mp3" for c in kept]
        jobs = {p: c for p, c in zip(paths, kept)}
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda j: audio.clip(opus, j[0], j[1].start, j[1].end, total), jobs.items()))
        return paths


def report(title, f, kept, rejected):
    lines = [f"# Report: {title}", "", f"- Source: {f.name}", f"- Cards kept: {len(kept)}",
             f"- Cards rejected: {len(rejected)}", "",
             "Each kept card has a quote that was found in the transcript. That shows where the card comes "
             "from. It does not prove the card is right, so check anything that looks odd against the clip.", ""]
    if rejected:
        lines += ["## Rejected", ""] + [f"- {reason}: {' '.join(text.split()) or '(no text)'}" for reason, text in rejected]
    return "\n".join(lines) + "\n"
