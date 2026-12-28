"""The whole agent against a local stand-in for the gateway, with real ffmpeg."""
import hashlib
import json
import re
import sqlite3
import subprocess
import threading
import time
import zipfile
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent import llm
from agent.box import Box
from agent.gateway import Gateway, GatewayError
from agent.pipeline import Pipeline
from agent.scheduler import Scheduler
from agent.state import State
from conftest import FIXTURES, raw


class Fake:
    def __init__(self, reply):
        self.reply, self.calls, self.fail_upload, self.auth_seen, self.busy_models = reply, [], False, False, ()
        self.slow_model = None
        self.nodes = {"0": {"id": "0", "type": "folder", "name": "root", "parent": None}}
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def out(self, body, code=200):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_one(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.auth_seen |= "Authorization" in self.headers
                self.out(*fake.route(self, body))
            do_GET = do_POST = handle_one

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1/gateway"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, parent, name, data=None):
        nid = str(len(self.nodes))
        self.nodes[nid] = {"id": nid, "name": name, "parent": parent, "type": "folder" if data is None else "file",
                           "data": data, "versions": 1}
        return nid

    def path(self, *names):
        at = "0"
        for n in names:
            at = next(k for k, v in self.nodes.items() if v["parent"] == at and v["name"] == n)
        return self.nodes[at]

    def route(self, h, body):
        path = h.path.split("?")[0].removeprefix("/v1/gateway")
        self.calls.append(path)
        if path == "/list":
            return {"connections": [{"gateway_base_url": f"{self.base}/{p}/conn_{p}"} for p in ("box", "deepgram", "gemini")]},
        if path.startswith("/deepgram"):
            assert body[:4] == b"OggS"
            return self.reply,
        if path.startswith("/gemini"):
            if self.slow_model and self.slow_model in path:
                time.sleep(5)
            if any(m in path for m in self.busy_models):
                return {"error": "high demand"}, 503
            cards = [raw(), raw(quote="this sentence was never spoken by anybody at all"),
                     raw(type="basic", text="", front="OS: what does banker's algorithm check?", back="A safe state.",
                         quote="grants a request only if the system stays in a safe state")]
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({"cards": cards})}]}}]},
        path = path.removeprefix("/box/conn_box")
        if m := re.fullmatch(r"/2\.0/folders/(\d+)/items", path):
            entries = [{"id": n["id"], "name": n["name"], "type": n["type"],
                        **({"size": len(n["data"]), "sha1": hashlib.sha1(n["data"]).hexdigest()} if n["type"] == "file" else {})}
                       for n in self.nodes.values() if n["parent"] == m[1]]
            return {"entries": entries, "total_count": len(entries)},
        if path == "/2.0/folders":
            b = json.loads(body)
            return {"id": self.add(b["parent"]["id"], b["name"])}, 201
        if h.command == "GET" and (m := re.fullmatch(r"/2\.0/files/(\d+)/content", path)):
            a, b = map(int, re.findall(r"\d+", h.headers["Range"]))
            return self.nodes[m[1]]["data"][a:b + 1], 206
        if m := re.fullmatch(r"/upload/files/(?:(\d+)/)?content", path):
            if self.fail_upload:
                return {"error": "down"}, 503
            msg = BytesParser().parsebytes(b"Content-Type: " + h.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
            meta, file = [p.get_payload(decode=True) for p in msg.get_payload()]
            meta = json.loads(meta)
            if m[1]:
                self.nodes[m[1]]["data"] = file
                self.nodes[m[1]]["versions"] += 1
                nid = m[1]
            else:
                nid = self.add(meta["parent"]["id"], meta["name"], file)
            return {"entries": [{"id": nid}]}, 201
        return {"error": path}, 404


class Agent(Scheduler):
    """The real scheduler, with its queue worked through in the test's own thread."""

    def round(self):
        self.scan()
        done = 0
        while not self.queue.empty():
            job_id = self.queue.get()
            self.process(job_id)
            self.inside.discard(job_id)
            done += self.state.get(job_id)["status"] == "ready"
        return done


@pytest.fixture
def world(tmp_path, reply):
    fake = Fake(reply)
    gw = Gateway(base=fake.base, sleep=lambda s: None)
    pipe = Pipeline(gw, Box(gw), State(tmp_path / "state.db"), tmp_path)
    course = fake.add(pipe.folders["Inbox"], "OS")
    yield fake, pipe, Agent(pipe), course
    fake.server.shutdown()
    pipe.state.db.close()


def recording(tmp_path, freq=440):
    out = tmp_path / "in.m4a"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=40",
                    str(out)], check=True)
    return out.read_bytes()


def paid(fake, service):
    return sum(c.startswith("/" + service) for c in fake.calls)


def test_recording_to_deck_and_versions(world, tmp_path):
    fake, pipe, agent, course = world
    fid = fake.add(course, "L07.m4a", recording(tmp_path))
    fake.add(course, "photo.jpg", b"not a lecture")
    assert agent.round() == 1
    node = fake.path("LectureDeck", "Decks", "OS", "L07.apkg")
    (tmp_path / "d.apkg").write_bytes(node["data"])
    with zipfile.ZipFile(tmp_path / "d.apkg") as z:
        media = json.loads(z.read("media"))
        assert len(media) == 2 and all(len(z.read(k)) > 20_000 for k in media)
    assert "**00:0" in fake.path("LectureDeck", "Transcripts", "OS", "L07.transcript.md")["data"].decode()
    assert "quote not in transcript" in fake.path("LectureDeck", "Transcripts", "OS", "L07.report.md")["data"].decode()
    job = pipe.state.recent()[0]
    assert (job["status"], job["cards"], job["rejected"], job["archived"]) == ("ready", 2, 1, 1)
    assert not fake.auth_seen

    assert agent.round() == 0                          # same recording: nothing to do
    fake.nodes[fid]["data"] = recording(tmp_path, 880)
    assert agent.round() == 1                          # new recording: a new version of the same deck
    assert node["versions"] == 2


def test_box_failure_does_not_hold_back_the_deck_or_cost_twice(world, tmp_path):
    fake, pipe, agent, course = world
    fake.add(course, "L08.m4a", recording(tmp_path))
    fake.fail_upload = True
    assert agent.round() == 1
    assert pipe.state.recent()[0]["archived"] == 0
    uploads = paid(fake, "box/conn_box/upload")
    agent.round()
    assert paid(fake, "box/conn_box/upload") == uploads       # not again before the wait is over
    fake.fail_upload = False
    pipe.state.set(pipe.state.recent()[0]["id"], next_archive=0)
    agent.round()
    assert pipe.state.recent()[0]["archived"] == 1
    assert (paid(fake, "deepgram"), paid(fake, "gemini")) == (1, 1)


def test_crash_continues_from_the_last_step(world, tmp_path):
    fake, pipe, agent, course = world
    fake.add(course, "L11.m4a", recording(tmp_path))
    fake.busy_models = ("gemini",)
    assert agent.round() == 0
    job = pipe.state.recent()[0]
    assert job["status"] == "failed" and "busy" in job["error"]
    pipe.state.set(job["id"], status="working")        # as if the machine had stopped in the middle
    pipe.state.db.close()
    pipe.state = agent.state = State(tmp_path / "state.db")
    fake.busy_models = ()
    assert agent.round() == 1
    assert paid(fake, "deepgram") == 1


def test_unusable_file_is_not_tried_again(world):
    fake, pipe, agent, course = world
    fake.add(course, "scan.txt", b"too little text")
    for _ in range(3):
        assert agent.round() == 0
    job = pipe.state.recent()[0]
    assert job["status"] == "failed" and job["error"].startswith("We found almost no text")
    assert paid(fake, "gemini") == 0


def test_notes_become_a_deck_without_audio(world):
    fake, pipe, agent, course = world
    fake.add(course, "L07.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    assert agent.round() == 1
    assert fake.path("LectureDeck", "Decks", "OS", "L07-notes.apkg")


def test_missing_connector_is_named(world):
    with pytest.raises(GatewayError, match="pinecone"):
        world[1].gw.base_url("pinecone")


def test_long_recording_and_large_file_go_in_parts(world, tmp_path, monkeypatch):
    fake, pipe, agent, course = world
    monkeypatch.setattr("agent.transcribe.MAX_SECONDS", 30)
    monkeypatch.setattr("agent.transcribe.CHUNK", 20)
    monkeypatch.setattr("agent.box.PART", 100_000)
    data = recording(tmp_path)
    fake.add(course, "L09.m4a", data)
    assert agent.round() == 1
    assert paid(fake, "deepgram") == 2
    assert sum(c.startswith("/box/conn_box/2.0/files/") for c in fake.calls) == -(-len(data) // 100_000) > 1
    text = fake.path("LectureDeck", "Transcripts", "OS", "L09.transcript.md")["data"].decode()
    assert "**00:01** Good" in text and "**00:21** Good" in text      # second part is shifted by 20 s


def test_busy_model_is_replaced_by_the_next(world):
    fake, pipe, agent, course = world
    fake.busy_models = ("gemini-4-hydrogen",)
    fake.add(course, "L10.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    assert agent.round() == 1
    assert [c.split("/")[-1] for c in fake.calls if c.startswith("/gemini")] == [
        "gemini-4-hydrogen:generateContent", "gemini-helium:generateContent"]


def test_silent_model_is_overtaken(world, monkeypatch):
    fake, pipe, agent, course = world
    monkeypatch.setattr("agent.llm.HEDGE_AFTER", 0.2)
    fake.slow_model = "gemini-4-hydrogen"
    fake.add(course, "L12.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    began = time.time()
    assert agent.round() == 1
    assert time.time() - began < 3


def test_older_job_file_gets_the_new_columns(tmp_path):
    db = sqlite3.connect(tmp_path / "old.db")
    db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, source TEXT, status TEXT, archived INTEGER, name TEXT, created REAL)")
    db.execute("INSERT INTO jobs VALUES ('1', 'web', 'ready', 0, 'L1.m4a', 1)")
    db.commit()
    db.close()
    for _ in range(2):
        state = State(tmp_path / "old.db")
        assert [(j["name"], j["boxed"], j["archive_tries"]) for j in state.unarchived()] == [("L1.m4a", "[]", 0)]
        state.db.close()


def test_weaker_model_is_the_last_resort(world):
    fake, pipe, agent, course = world
    fake.busy_models = ("gemini-4-hydrogen", "gemini-helium")
    fake.add(course, "L13.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    assert agent.round() == 1
    asked = [c.split("/")[-1].split(":")[0] for c in fake.calls if c.startswith("/gemini")]
    assert asked == ["gemini-4-hydrogen", "gemini-helium"] * 4 + ["gemini-3.5-flash-lite"]


def test_box_copy_sends_only_what_is_missing_and_gives_up(world, tmp_path, monkeypatch):
    fake, pipe, agent, course = world
    sent, upload = [], pipe.box.upload

    def flaky(folder, name, path):
        sent.append(name)
        if name.endswith(".apkg"):
            raise GatewayError("quota", 403)
        return upload(folder, name, path)
    monkeypatch.setattr(pipe.box, "upload", flaky)
    monkeypatch.setattr("agent.state.ARCHIVE_WAIT", (0,))
    fake.add(course, "L14.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    for _ in range(10):
        agent.round()
    assert len([n for n in sent if n.endswith(".md")]) == 2 and len([n for n in sent if n.endswith(".apkg")]) == 6
    pipe.state.retry_failed()
    monkeypatch.setattr(pipe.box, "upload", upload)
    agent.round()
    assert pipe.state.recent()[0]["archived"] == 1


def test_only_real_work_keeps_the_sprite_awake(world):
    fake, pipe, agent, course = world
    leases = []
    agent.awake.on, agent.awake._lease = True, leases.append
    agent.scan()
    assert leases == []                                # looking into Box must let the Sprite sleep
    fake.add(course, "L15.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    fake.fail_upload = True
    agent.round()
    pipe.state.set(pipe.state.recent()[0]["id"], next_archive=0)
    agent.scan()
    assert leases == ["15m", "1m"]


def test_folder_made_by_somebody_else_a_moment_ago(world, monkeypatch):
    fake, pipe, _, _ = world
    there = fake.add("0", "Web")
    monkeypatch.setattr(pipe.box, "items", lambda _: [])
    route = fake.route
    fake.route = lambda h, body: (({"context_info": {"conflicts": [{"id": there}]}}, 409) if h.path.endswith("/2.0/folders")
                                  else route(h, body))
    assert pipe.box.ensure_folder("0", "Web") == there


def gemini(fake, replies):
    """Let each model answer with (body, status) from `replies`."""
    route = fake.route
    fake.route = lambda h, body: next((r for m, r in replies.items() if m in h.path), None) or route(h, body)


def test_empty_reply_does_not_win(world):
    fake, _, agent, course = world
    gemini(fake, {"hydrogen": ({"candidates": [{"finishReason": "MAX_TOKENS"}]}, 200)})
    fake.add(course, "L16.txt", (FIXTURES / "notes_sample.txt").read_bytes())
    assert agent.round() == 1


def test_refused_request_is_not_repeated(world):
    fake, pipe, _, _ = world
    asked = []
    pipe.gw.sleep = asked.append
    gemini(fake, {m: ({"error": "bad field"}, 400) for m in ("hydrogen", "helium", "flash-lite")})
    with pytest.raises(GatewayError, match="400"):
        llm.ask_json(pipe.gw, "x", {})
    assert asked == []
