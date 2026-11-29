"""Internal durable handoff queue. It stores worker results with the completion transition."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time
from uuid import UUID, uuid4

from .result_schema import canonical_result


FAILURES = {"invalid_upload", "analysis_failed", "source_mismatch", "analysis_timeout", "device_unavailable"}


class Conflict(Exception):
    """The lease is stale or the submitted value conflicts with committed work."""


def _canonical(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024)


class Queue:
    def __init__(self, db_path, uploads_root, *, lease_seconds=120):
        self.db_path = Path(db_path).resolve()
        self.uploads_root = Path(uploads_root).resolve(strict=True)
        if not self.uploads_root.is_dir() or self.db_path.is_relative_to(self.uploads_root):
            raise ValueError("Invalid private storage roots")
        if type(lease_seconds) is not int or not 3 <= lease_seconds <= 3600:
            raise ValueError("Lease must be 3–3600 seconds")
        self.lease_seconds = lease_seconds
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS gpu_jobs(
                job_id TEXT PRIMARY KEY, upload_id TEXT NOT NULL UNIQUE, digest TEXT NOT NULL, size INTEGER NOT NULL,
                state TEXT NOT NULL, created REAL NOT NULL, lease_hash TEXT, expires REAL, error TEXT, result BLOB)""")

    @contextmanager
    def _db(self, *, write=False):
        with closing(sqlite3.connect(self.db_path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _open_source(self, upload_id):
        if not _canonical(upload_id):
            raise ValueError("Invalid upload UUID")
        folder = self.uploads_root / upload_id
        path = folder / "source.mp4"
        directory, info = folder.lstat(), path.lstat()
        if (not stat.S_ISDIR(directory.st_mode) or _linked(directory) or not stat.S_ISREG(info.st_mode)
                or _linked(info) or info.st_nlink != 1 or path.resolve(strict=True) != path
                or not 16 <= info.st_size <= 4 * 1024**3):
            raise ValueError("Invalid finalized upload")
        stream = path.open("rb")
        try:
            if not os.path.samestat(os.fstat(stream.fileno()), info) or stream.read(8)[4:] != b"ftyp":
                raise ValueError("Invalid finalized upload")
            stream.seek(0)
            return stream, info.st_size
        except Exception:
            stream.close()
            raise

    def enqueue(self, upload_id):
        """Call only from trusted upload-complete code after publishing an immutable UUID/source.mp4."""
        stream, size = self._open_source(upload_id)
        with stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        with self._db(write=True) as db:
            prior = db.execute("SELECT * FROM gpu_jobs WHERE upload_id=?", (upload_id,)).fetchone()
            if prior:
                if (size, digest) != (prior["size"], prior["digest"]):
                    raise Conflict("Replaced finalized upload")
                return prior["job_id"]
            job_id = uuid4().hex
            db.execute("""INSERT INTO gpu_jobs(job_id,upload_id,digest,size,state,created)
                          VALUES (?,?,?,?,'queued',?)""", (job_id, upload_id, digest, size, time.time()))
            return job_id

    def status(self, upload_id):
        with self._db() as db:
            r = db.execute("""SELECT job_id,upload_id,state,digest AS source_sha256,size AS size_bytes,error AS error_code
                              FROM gpu_jobs WHERE upload_id=?""", (upload_id,)).fetchone()
            return dict(r) if r else None

    def result(self, upload_id):
        with self._db() as db:
            row = db.execute("SELECT result FROM gpu_jobs WHERE upload_id=? AND state='completed'", (upload_id,)).fetchone()
            return json.loads(row["result"]) if row else None

    def retry_failed(self, upload_id):
        """Explicitly requeue a terminal failure after the operator fixes its cause."""
        with self._db(write=True) as db:
            return db.execute("""UPDATE gpu_jobs SET state='queued', lease_hash=NULL, expires=NULL, error=NULL
                                 WHERE upload_id=? AND state='failed'""", (upload_id,)).rowcount == 1

    def claim(self):
        with self._db(write=True) as db:
            now = time.time()
            row = db.execute("""SELECT job_id,upload_id,digest,size FROM gpu_jobs
                                WHERE state='queued' OR (state='running' AND expires<=?)
                                ORDER BY created,job_id LIMIT 1""", (now,)).fetchone()
            if not row:
                return None
            token = secrets.token_urlsafe(32)
            db.execute("UPDATE gpu_jobs SET state='running',lease_hash=?,expires=? WHERE job_id=?",
                       (hashlib.sha256(token.encode()).hexdigest(), now + self.lease_seconds, row["job_id"]))
            return {"job_id": row["job_id"], "upload_id": row["upload_id"], "sha256": row["digest"],
                    "size_bytes": row["size"], "lease_token": token, "lease_seconds": self.lease_seconds}

    @staticmethod
    def _leased(db, job, lease, *, replay_state=None):
        row = db.execute("SELECT * FROM gpu_jobs WHERE job_id=?", (job,)).fetchone()
        token_hash = hashlib.sha256(lease.encode()).hexdigest()
        if not row or not hmac.compare_digest(row["lease_hash"] or "", token_hash):
            raise Conflict()
        if row["state"] != replay_state and (row["state"] != "running" or row["expires"] <= time.time()):
            raise Conflict()
        return row

    def heartbeat(self, job, lease):
        with self._db(write=True) as db:
            self._leased(db, job, lease)
            db.execute("UPDATE gpu_jobs SET expires=? WHERE job_id=?", (time.time() + self.lease_seconds, job))
            return {"lease_seconds": self.lease_seconds}

    def source(self, job, lease):
        with self._db() as db:
            row = self._leased(db, job, lease)
            stream, size = self._open_source(row["upload_id"])
            if size != row["size"]:
                stream.close()
                raise Conflict()
            return stream, size

    def complete(self, job, lease, payload):
        with self._db(write=True) as db:
            row = self._leased(db, job, lease, replay_state="completed")
            result = canonical_result(payload, row["upload_id"], row["digest"])
            if row["state"] == "completed":
                if result != row["result"]:
                    raise Conflict()
            else:
                db.execute("UPDATE gpu_jobs SET state='completed',result=?,expires=NULL,error=NULL WHERE job_id=?", (result, job))
            return {"job_id": job, "linked_event_count": len(payload["events"])}

    def fail(self, job, lease, payload):
        if not isinstance(payload, dict) or set(payload) != {"code"} or payload["code"] not in FAILURES:
            raise ValueError("Invalid worker failure")
        with self._db(write=True) as db:
            row = self._leased(db, job, lease, replay_state="failed")
            if row["state"] == "failed" and row["error"] != payload["code"]:
                raise Conflict()
            db.execute("UPDATE gpu_jobs SET state='failed',error=?,expires=NULL WHERE job_id=?", (payload["code"], job))
            return {"state": "failed"}
