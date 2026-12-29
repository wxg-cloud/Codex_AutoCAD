"""Exclusive files, a durable request journal and a per-project process lock."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import shutil
import sqlite3


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(canonical(data).encode("utf-8")).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_exclusive(source, target):
    with Path(source).open("rb") as src, Path(target).open("xb") as dst:
        shutil.copyfileobj(src, dst)
        dst.flush()
        os.fsync(dst.fileno())
    if file_digest(source) != file_digest(target):
        raise OSError("Source changed while copying; keep files for inspection")


class Journal:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.state = self.root / ".state"
        self.state.mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.state / "requests.sqlite3")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT)")
        self.db.commit()

    @contextmanager
    def lock(self):
        import msvcrt
        with (self.state / "operation.lock").open("a+b") as stream:
            stream.seek(0, 2)
            if stream.tell() == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def find(self, request_id):
        return self.db.execute("SELECT digest, result FROM requests WHERE id = ?", (request_id,)).fetchone()

    def begin(self, request_id, fingerprint):
        self.db.execute("INSERT INTO requests (id,digest) VALUES (?,?)", (request_id, fingerprint))
        self.db.commit()

    def finish(self, request_id, result):
        self.db.execute("UPDATE requests SET result=? WHERE id=?", (canonical(result), request_id))
        self.db.commit()

    def log(self, tool, request_id, result):
        folder = self.root / "logs"
        folder.mkdir(exist_ok=True)
        record = {"time_utc": datetime.now(timezone.utc).isoformat(), "tool": tool, "request_id": request_id, "result": result}
        with (folder / "operations.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(canonical(record) + "\n")

    def close(self):
        self.db.close()
