"""Starts everything: the web app, the workers, and a private control port."""
import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import uvicorn

from .box import Box
from .gateway import Gateway
from .pipeline import Pipeline
from .scheduler import Scheduler
from .state import State
from .web import create_app

log = logging.getLogger("lecturedeck")
HOME = Path(os.environ.get("LECTUREDECK_HOME", Path(__file__).resolve().parent.parent))


def control(scheduler, port):
    """/status and /scan for the owner. Listens only inside the Sprite, never on the web address."""
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body):
            data = json.dumps(body, ensure_ascii=False, indent=1).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path == "/status":
                self.reply(200, {"ok": not scheduler.last_error, "error": scheduler.last_error,
                                 "jobs": scheduler.state.recent()})
            elif path == "/scan":
                if query == "retry=1":
                    scheduler.state.retry_failed()
                scheduler.wake.set()
                self.reply(202, {"scan": "started"})
            else:
                self.reply(404, {"error": "try /status or /scan"})

        do_POST = do_GET

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    gateway = Gateway()
    scheduler = Scheduler(Pipeline(gateway, Box(gateway), State(HOME / "state.db"), HOME),
                          interval=int(os.environ.get("POLL_SECONDS", "60")))
    scheduler.start()
    threading.Thread(target=control(scheduler, int(os.environ.get("CONTROL_PORT", "8081"))).serve_forever, daemon=True).start()
    port = int(os.environ.get("PORT", "8080"))
    log.info("web app on port %d, watching Box", port)
    uvicorn.run(create_app(scheduler), host="0.0.0.0", port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
