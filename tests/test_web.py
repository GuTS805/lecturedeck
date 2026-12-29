"""The web app over real HTTP, with the stand-in gateway behind it."""
import io
import threading
import time
import zipfile

import pytest
import requests
import uvicorn
from pypdf import PdfWriter

from agent import limits, web
from agent.errors import CannotUse
from agent.scheduler import Scheduler
from conftest import FIXTURES
from test_pipeline import paid, recording, world  # noqa: F401


@pytest.fixture
def site(world):
    fake, pipe, _, _ = world
    scheduler = Scheduler(pipe, interval=3600, pause=0)
    scheduler.start()
    server = uvicorn.Server(uvicorn.Config(web.create_app(scheduler), port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    yield fake, pipe, f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    scheduler.queue.join()


def add(base, who, name, data, part=100_000):
    r = who.post(f"{base}/api/uploads", json={"name": name, "size": len(data)})
    if not r.ok:
        return r
    url, have = f"{base}/api/uploads/{r.json()['id']}", 0
    while have < len(data):
        have = who.put(f"{url}?offset={have}", data=data[have:have + part]).json()["have"]
    return who.post(f"{url}/finish")


def wait(base, who, job_id):
    for _ in range(300):
        found = who.get(f"{base}/api/lectures/{job_id}").json()
        if found["status"] in ("ready", "failed"):
            return found
        time.sleep(0.05)
    raise AssertionError(found)


def test_from_upload_to_deck(site, tmp_path):
    fake, pipe, base = site
    me = requests.Session()
    r = add(base, me, "my_lecture 7.m4a", recording(tmp_path))
    assert r.status_code == 200, r.text
    done = wait(base, me, r.json()["id"])
    assert (done["status"], done["title"], len(done["deck"])) == ("ready", "my lecture 7", 2)
    url = f"{base}/api/lectures/{done['id']}"
    clip = me.get(f"{url}/clips/0", headers={"Range": "bytes=0-99"})
    assert clip.status_code == 206 and len(clip.content) == 100

    assert me.patch(url, json={"title": 'Deadlocks / "OS"'}).json() == {"title": "Deadlocks OS"}
    got = me.get(f"{url}/deck")
    assert "Deadlocks%20OS.apkg" in got.headers["Content-Disposition"]
    (tmp_path / "x.apkg").write_bytes(got.content)
    assert "collection.anki2" in zipfile.ZipFile(tmp_path / "x.apkg").namelist()

    pipe.state.db.execute("SELECT 1")
    for _ in range(100):
        if pipe.state.get(done["id"])["archived"]:
            break
        time.sleep(0.05)
    names = {n["name"] for n in fake.nodes.values() if n["type"] == "file"}
    assert any(n.endswith(".ogg") for n in names) and any(n.endswith(".apkg") for n in names)
    assert not list((tmp_path / "uploads").iterdir())       # the large original is gone


def test_a_lecture_is_only_shown_to_the_browser_that_added_it(site):
    _, _, base = site
    me, other = requests.Session(), requests.Session()
    notes = (FIXTURES / "notes_sample.txt").read_bytes()
    mine = add(base, me, "a.txt", notes).json()["id"]
    wait(base, me, mine)
    add(base, other, "b.txt", notes)
    for who in (other, requests.Session()):
        for path in ("", "/deck", "/clips/0"):
            assert who.get(f"{base}/api/lectures/{mine}{path}").status_code == 404
        assert who.patch(f"{base}/api/lectures/{mine}", json={"title": "x"}).status_code == 404
    assert [x["id"] for x in me.get(f"{base}/api/lectures").json()] == [mine]
    assert requests.get(f"{base}/api/lectures").json() == []


def test_same_recording_is_paid_for_once(site, tmp_path):
    fake, _, base = site
    data = recording(tmp_path)
    for _ in range(2):
        who = requests.Session()
        assert wait(base, who, add(base, who, "x.m4a", data).json()["id"])["status"] == "ready"
    assert (paid(fake, "deepgram"), paid(fake, "gemini")) == (1, 1)


def test_repeated_and_missing_parts(site):
    _, _, base = site
    me, data = requests.Session(), (FIXTURES / "notes_sample.txt").read_bytes()
    url = f"{base}/api/uploads/" + me.post(f"{base}/api/uploads", json={"name": "a.txt", "size": len(data)}).json()["id"]
    assert me.put(f"{url}?offset=0", data=data[:50]).json() == {"have": 50}
    assert me.put(f"{url}?offset=0", data=data[:50]).json() == {"have": 50}
    assert me.put(f"{url}?offset=90", data=data[90:]).json() == {"have": 50}
    assert me.post(f"{url}/finish").status_code == 409
    assert me.put(f"{url}?offset=50", data=data[50:] + b"extra").json() == {"have": 50}
    me.put(f"{url}?offset=50", data=data[50:])
    assert me.post(f"{url}/finish").status_code == 200


def test_friendly_refusals(site):
    _, pipe, base = site
    me = requests.Session()
    assert add(base, me, "photo.jpg", b"x").status_code == 415
    assert add(base, me, "empty.mp3", b"").status_code == 400
    assert me.post(f"{base}/api/uploads", json={"name": "a.mp3", "size": web.MAX_BYTES + 1}).status_code == 413
    assert "sound" in add(base, me, "fake.mp3", b"not audio at all").json()["error"]
    assert add(base, me, "short.txt", b"only a few words").json()["error"].startswith("We found almost no text")
    assert add(base, me, "broken.pdf", b"%PDF-1.4 nothing here").json()["error"].startswith("We could not open this PDF")
    assert not list((pipe.home / "uploads").iterdir()) and not pipe.state.recent()      # nothing refused stays behind


def test_daily_limits(site, monkeypatch):
    _, _, base = site
    me, text = requests.Session(), b"x " * 40
    who = {"X-Forwarded-For": "6.6.6.6, 1.2.3.4"}           # the proxy adds the last one, the visitor can fake the rest
    me.headers.update(who)
    assert add(base, me, "a.txt", text).status_code == 200                       # ten minutes
    monkeypatch.setattr(limits, "VISITOR_HOURS", 0.18)
    assert "from you today" in add(base, me, "b.txt", text).json()["error"]
    monkeypatch.setattr(limits, "VISITOR_HOURS", 4)
    monkeypatch.setattr(limits, "ADDRESS_HOURS", 0.18)
    fresh = requests.Session()                                                    # a new cookie, the same connection
    fresh.headers["X-Forwarded-For"] = "7.7.7.7, 1.2.3.4"
    assert "from you today" in add(base, fresh, "b.txt", text).json()["error"]
    monkeypatch.setattr(limits, "TOTAL_HOURS", 0.2)
    assert "full for today" in add(base, requests.Session(), "b.txt", text).json()["error"]


def test_long_notes_cost_what_they_are(site):
    fake, pipe, base = site
    me = requests.Session()
    assert "too long" in add(base, me, "big.txt", b"word " * 60_000).json()["error"]
    assert "too long" in add(base, me, "nospaces.txt", (b"x" * 5000 + b"\n") * 40 + b"a b " * 20).json()["error"]
    assert me.post(f"{base}/api/uploads", json={"name": "a.txt", "size": web.MAX_TEXT + 1}).status_code == 413
    add(base, me, "hour.txt", b"word " * 8400)
    assert round(pipe.state.recent()[0]["seconds"]) == 3600
    assert paid(fake, "deepgram") == 0


def test_open_uploads_cannot_fill_the_disk(site, monkeypatch):
    _, pipe, base = site
    ask = lambda who, size=1000: who.post(f"{base}/api/uploads", json={"name": "a.mp3", "size": size})
    me = requests.Session()
    first = ask(me).json()["id"]
    me.put(f"{base}/api/uploads/{first}?offset=0", data=b"x")
    for _ in range(3):
        assert ask(me).status_code == 201
    assert len(pipe.state.uploads()) == 2 and not list((pipe.home / "uploads").iterdir())      # the oldest made room
    for _ in range(3):
        assert ask(requests.Session()).status_code == 201
    assert ask(requests.Session()).status_code == 503
    pipe.state._run("UPDATE jobs SET updated=updated-7200")                       # abandoned ones do not block others
    assert ask(requests.Session()).status_code == 201
    monkeypatch.setattr(web, "KEEP_FREE", 10 ** 18)
    assert "out of space" in ask(requests.Session()).json()["error"]
    assert len(pipe.state.uploads()) == 1


def test_one_connection_cannot_hold_every_upload(site):
    _, _, base = site
    def ask(ip):
        return requests.post(f"{base}/api/uploads", json={"name": "a.mp3", "size": 9}, headers={"Fly-Client-IP": ip}).status_code
    assert [ask("1.2.3.4") for _ in range(3)] == [201, 201, 429]
    assert [ask(f"2001:db8:0:1::{n}") for n in range(1, 4)] == [201, 201, 429]     # the same connection in IPv6
    assert ask("5.6.7.8") == 201


def test_pdf_with_too_many_pages(site, monkeypatch):
    _, pipe, base = site
    pdf = PdfWriter()
    for _ in range(4):
        pdf.add_blank_page(100, 100)
    out = io.BytesIO()
    pdf.write(out)
    monkeypatch.setattr(web, "MAX_PDF_PAGES", 3)
    assert "at most 3 pages" in add(base, requests.Session(), "a.pdf", out.getvalue()).json()["error"]
    monkeypatch.setattr(web, "MAX_PDF_PAGES", 4)
    assert "almost no text" in add(base, requests.Session(), "a.pdf", out.getvalue()).json()["error"]


def test_failed_lectures_do_not_keep_their_files(site, tmp_path, monkeypatch):
    fake, pipe, base = site
    me, files = requests.Session(), lambda: list((pipe.home / "uploads").iterdir())
    def silence(*a):
        raise CannotUse("We could not hear any speech in this recording.")
    with monkeypatch.context() as m:
        m.setattr("agent.pipeline.transcribe.transcribe", silence)
        lost = add(base, me, "a.m4a", recording(tmp_path)).json()["id"]
        assert wait(base, me, lost)["status"] == "failed"
        for _ in range(100):
            if not files():
                break
            time.sleep(0.02)
        assert not files() and me.post(f"{base}/api/lectures/{lost}/retry").status_code == 409

    fake.busy_models = ("gemini",)
    job = add(base, me, "a.txt", (FIXTURES / "notes_sample.txt").read_bytes()).json()["id"]
    assert "try again" in wait(base, me, job)["error"]
    scheduler = Scheduler(pipe)
    scheduler.scan()
    assert len(files()) == 1                                    # another try is still possible
    pipe.state._run("UPDATE jobs SET updated=updated-90000")
    scheduler.scan()
    assert not files() and "add it again" in wait(base, me, job)["error"]


def test_header_that_hides_the_real_length(site, tmp_path, monkeypatch):
    _, pipe, base = site
    monkeypatch.setattr(web.audio, "speech_seconds", lambda path: 5)
    monkeypatch.setattr("agent.pipeline.limits.MAX_LECTURE_HOURS", 30 / 3600)
    real = pipe._compress.__func__.__globals__["audio"].duration
    monkeypatch.setattr("agent.pipeline.audio.duration", lambda p: real(p) + 60)
    me = requests.Session()
    found = wait(base, me, add(base, me, "a.m4a", recording(tmp_path)).json()["id"])
    assert found["status"] == "failed" and "this recording is longer" in found["error"] and found["seconds"] > 90


def test_technical_errors_stay_private(site):
    fake, _, base = site
    fake.busy_models = ("gemini",)
    me = requests.Session()
    job = add(base, me, "a.txt", (FIXTURES / "notes_sample.txt").read_bytes()).json()["id"]
    assert wait(base, me, job)["error"] == "Something went wrong on our side. Please try again."
    fake.busy_models = ()
    me.post(f"{base}/api/lectures/{job}/retry")
    assert wait(base, me, job)["status"] == "ready"


def test_web_address_serves_the_app_and_nothing_private(site):
    _, _, base = site
    home = requests.get(base + "/")
    assert "LectureDeck" in home.text and "script" not in home.headers["Content-Security-Policy"]
    assert all(requests.get(f"{base}/clips/{c['clip']}").ok for c in requests.get(base + "/cards.json").json()[::10])
    for path in ("/status", "/scan", "/state.db", "/%2e%2e/state.db", "/..%2fagent/main.py", "/clips"):
        assert requests.get(base + path).status_code == 404, path
