"""Every lecture is one job in SQLite, whether it came from Box or from the web page."""
import secrets
import sqlite3
import threading
import time

# uploading -> queued -> working -> ready, or failed. A restart puts working jobs back in the queue.
COLUMNS = {
    "id": "TEXT PRIMARY KEY", "source": "TEXT", "owner": "TEXT DEFAULT ''", "title": "TEXT", "course": "TEXT DEFAULT ''",
    "name": "TEXT", "size": "INTEGER DEFAULT 0", "sha1": "TEXT DEFAULT ''", "box_id": "TEXT DEFAULT ''",
    "status": "TEXT", "step": "TEXT DEFAULT ''", "part": "INTEGER DEFAULT 0", "parts": "INTEGER DEFAULT 0",
    "error": "TEXT DEFAULT ''", "seconds": "REAL DEFAULT 0", "cards": "INTEGER DEFAULT 0",
    "rejected": "INTEGER DEFAULT 0", "archived": "INTEGER DEFAULT 0",
    "address": "TEXT DEFAULT ''", "boxed": "TEXT DEFAULT '[]'", "archive_tries": "INTEGER DEFAULT 0",
    "next_archive": "REAL DEFAULT 0", "created": "REAL", "updated": "REAL"}

ARCHIVE_TRIES, ARCHIVE_WAIT = 6, (60, 300, 1800, 7200)      # seconds until Box is tried again


class State:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._run(f"CREATE TABLE IF NOT EXISTS jobs ({', '.join(f'{k} {v}' for k, v in COLUMNS.items())})")
        have = {r["name"] for r in self._all("PRAGMA table_info(jobs)")}
        for name, kind in COLUMNS.items():      # columns added since this file was made
            if name not in have:
                self._run(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")
        self._run("UPDATE jobs SET status='queued' WHERE status='working'")

    def _run(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).rowcount

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def create(self, source, name, **values):
        now = time.time()
        row = {"id": secrets.token_urlsafe(12), "source": source, "name": name, "created": now, "updated": now, **values}
        self._run(f"INSERT INTO jobs ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        return self.get(row["id"])

    def get(self, job_id):
        rows = self._all("SELECT * FROM jobs WHERE id=?", (job_id,))
        return rows[0] if rows else None

    def set(self, job_id, **values):
        values["updated"] = time.time()
        self._run(f"UPDATE jobs SET {', '.join(f'{k}=?' for k in values)} WHERE id=?", (*values.values(), job_id))

    def next_part(self, job_id):
        self._run("UPDATE jobs SET part=part+1, updated=? WHERE id=?", (time.time(), job_id))

    def queued(self):
        return self._all("SELECT * FROM jobs WHERE status='queued' ORDER BY created")

    def unarchived(self):
        """Finished lectures whose copy in Box is missing and due for another try."""
        return self._all("SELECT * FROM jobs WHERE status='ready' AND archived=0 AND archive_tries<? AND next_archive<=? "
                         "ORDER BY created", (ARCHIVE_TRIES, time.time()))

    def archive_failed(self, job_id):
        tries = self.get(job_id)["archive_tries"] + 1
        self.set(job_id, archive_tries=tries, next_archive=time.time() + ARCHIVE_WAIT[min(tries, len(ARCHIVE_WAIT)) - 1])
        return tries

    def knows_box_file(self, f):
        return bool(self._all("SELECT 1 FROM jobs WHERE source='box' AND sha1=?", (f.sha1,)))

    def retry_failed(self):
        self._run("UPDATE jobs SET archive_tries=0, next_archive=0 WHERE archived=0")
        return self._run("UPDATE jobs SET status='queued', error='' WHERE status='failed' AND source='box'")

    def of_owner(self, owner):
        return self._all("SELECT * FROM jobs WHERE owner=? AND source='web' AND status!='uploading' "
                         "ORDER BY created DESC LIMIT 50", (owner,))

    def used_today(self, owner=None, address=None):
        """Seconds of audio accepted from the web page in the last 24 hours."""
        sql = "SELECT COALESCE(SUM(seconds), 0) AS s FROM jobs WHERE source='web' AND status!='uploading' AND created>?"
        args = [time.time() - 86400]
        if owner is not None:
            sql, args = sql + " AND owner=?", [*args, owner]
        if address is not None:
            sql, args = sql + " AND address=?", [*args, address]
        return self._all(sql, args)[0]["s"]

    def uploads(self, owner=None, before=None):
        """Uploads that are not finished, oldest first."""
        found = self._all("SELECT * FROM jobs WHERE status='uploading' ORDER BY created")
        return [u for u in found if owner in (None, u["owner"]) and (before is None or u["updated"] < before)]

    def failed_on_web(self, before):
        return self._all("SELECT * FROM jobs WHERE status='failed' AND source='web' AND updated<?", (before,))

    def delete(self, job_id):
        self._run("DELETE FROM jobs WHERE id=?", (job_id,))

    def recent(self):
        return self._all("SELECT * FROM jobs ORDER BY updated DESC LIMIT 50")
