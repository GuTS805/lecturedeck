"""The web app over real HTTP, with the stand-in gateway behind it."""
import threading
import time
import zipfile

import pytest
import requests
import uvicorn

from agent import web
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


def test_friendly_refusals(site, tmp_path, monkeypatch):
    _, _, base = site
    me = requests.Session()
    assert add(base, me, "photo.jpg", b"x").status_code == 415
    assert add(base, me, "empty.mp3", b"").status_code == 400
    assert me.post(f"{base}/api/uploads", json={"name": "a.mp3", "size": web.MAX_BYTES + 1}).status_code == 413
    assert "sound" in add(base, me, "fake.mp3", b"not audio at all").json()["error"]
    short = wait(base, me, add(base, me, "short.txt", b"only a few words").json()["id"])
    assert short["status"] == "failed" and short["error"].startswith("We found almost no text")
    monkeypatch.setattr(web, "VISITOR_HOURS", 0.18)        # 648 s, of which the notes used 600
    monkeypatch.setattr(web, "TOTAL_HOURS", 1)
    assert "today's limit" in add(base, me, "b.txt", b"x " * 40).json()["error"]
    monkeypatch.setattr(web, "TOTAL_HOURS", 0.2)
    assert "full for today" in add(base, requests.Session(), "b.txt", b"x " * 40).json()["error"]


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
