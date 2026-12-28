"""The service: watch Box, process new lectures, answer /health and /scan."""
import argparse
import json
import logging
import os
import shutil
import subprocess
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .box import Box
from .gateway import Gateway
from .pipeline import Pipeline
from .state import State

log = logging.getLogger("lecturedeck")
SITE = Path(__file__).resolve().parent.parent / "site"
TYPES = {".html": "text/html; charset=utf-8", ".json": "application/json", ".mp3": "audio/mpeg"}
HOME = Path(os.environ.get("LECTUREDECK_HOME", Path(__file__).resolve().parent.parent))


def lease(duration):
    r = subprocess.run(["sprite-env", "keep-awake", "--for", duration], capture_output=True, text=True)
    if r.returncode:
        log.warning("could not take a keep-awake lease: %s", (r.stderr or r.stdout).strip()[:200])


@contextmanager
def awake():
    """Hold the Sprite awake while there is work, then let it sleep again.

    A running service does not keep a Sprite awake by itself. A lease ends on its
    own, so a crash here cannot leave the Sprite running and billed.
    """
    if not shutil.which("sprite-env"):
        yield
        return
    done = threading.Event()

    def renew():
        while not done.wait(300):
            lease("15m")

    lease("15m")
    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
        lease("1m")       # replaces the longer lease


class Agent:
    def __init__(self, pipeline, interval=60):
        self.pipeline, self.interval = pipeline, interval
        self.wake = threading.Event()
        self.busy, self.last_error = "", ""

    def scan(self):
        """Process everything new. Returns how many lectures were finished."""
        files = self.pipeline.pending()
        if not files:
            return 0
        done = 0
        with awake():
            for f in files:
                self.busy = f.name
                try:
                    done += self.pipeline.process(f)
                finally:
                    self.busy = ""
        return done

    def loop(self):
        while True:
            self.wake.clear()
            try:
                self.scan()
                self.last_error = ""
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                log.error("scan failed: %s", self.last_error)
            self.wake.wait(self.interval)


def server(agent, port):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body):
            self.send(code, "application/json; charset=utf-8", json.dumps(body, ensure_ascii=False, indent=1).encode())

        def send(self, code, kind, data):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path == "/health":
                self.reply(200, {"ok": not agent.last_error, "busy": agent.busy, "error": agent.last_error,
                                 "lectures": agent.pipeline.state.rows()})
            elif path == "/scan":
                if query == "retry=1":
                    agent.pipeline.state.retry_failed()
                agent.wake.set()
                self.reply(202, {"scan": "started", "busy": agent.busy})
            else:
                file = (SITE / (path.strip("/") or "index.html")).resolve()
                if file.is_relative_to(SITE) and file.is_file() and file.suffix in TYPES:
                    self.send(200, TYPES[file.suffix], file.read_bytes())
                else:
                    self.reply(404, {"error": "not found"})

        do_POST = do_GET

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("0.0.0.0", port), Handler)


def main():
    args = argparse.ArgumentParser(prog="agent.main")
    args.add_argument("--once", action="store_true", help="scan one time and exit")
    args = args.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    gateway = Gateway()
    agent = Agent(Pipeline(gateway, Box(gateway), State(HOME / "state.db"), HOME / "work"),
                  int(os.environ.get("POLL_SECONDS", "60")))
    if args.once:
        print(f"{agent.scan()} lecture(s) finished")
        return
    port = int(os.environ.get("PORT", "8080"))
    threading.Thread(target=agent.loop, daemon=True).start()
    log.info("watching Box, serving /health and /scan on port %d", port)
    server(agent, port).serve_forever()


if __name__ == "__main__":
    main()
