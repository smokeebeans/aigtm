"""Background jobs (scans, enrichment, generation). DB-backed status so the UI can poll.

Runs in-process with a thread pool: enough for one Cloud Run instance. Swap for a Redis
queue (RQ/Celery) when running several web instances.
"""
import json
import threading
import time
import traceback
import contextvars
from concurrent.futures import ThreadPoolExecutor

from . import db

_pool = ThreadPoolExecutor(max_workers=3)
_running = {}


def start(tenant_id, jtype, fn, *args, **kwargs):
    jid = db.new_id("j_")
    db.execute("INSERT INTO jobs (id,tenant_id,type,status,progress,created_at) VALUES (?,?,?,?,?,?)",
               (jid, tenant_id, jtype, "running", "Queued", db.now()))

    def progress(msg):
        db.execute("UPDATE jobs SET progress=? WHERE id=?", (str(msg)[:500], jid))

    def run():
        try:
            res = fn(*args, progress=progress, **kwargs)
            db.execute("UPDATE jobs SET status=?, result=?, finished_at=? WHERE id=?",
                       ("done", json.dumps(res, default=str), db.now(), jid))
        except Exception as e:
            traceback.print_exc()
            db.execute("UPDATE jobs SET status=?, error=?, finished_at=? WHERE id=?",
                       ("error", str(e)[:1000], db.now(), jid))
        finally:
            _running.pop(jid, None)

    # Run the job with the caller's context, so its writes are journaled under the action that started it.
    _running[jid] = _pool.submit(contextvars.copy_context().run, run)
    return jid


def get(tenant_id, jid):
    j = db.one("SELECT * FROM jobs WHERE id=? AND tenant_id=?", (jid, tenant_id))
    if j and j.get("result"):
        j["result"] = json.loads(j["result"])
    return j


def recent(tenant_id, limit=20):
    return db.query("SELECT id,type,status,progress,error,created_at,finished_at FROM jobs WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, limit))


def mark_stale():
    """Jobs left 'running' by a restart can never finish."""
    db.execute("UPDATE jobs SET status='error', error='Server restarted during the job' WHERE status='running'")


def start_scheduler(run_scheduled):
    """Every 15 minutes, start any scan whose schedule is due."""
    def loop():
        while True:
            try:
                run_scheduled()
            except Exception:
                traceback.print_exc()
            time.sleep(900)

    threading.Thread(target=loop, daemon=True).start()
