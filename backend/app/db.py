# AJ246: This file stores jobs and review requests in SQLite so results survive a server restart.
import json, sqlite3, threading, time  # AJ247: sqlite3 is built into Python, so no database server is needed.
from .config import DB_PATH
from .models import Request

_lock = threading.RLock()  # AJ248: the background worker and API threads share one connection; a lock avoids write collisions.
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT)")
_conn.execute("CREATE TABLE IF NOT EXISTS requests (job_id TEXT, id TEXT, data TEXT, PRIMARY KEY (job_id, id))")
_conn.commit()


def create_job_once(job_id, data):
    with _lock, _conn:
        _conn.execute("INSERT OR IGNORE INTO jobs VALUES (?,?)", (job_id, json.dumps(data)))


def save_job(job_id, data):
    # AJ249: Jobs hold progress, file names, page pairs and marks as one JSON document (simple and flexible).
    with _lock:
        _conn.execute("INSERT OR REPLACE INTO jobs VALUES (?,?)", (job_id, json.dumps(data)))
        _conn.commit()


def replace_job_revision(job_id, expected, data):
    # A stale browser tab cannot overwrite a newer takeoff.
    with _lock, _conn:
        result = _conn.execute(
            "UPDATE jobs SET data=? WHERE id=? AND json_extract(data, '$.revision')=?",
            (json.dumps(data), job_id, expected),
        )
        return result.rowcount == 1


def get_job(job_id):
    with _lock:
        row = _conn.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
    return json.loads(row[0]) if row else None


def update_job(job_id, **changes):
    # AJ250: Small helper used by the worker thread to report progress.
    with _lock:
        job = get_job(job_id) or {}
        job.update(changes)
        job["updated"] = time.time()
        save_job(job_id, job)


def save_request(req: Request):
    with _lock:
        _conn.execute("INSERT OR REPLACE INTO requests VALUES (?,?,?)", (req.job_id, req.id, json.dumps(req.to_dict())))
        _conn.commit()


def replace_requests(job_id, reqs):
    # AJ251: Used by the pipeline and by split/merge, which change the whole set of requests at once.
    with _lock:
        _conn.execute("DELETE FROM requests WHERE job_id=?", (job_id,))
        for r in reqs:
            _conn.execute("INSERT INTO requests VALUES (?,?,?)", (job_id, r.id, json.dumps(r.to_dict())))
        _conn.commit()


def list_requests(job_id):
    with _lock:
        rows = _conn.execute("SELECT data FROM requests WHERE job_id=? ORDER BY id", (job_id,)).fetchall()
    return [Request.from_dict(json.loads(r[0])) for r in rows]


def get_request(job_id, rid):
    with _lock:
        row = _conn.execute("SELECT data FROM requests WHERE job_id=? AND id=?", (job_id, rid)).fetchone()
    return Request.from_dict(json.loads(row[0])) if row else None
