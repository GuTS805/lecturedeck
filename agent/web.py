"""The web app: add a lecture, follow it, study the cards, download the deck.

There are no accounts. A random cookie marks the browser, and a lecture is shown
only to the browser that added it.
"""
import hashlib
import ipaddress
import logging
import os
import secrets
import shutil
import threading
import time
from pathlib import Path

from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import audio, limits, notes
from .cards import Card
from .errors import CannotUse
from .pipeline import AUDIO, NOTES, safe_name, suffix, supported

log = logging.getLogger("lecturedeck")

SITE = Path(__file__).resolve().parent.parent / "site"
COOKIE = "lecturedeck"
MAX_BYTES = int(os.environ.get("MAX_UPLOAD_MB", "1500")) * 1024 * 1024
MAX_PART = 4 * 1024 * 1024       # small enough to repeat on a weak mobile connection
MAX_PDF, MAX_TEXT = 20 * 1024 * 1024, 2 * 1024 * 1024
MAX_PDF_PAGES = 300              # read while the browser waits for the reply
OPEN_PER_BROWSER, OPEN_PER_ADDRESS, OPEN_IN_TOTAL = 2, 2, 5       # uploads at the same time
ACTIVE, IDLE = 600, 3600                    # seconds since the last part
KEEP_FREE = 2 * 1024 ** 3                   # disk space that uploads may not touch


def owner(request, needed=True):
    token = request.cookies.get(COOKIE, "")
    if len(token) < 20:
        if needed:
            raise HTTPException(404, "We could not find that lecture in this browser.")
        return ""
    return hashlib.sha256(token.encode()).hexdigest()


def address(request):
    """A mark for the visitor's connection, or "" when the proxy does not tell. The address itself is not kept."""
    ip = request.headers.get("fly-client-ip") or request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
    try:
        if ipaddress.ip_address(ip).version == 6:       # one connection has a whole /64 to pick addresses from
            ip = str(ipaddress.ip_network(f"{ip}/64", strict=False))
    except ValueError:
        pass
    return hashlib.sha256(f"lecturedeck {ip}".encode()).hexdigest()[:16] if ip else ""


def largest(name):
    return {".pdf": MAX_PDF}.get(suffix(name), MAX_TEXT) if suffix(name) in NOTES else MAX_BYTES


def public(job):
    return {k: job[k] for k in ("id", "title", "status", "step", "part", "parts", "seconds", "cards", "created")} | {
        "kind": "audio" if suffix(job["name"]) in AUDIO else "notes",
        # Only messages written for people are passed on. Technical ones stay in the log.
        "error": "" if job["status"] != "failed" else job["error"] if job["error"].startswith("We ")
        else "Something went wrong on our side. Please try again."}


def card_json(card, n):
    return {"cloze": card.type == "cloze", "question": card.question, "answer": card.answer, "extra": card.extra,
            "quote": card.quote, "where": card.where, "at": card.start, "clip": n if card.start is not None else None}


def create_app(scheduler):
    pipeline, state = scheduler.pipeline, scheduler.state
    opening, accepting = threading.Lock(), threading.Lock()

    def mine(request, *statuses):
        job = state.get(request.path_params["id"])
        if not job or job["source"] != "web" or not secrets.compare_digest(job["owner"], owner(request)):
            raise HTTPException(404, "We could not find that lecture in this browser.")
        if statuses and job["status"] not in statuses:
            raise HTTPException(409, "That lecture is not ready for this yet.")
        return job

    def make_room(me, size, where):
        """Keep open uploads few and the disk from filling up."""
        for old in state.uploads(owner=me)[:-(OPEN_PER_BROWSER - 1)]:
            pipeline.drop_upload(old)
        active = [u for u in state.uploads() if u["updated"] > time.time() - ACTIVE]
        if where and sum(u["address"] == where for u in active) >= OPEN_PER_ADDRESS:
            raise HTTPException(429, "Other files are being added from your connection right now. "
                                     "Please try again in a few minutes.")
        if len(active) >= OPEN_IN_TOTAL:
            raise HTTPException(503, "Many people are adding lectures right now. Please try again in a few minutes.")
        need = size + sum(u["size"] for u in active) + KEEP_FREE
        if shutil.disk_usage(pipeline.home).free < need:
            for old in state.uploads(before=time.time() - IDLE):
                pipeline.drop_upload(old)
            if shutil.disk_usage(pipeline.home).free < need:
                log.error("not enough disk space for an upload of %d MB", size // 1024 // 1024)
                raise HTTPException(503, "LectureDeck is out of space right now. Please try again later.")

    def open_upload(me, name, size, where):
        with opening:
            make_room(me, size, where)
            return state.create("web", name, owner=me, address=where, title=safe_name(Path(name).stem.replace("_", " ")),
                                size=size, status="uploading")

    async def start_upload(request):
        body = await request.json()
        name, size = str(body.get("name", ""))[-200:], body.get("size")
        if not supported(name):
            raise HTTPException(415, "We cannot read this kind of file. Use a recording, a video, a PDF or a text file.")
        if not isinstance(size, int) or size <= 0:
            raise HTTPException(400, "This file is empty.")
        if size > largest(name):
            raise HTTPException(413, f"This file is too big. The limit is {largest(name) // 1024 // 1024} MB.")
        token = request.cookies.get(COOKIE, "")
        if len(token) < 20:
            token = secrets.token_urlsafe(32)
        me = hashlib.sha256(token.encode()).hexdigest()
        job = await run_in_threadpool(open_upload, me, name, size, address(request))
        response = JSONResponse({"id": job["id"], "part": MAX_PART}, 201)
        response.set_cookie(COOKIE, token, max_age=400 * 86400, httponly=True, samesite="lax",
                            secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
        return response

    async def upload_part(request):
        """Parts arrive in order. A repeated part is harmless: the reply says how much we have."""
        job = mine(request, "uploading")
        path = pipeline.upload_path(job)
        path.parent.mkdir(exist_ok=True)
        body = b""
        async for piece in request.stream():
            body += piece
            if len(body) > MAX_PART:
                raise HTTPException(413, "That part is too big.")
        have = path.stat().st_size if path.exists() else 0
        try:
            offset = int(request.query_params["offset"])
        except (KeyError, ValueError):
            raise HTTPException(400, "The offset is missing.") from None
        if offset == have and have + len(body) <= job["size"]:
            with open(path, "ab") as out:
                out.write(body)
            have += len(body)
            state.set(job["id"])
        return JSONResponse({"have": have})

    def finish_upload(request):
        job = mine(request)
        if job["status"] != "uploading":
            return JSONResponse(public(job))
        path = pipeline.upload_path(job)
        if not path.exists() or path.stat().st_size != job["size"]:
            raise HTTPException(409, "The upload did not finish. Please add the file again.")

        def refuse(code, why):
            pipeline.drop_upload(job)
            raise HTTPException(code, why)

        try:
            seconds = (audio.speech_seconds(path) if suffix(job["name"]) in AUDIO
                       else limits.notes_seconds(notes.read(path, MAX_PDF_PAGES)))
        except CannotUse as e:
            refuse(415, str(e))
        except (RuntimeError, ValueError):
            refuse(415, "We could not find any sound in this file.")
        if seconds > limits.MAX_LECTURE_HOURS * 3600:
            refuse(413, f"This is too long. The limit is {limits.MAX_LECTURE_HOURS:g} hours of speech, "
                        f"or about {limits.MAX_LECTURE_HOURS * 3600 * limits.WORDS_PER_SECOND:,.0f} words of notes.")
        with open(path, "rb") as fh:
            sha1 = hashlib.file_digest(fh, "sha1").hexdigest()
        with accepting:         # two uploads that finish together must not both take the last hour
            why = limits.refusal(state, job["owner"], job["address"], seconds)
            if not why:
                state.set(job["id"], status="queued", sha1=sha1, seconds=seconds)
        if why:
            refuse(429, why)
        scheduler.add(job["id"])
        return JSONResponse(public(state.get(job["id"])))

    def lectures(request):
        me = owner(request, needed=False)
        return JSONResponse([public(j) for j in state.of_owner(me)] if me else [])

    def lecture(request):
        job = mine(request)
        out = public(job)
        if job["status"] == "ready":
            out["deck"] = [card_json(Card(**c), n) for n, c in enumerate(pipeline.result(job)["cards"])]
        return JSONResponse(out)

    async def rename(request):
        job = mine(request)
        title = safe_name(str((await request.json()).get("title", "")))
        state.set(job["id"], title=title)
        return JSONResponse({"title": title})

    def retry(request):
        job = mine(request, "failed")
        if job["error"].startswith("We "):
            raise HTTPException(409, job["error"])
        state.set(job["id"], status="queued", error="")
        scheduler.add(job["id"])
        return JSONResponse(public(state.get(job["id"])))

    def clip(request):
        job = mine(request, "ready")
        found = pipeline.result(job)["cards"]
        n = request.path_params["n"]
        if n >= len(found) or found[n]["start"] is None:
            raise HTTPException(404, "There is no clip for this card.")
        return FileResponse(pipeline.clip_path(job, Card(**found[n])), media_type="audio/mpeg",
                            headers={"Cache-Control": "private, max-age=86400"})

    def download(request):
        job = mine(request, "ready")
        deck = pipeline.build_deck(job)
        return FileResponse(deck, media_type="application/octet-stream", filename=safe_name(job["title"]) + ".apkg",
                            background=BackgroundTask(deck.unlink))

    def health(request):
        return JSONResponse({"ok": True})

    def problem(request, e):
        return JSONResponse({"error": e.detail}, e.status_code)

    return Starlette(
        routes=[
            Route("/api/uploads", start_upload, methods=["POST"]),
            Route("/api/uploads/{id}", upload_part, methods=["PUT"]),
            Route("/api/uploads/{id}/finish", finish_upload, methods=["POST"]),
            Route("/api/lectures", lectures),
            Route("/api/lectures/{id}", lecture),
            Route("/api/lectures/{id}", rename, methods=["PATCH"]),
            Route("/api/lectures/{id}/retry", retry, methods=["POST"]),
            Route("/api/lectures/{id}/clips/{n:int}", clip),
            Route("/api/lectures/{id}/deck", download),
            Route("/api/health", health),
            Mount("/", StaticFiles(directory=SITE, html=True)),
        ],
        exception_handlers={HTTPException: problem},
        middleware=[Middleware(SafeHeaders)])


class SafeHeaders:
    HEADERS = [(b"content-security-policy", b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                            b"media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"),
               (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"same-origin")]

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def add(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *self.HEADERS]}
            await send(message)
        await self.app(scope, receive, add if scope["type"] == "http" else send)
