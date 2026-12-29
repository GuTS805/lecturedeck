"""One queue for lectures from Box and from the web page, worked through by a few threads."""
import logging
import queue
import shutil
import subprocess
import threading
import time

from .errors import CannotUse

log = logging.getLogger("lecturedeck")
TRIES = 3


class Awake:
    """Keeps the Sprite awake while there is work, then lets it sleep again.

    A lease ends on its own, so a crash cannot leave the Sprite running and billed.
    """

    def __init__(self):
        self.count, self.lock, self.on = 0, threading.Lock(), bool(shutil.which("sprite-env"))
        if self.on:
            threading.Thread(target=self._renew, daemon=True).start()

    def _lease(self, duration):
        try:
            subprocess.run(["sprite-env", "keep-awake", "--for", duration], capture_output=True, text=True,
                           timeout=10, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("could not take a keep-awake lease: %s", str(getattr(e, "stderr", "") or e).strip()[:200])

    def _renew(self):
        while not threading.Event().wait(300):
            with self.lock:
                if self.count:
                    self._lease("15m")

    def __enter__(self):
        with self.lock:
            self.count += 1
            if self.on and self.count == 1:
                self._lease("15m")

    def __exit__(self, *_):
        with self.lock:
            self.count -= 1
            if self.on and self.count == 0:
                self._lease("1m")       # replaces the longer lease


class Scheduler:
    def __init__(self, pipeline, interval=60, workers=2, pause=20):
        self.pipeline, self.state = pipeline, pipeline.state
        self.interval, self.workers, self.pause = interval, workers, pause
        self.queue, self.inside, self.lock = queue.Queue(), set(), threading.Lock()
        self.wake, self.awake, self.last_error = threading.Event(), Awake(), ""

    def start(self):
        for _ in range(self.workers):
            threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._watch, daemon=True).start()

    def add(self, job_id):
        with self.lock:
            if job_id in self.inside:
                return
            self.inside.add(job_id)
        self.queue.put(job_id)

    def _worker(self):
        while True:
            job_id = self.queue.get()
            try:
                with self.awake:
                    self.process(job_id)
            except Exception:
                log.exception("job %s", job_id)
            finally:
                with self.lock:
                    self.inside.discard(job_id)
                self.queue.task_done()

    def process(self, job_id):
        job = self.state.get(job_id)
        for attempt in range(1, TRIES + 1):
            self.state.set(job_id, status="working", error="")
            try:
                self.pipeline.run(job)
                break
            except CannotUse as e:
                log.info("[%s] cannot use: %s", job["name"], e)
                self.state.set(job_id, status="failed", error=str(e))
                if job["source"] == "web":      # another try cannot help, so the file has no use
                    self.pipeline.upload_path(job).unlink(missing_ok=True)
                return
            except Exception as e:
                log.exception("[%s] try %d of %d failed", job["name"], attempt, TRIES)
                if attempt == TRIES:
                    self.state.set(job_id, status="failed", error=f"{type(e).__name__}: {e}"[:500])
                    return
                self.pipeline.gw.sleep(self.pause * attempt)
        self.archive(self.state.get(job_id))

    def archive(self, job):
        try:
            self.pipeline.archive(job)
        except Exception as e:      # the person already has the deck; a later scan tries Box again
            log.warning("[%s] Box did not take the results, try %d: %s", job["name"],
                        self.state.archive_failed(job["id"]), str(e)[:200])

    def scan(self):
        """Queue what is waiting, finish what Box missed, and look for new lectures in Box."""
        for job in self.state.queued():
            self.add(job["id"])
        for job in self.state.uploads(before=time.time() - 86400):
            self.pipeline.drop_upload(job)
        for job in self.state.failed_on_web(before=time.time() - 86400):
            self.pipeline.expire_upload(job)
        with self.lock:
            busy = set(self.inside)
        for job in self.state.unarchived():
            if job["id"] not in busy:
                with self.awake:        # only for real work: a lease for every scan would never let the Sprite sleep
                    self.archive(job)
        for job in self.pipeline.new_box_lectures():
            self.add(job["id"])

    def _watch(self):
        while True:
            self.wake.clear()
            try:
                self.scan()
                self.last_error = ""
            except Exception as e:
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                log.error("scan failed: %s", self.last_error)
            self.wake.wait(self.interval)
