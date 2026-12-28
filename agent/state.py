"""One SQLite row per lecture version, so a restart knows what is done."""
import sqlite3
import time

STEPS = ("new", "downloaded", "transcribed", "carded", "packaged", "uploaded")
MAX_ATTEMPTS = 3


class State:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS files (
                file_id TEXT, sha1 TEXT, course TEXT, name TEXT, status TEXT, error TEXT DEFAULT '',
                attempts INTEGER DEFAULT 0, deck_file_id TEXT DEFAULT '', cards INTEGER DEFAULT 0,
                rejected INTEGER DEFAULT 0, updated REAL, PRIMARY KEY (file_id, sha1))""")

    def should_process(self, f):
        """New content only, and at most MAX_ATTEMPTS tries for one that fails."""
        if self.db.execute("SELECT 1 FROM files WHERE sha1=? AND status='uploaded'", (f.sha1,)).fetchone():
            return False
        row = self.db.execute("SELECT attempts FROM files WHERE file_id=? AND sha1=?", (f.id, f.sha1)).fetchone()
        return row is None or row["attempts"] < MAX_ATTEMPTS

    def start(self, f):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO files (file_id, sha1, status) VALUES (?, ?, 'new')", (f.id, f.sha1))
        self.set(f, course=f.course, name=f.name, status="new", error="")
        with self.db:
            self.db.execute("UPDATE files SET attempts=attempts+1 WHERE file_id=? AND sha1=?", (f.id, f.sha1))

    def set(self, f, **values):
        values["updated"] = time.time()
        names = ", ".join(f"{k}=?" for k in values)
        with self.db:
            self.db.execute(f"UPDATE files SET {names} WHERE file_id=? AND sha1=?", (*values.values(), f.id, f.sha1))

    def retry_failed(self):
        with self.db:
            self.db.execute("UPDATE files SET attempts=0 WHERE status='failed'")

    def rows(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM files ORDER BY updated DESC LIMIT 50")]
