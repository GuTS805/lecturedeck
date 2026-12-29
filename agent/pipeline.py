"""One lecture, from a recording to a finished deck.

Work is kept in work/<sha1 of the recording>/ and every step is skipped when its
result is already there. A crash continues from the last finished step, and the same
recording never costs twice, whoever adds it.
"""
import json
import logging
import re
import secrets
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

from . import audio, cards, deck, limits, notes, transcribe
from .box import BoxFile
from .errors import CannotUse
from .transcript import to_markdown

log = logging.getLogger("lecturedeck")

AUDIO = {".mp3", ".m4a", ".mp4", ".wav", ".ogg", ".opus", ".aac", ".webm", ".mov", ".flac", ".amr", ".3gp"}
NOTES = {".pdf", ".txt", ".md"}
CARD_WRITERS = threading.Semaphore(4)      # calls to Gemini at the same time, over all lectures


def suffix(name):
    return PurePosixPath(name).suffix.lower()


def supported(name):
    return suffix(name) in AUDIO | NOTES


def output_stem(name):
    """L07.m4a gives L07. L07.pdf gives L07-notes, so it cannot replace the recording's deck."""
    p = PurePosixPath(name)
    if p.suffix.lower() in NOTES and not p.stem.lower().endswith("notes"):
        return p.stem + "-notes"
    return p.stem


def safe_name(title):
    return " ".join(re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title).split()).strip(" .")[:80] or "Lecture"


def save(path, text):
    tmp = path.with_name("tmp-" + path.name)
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class Pipeline:
    def __init__(self, gateway, box, state, home, root="LectureDeck"):
        self.gw, self.box, self.state, self.home, self.root = gateway, box, state, home, root
        self._folders = None
        self._locks, self._guard, self._folders_lock = {}, threading.Lock(), threading.Lock()

    @property
    def folders(self):
        with self._folders_lock:
            if self._folders is None:
                base = self.box.ensure_folder("0", self.root)
                self._folders = {n: self.box.ensure_folder(base, n)
                                 for n in ("Inbox", "Decks", "Transcripts", "Web uploads")}
            return self._folders

    def work(self, job):
        return self.home / "work" / job["sha1"]

    def upload_path(self, job):
        return self.home / "uploads" / (job["id"] + suffix(job["name"]))

    def drop_upload(self, job):
        self.upload_path(job).unlink(missing_ok=True)
        self.state.delete(job["id"])

    def expire_upload(self, job):
        """The original of a failed lecture is kept for one day of new tries, not longer."""
        path = self.upload_path(job)
        if path.exists():
            path.unlink()
            if not job["error"].startswith("We "):
                self.state.set(job["id"], error="We could not finish this lecture, and its file is deleted after a day. "
                                                "Please add it again.")

    def new_box_lectures(self):
        """Add a job for every lecture in the Box Inbox that has not been seen before."""
        jobs = []
        for f in self.box.lectures(self.folders["Inbox"]):
            if supported(f.name) and not self.state.knows_box_file(f):
                jobs.append(self.state.create("box", f.name, title=output_stem(f.name), course=f.course, size=f.size,
                                              sha1=f.sha1, box_id=f.id, status="queued"))
        return jobs

    def run(self, job):
        with self._guard:
            lock = self._locks.setdefault(job["sha1"], threading.Lock())
        with lock:        # two people adding the same recording: the second one waits and gets the result
            self._run(job)

    def _step(self, job, step, parts=0):
        self.state.set(job["id"], step=step, part=0, parts=parts)

    def _run(self, job):
        work = self.work(job)
        work.mkdir(parents=True, exist_ok=True)
        if not (work / "result.json").exists():
            segments, opus = self._text(job, work)
            kept, rejected = self._cards(job, segments, work)
            if not kept:
                raise CannotUse("We could not find anything to make cards from.")
            self._step(job, "clips")
            total = audio.duration(opus) if opus else 0
            if opus:
                self._clips(kept, opus, work, total)
            save(work / "transcript.md", to_markdown(job["title"], segments))
            save(work / "result.json", json.dumps({"seconds": total, "cards": [c.to_dict() for c in kept],
                                                   "rejected": rejected}, ensure_ascii=False, indent=1))
        result = self.result(job)
        self.state.set(job["id"], status="ready", step="", error="", cards=len(result["cards"]),
                       rejected=len(result["rejected"]))
        if job["source"] == "web" and suffix(job["name"]) in AUDIO:
            self.upload_path(job).unlink(missing_ok=True)

    def result(self, job):
        return json.loads((self.work(job) / "result.json").read_text(encoding="utf-8"))

    def _text(self, job, work):
        ext = suffix(job["name"])
        opus = work / "audio.ogg" if ext in AUDIO else None
        source = self.upload_path(job) if job["source"] == "web" else work / f"source{ext}"
        if not (opus and opus.exists()):
            self._step(job, "prepare")
            if not source.exists():
                log.info("[%s] downloading %.1f MB from Box", job["name"], job["size"] / 1e6)
                self.box.download(BoxFile(job["box_id"], job["name"], job["sha1"], job["size"], job["course"]), source)
            if opus:
                self._compress(job, source, opus)
                log.info("[%s] compressed to %.1f MB", job["name"], opus.stat().st_size / 1e6)
        self._step(job, "listen" if opus else "read")
        segments = transcribe.transcribe(self.gw, opus, work) if opus else notes.read(source)
        log.info("[%s] %d words of text", job["name"], sum(len(s.words) for s in segments))
        if opus:
            source.unlink(missing_ok=True)      # the small copy is enough from here on
        return segments, opus

    def _compress(self, job, source, opus):
        """A file can hold more sound than its header says, so what counts is the sound that was really there."""
        if job["source"] != "web":
            return audio.compress(source, opus)
        most = limits.MAX_LECTURE_HOURS * 3600
        audio.compress(source, opus, most + 60)
        real = audio.duration(opus)
        if real > job["seconds"] + 60:
            self.state.set(job["id"], seconds=real)
            why = (f"We can take at most {limits.MAX_LECTURE_HOURS:g} hours, and this recording is longer." if real > most
                   else limits.refusal(self.state, job["owner"], job["address"], 0))
            if why:
                opus.unlink()
                raise CannotUse(why)

    def _cards(self, job, segments, work):
        chunks = cards.chunk(segments)
        self._step(job, "write", len(chunks))
        about = f"{job['course']}: {job['title']}" if job["course"] else job["title"]

        def write(n):
            saved = work / f"cards{n}.json"
            if not saved.exists():
                with CARD_WRITERS:
                    save(saved, json.dumps(cards.propose(self.gw, about, chunks[n]), ensure_ascii=False, indent=1))
            self.state.next_part(job["id"])
            return cards.select(json.loads(saved.read_text(encoding="utf-8")), chunks[n])

        with ThreadPoolExecutor(4) as pool:
            kept, rejected = cards.merge(pool.map(write, range(len(chunks))))
        for reason, n in Counter(r for r, _ in rejected).most_common():
            log.info("[%s] rejected %d: %s", job["name"], n, reason)
        log.info("[%s] %d cards kept, %d rejected", job["name"], len(kept), len(rejected))
        return kept, rejected

    def clip_path(self, job, card):
        # Anki keeps all media in one folder, so names must be unique across lectures.
        return self.work(job) / "clips" / f"lecturedeck_{job['sha1'][:10]}_{int(card.start * 100)}_{int(card.end * 100)}.mp3"

    def _clips(self, kept, opus, work, total):
        (work / "clips").mkdir(exist_ok=True)
        sha = {"sha1": work.name}
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda c: audio.clip(opus, self.clip_path(sha, c), c.start, c.end, total),
                          {self.clip_path(sha, c): c for c in kept}.values()))

    def build_deck(self, job):
        """Built when asked for, so it always has the current title. The caller deletes the file.

        Each call gets its own file, because a download and the Box copy can run together."""
        kept = [cards.Card(**c) for c in self.result(job)["cards"]]
        clips = [self.clip_path(job, c) if c.start is not None else None for c in kept]
        out = self.work(job) / f"deck-{secrets.token_hex(8)}.apkg"
        deck.build(kept, clips, course=job["course"], stem=job["title"], dest=out,
                   source=job["box_id"] or job["sha1"])
        return out

    def archive(self, job):
        """Put the deck, transcript and report in Box. The person does not have to wait for this.

        What Box has taken is written down, so another try sends only what is missing."""
        work, title = self.work(job), safe_name(job["title"])
        web, boxed = job["source"] == "web", json.loads(job["boxed"])
        course = "Web" if web else job["course"]

        def put(kind, folder, name, path):
            if kind not in boxed:
                self.box.upload(folder, name, path)
                boxed.append(kind)
                self.state.set(job["id"], boxed=json.dumps(boxed))

        if web:
            title += f" ({job['id'][:6]})"      # people pick the same titles
            opus = work / "audio.ogg"
            recording = opus if opus.exists() else self.upload_path(job)
            put("source", self.folders["Web uploads"], title + recording.suffix, recording)
        report_file = work / f"report-{job['id']}.md"
        save(report_file, report(job, self.result(job)))
        texts = self.box.ensure_folder(self.folders["Transcripts"], course)
        put("transcript", texts, f"{title}.transcript.md", work / "transcript.md")
        put("report", texts, f"{title}.report.md", report_file)
        apkg = self.build_deck(job)
        try:
            put("deck", self.box.ensure_folder(self.folders["Decks"], course), f"{title}.apkg", apkg)
        finally:
            apkg.unlink()
        self.state.set(job["id"], archived=1)
        if web:
            self.upload_path(job).unlink(missing_ok=True)
        log.info("[%s] deck, transcript and report are in Box", job["name"])


def report(job, result):
    lines = [f"# Report: {job['title']}", "", f"- Source: {job['name']}", f"- Cards kept: {len(result['cards'])}",
             f"- Cards rejected: {len(result['rejected'])}", "",
             "Each kept card has a quote that was found in the transcript. That shows where the card comes "
             "from. It does not prove the card is right, so check anything that looks odd against the clip.", ""]
    if result["rejected"]:
        lines += ["## Rejected", ""] + [f"- {reason}: {' '.join(text.split()) or '(no text)'}"
                                        for reason, text in result["rejected"]]
    loose = [c for c in map(lambda c: cards.Card(**c), result["cards"]) if not cards.answer_is_in_quote(c)]
    if loose:
        lines += ["", "## Kept, but look at these", "", "The answer is not in the quote word for word.", ""]
        lines += [f"- {c.answer}: “{c.quote}”" for c in loose]
    return "\n".join(lines) + "\n"
