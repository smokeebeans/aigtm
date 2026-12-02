"""Storage layer. SQLite locally, Postgres in production (set DATABASE_URL).

Every read and write of tenant data goes through functions here that take a
tenant_id, so one client can never see another client's records.
"""
import json
import os
import sqlite3
import threading
import time
import uuid

import contextvars
from contextlib import contextmanager

DATABASE_URL = os.environ.get("DATABASE_URL", "")
SQLITE_PATH = os.environ.get("AIGTM_DB", os.path.join(os.path.dirname(os.path.dirname(__file__)), "aigtm.db"))
IS_PG = DATABASE_URL.startswith("postgres")

_local = threading.local()
_lock = threading.RLock()


def now():
    return time.time()


def new_id(prefix=""):
    return prefix + uuid.uuid4().hex[:12]


def _connect():
    if IS_PG:
        import psycopg  # listed in requirements.txt

        url = DATABASE_URL.replace("postgres://", "postgresql://", 1)
        conn = psycopg.connect(url, autocommit=True)
        return conn
    conn = sqlite3.connect(SQLITE_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def conn():
    c = getattr(_local, "conn", None)
    if c is None:
        c = _connect()
        _local.conn = c
    return c


def _sql(q):
    return q.replace("?", "%s") if IS_PG else q


def execute(q, params=()):
    with _lock if not IS_PG else _nolock():
        c = conn()
        try:
            cur = c.execute(_sql(q), params) if not IS_PG else c.cursor().execute(_sql(q), params)
        except Exception:
            if IS_PG:
                _local.conn = None
            raise
        if not IS_PG:
            c.commit()
        return cur


class _nolock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _rows(cur):
    if IS_PG:
        cols = [d.name for d in cur.description] if cur.description else []
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    return [dict(r) for r in cur.fetchall()]


def query(q, params=()):
    return _rows(execute(q, params))


def one(q, params=()):
    r = query(q, params)
    return r[0] if r else None


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS tenants (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT UNIQUE NOT NULL,
        config TEXT NOT NULL, is_sample INTEGER DEFAULT 0, created_at REAL)""",
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT,
        pw_hash TEXT NOT NULL, created_at REAL)""",
    """CREATE TABLE IF NOT EXISTS memberships (
        user_id TEXT NOT NULL, tenant_id TEXT NOT NULL, role TEXT NOT NULL,
        PRIMARY KEY (user_id, tenant_id))""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY, user_id TEXT NOT NULL, tenant_id TEXT,
        expires REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS records (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL,
        parent_id TEXT, account_id TEXT, status TEXT, dedup_key TEXT,
        data TEXT NOT NULL, created_at REAL, updated_at REAL)""",
    "CREATE INDEX IF NOT EXISTS ix_records_tk ON records (tenant_id, kind)",
    "CREATE INDEX IF NOT EXISTS ix_records_acct ON records (tenant_id, account_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_records_dedup ON records (tenant_id, kind, dedup_key)",
    """CREATE TABLE IF NOT EXISTS audit (
        id TEXT PRIMARY KEY, tenant_id TEXT, user_id TEXT, user_email TEXT,
        action TEXT, kind TEXT, record_id TEXT, detail TEXT, at REAL)""",
    "CREATE INDEX IF NOT EXISTS ix_audit_t ON audit (tenant_id, at)",
    """CREATE TABLE IF NOT EXISTS undo_batches (
        id TEXT PRIMARY KEY, tenant_id TEXT, label TEXT, actor TEXT, method TEXT, path TEXT,
        at REAL, reversible INTEGER DEFAULT 1, note TEXT, status TEXT DEFAULT 'done',
        reverted_at REAL, reverted_by TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_undo_t ON undo_batches (tenant_id, at)",
    """CREATE TABLE IF NOT EXISTS undo_changes (
        id TEXT PRIMARY KEY, batch_id TEXT, tenant_id TEXT, tbl TEXT, record_id TEXT, kind TEXT,
        before TEXT, after TEXT, at REAL)""",
    "CREATE INDEX IF NOT EXISTS ix_undo_c ON undo_changes (batch_id)",
    """CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, type TEXT, status TEXT,
        progress TEXT, result TEXT, error TEXT, created_at REAL, finished_at REAL)""",
    """CREATE TABLE IF NOT EXISTS usage (
        tenant_id TEXT NOT NULL, month TEXT NOT NULL, ai_calls INTEGER DEFAULT 0,
        fetches INTEGER DEFAULT 0, PRIMARY KEY (tenant_id, month))""",
]


def init():
    for s in SCHEMA:
        execute(s)
    # Idle-timeout column for databases created before it existed (errors if already present).
    try:
        execute("ALTER TABLE sessions ADD COLUMN last_seen REAL")
    except Exception:
        pass


# ---------- tenants ----------

def get_tenant(tid):
    t = one("SELECT * FROM tenants WHERE id=?", (tid,))
    if t:
        t["config"] = json.loads(t["config"])
    return t


def save_tenant_config(tid, config, name=None):
    before = _raw("tenants", tid, tid)
    if name:
        execute("UPDATE tenants SET config=?, name=? WHERE id=?", (json.dumps(config), name, tid))
    else:
        execute("UPDATE tenants SET config=? WHERE id=?", (json.dumps(config), tid))
    _journal(tid, "tenants", tid, "tenant", before, _raw("tenants", tid, tid))


def create_tenant(name, slug, config, is_sample=False):
    tid = new_id("t_")
    execute(
        "INSERT INTO tenants (id,name,slug,config,is_sample,created_at) VALUES (?,?,?,?,?,?)",
        (tid, name, slug, json.dumps(config), 1 if is_sample else 0, now()),
    )
    return tid


# ---------- records (all tenant-scoped) ----------

def _decode(r):
    if r is None:
        return None
    d = json.loads(r["data"])
    d.update(
        id=r["id"], kind=r["kind"], parent_id=r["parent_id"], account_id=r["account_id"],
        status=r["status"], created_at=r["created_at"], updated_at=r["updated_at"],
    )
    return d


META = ("id", "kind", "parent_id", "account_id", "status", "created_at", "updated_at")


def put(tenant_id, kind, data, parent_id=None, account_id=None, status=None, dedup_key=None):
    """Insert a record. If dedup_key already exists for this tenant+kind, returns the existing one."""
    if dedup_key:
        ex = one("SELECT * FROM records WHERE tenant_id=? AND kind=? AND dedup_key=?", (tenant_id, kind, dedup_key))
        if ex:
            return _decode(ex), False
    rid = new_id(kind[:3] + "_")
    body = {k: v for k, v in data.items() if k not in META}
    t = now()
    execute(
        "INSERT INTO records (id,tenant_id,kind,parent_id,account_id,status,dedup_key,data,created_at,updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (rid, tenant_id, kind, parent_id, account_id, status, dedup_key, json.dumps(body), t, t),
    )
    _journal(tenant_id, "records", rid, kind, None, _raw("records", tenant_id, rid))
    return get(tenant_id, rid), True


def get(tenant_id, rid, kind=None):
    if kind:
        r = one("SELECT * FROM records WHERE tenant_id=? AND id=? AND kind=?", (tenant_id, rid, kind))
    else:
        r = one("SELECT * FROM records WHERE tenant_id=? AND id=?", (tenant_id, rid))
    return _decode(r)


def update(tenant_id, rid, patch=None, status=None, account_id=None, parent_id=None):
    cur = get(tenant_id, rid)
    if not cur:
        return None
    body = {k: v for k, v in cur.items() if k not in META}
    if patch:
        body.update({k: v for k, v in patch.items() if k not in META})
    sets, params = ["data=?", "updated_at=?"], [json.dumps(body), now()]
    if status is not None:
        sets.append("status=?")
        params.append(status)
    if account_id is not None:
        sets.append("account_id=?")
        params.append(account_id)
    if parent_id is not None:
        sets.append("parent_id=?")
        params.append(parent_id)
    params += [tenant_id, rid]
    before = _raw("records", tenant_id, rid)
    execute("UPDATE records SET " + ",".join(sets) + " WHERE tenant_id=? AND id=?", tuple(params))
    _journal(tenant_id, "records", rid, cur.get("kind"), before, _raw("records", tenant_id, rid))
    return get(tenant_id, rid)


def delete(tenant_id, rid):
    before = _raw("records", tenant_id, rid)
    execute("DELETE FROM records WHERE tenant_id=? AND id=?", (tenant_id, rid))
    _journal(tenant_id, "records", rid, (before or {}).get("kind"), before, None)


def find(tenant_id, kind, account_id=None, parent_id=None, status=None, limit=500, order="created_at DESC"):
    q, p = "SELECT * FROM records WHERE tenant_id=? AND kind=?", [tenant_id, kind]
    if account_id is not None:
        q += " AND account_id=?"
        p.append(account_id)
    if parent_id is not None:
        q += " AND parent_id=?"
        p.append(parent_id)
    if status is not None:
        q += " AND status=?"
        p.append(status)
    q += " ORDER BY " + order + " LIMIT ?"
    p.append(limit)
    return [_decode(r) for r in query(q, tuple(p))]


def count(tenant_id, kind, status=None):
    if status:
        r = one("SELECT COUNT(*) AS n FROM records WHERE tenant_id=? AND kind=? AND status=?", (tenant_id, kind, status))
    else:
        r = one("SELECT COUNT(*) AS n FROM records WHERE tenant_id=? AND kind=?", (tenant_id, kind))
    return int(r["n"]) if r else 0


def find_by_dedup(tenant_id, kind, key):
    return _decode(one("SELECT * FROM records WHERE tenant_id=? AND kind=? AND dedup_key=?", (tenant_id, kind, key)))


def purge_older_than(tenant_id, kinds, cutoff):
    mark_irreversible("Old records were deleted automatically. Deleted records cannot be restored.")
    for k in kinds:
        execute("DELETE FROM records WHERE tenant_id=? AND kind=? AND updated_at<?", (tenant_id, k, cutoff))


# ---------- audit, usage ----------

def audit(tenant_id, user, action, kind=None, record_id=None, detail=None):
    execute(
        "INSERT INTO audit (id,tenant_id,user_id,user_email,action,kind,record_id,detail,at) VALUES (?,?,?,?,?,?,?,?,?)",
        (new_id("a_"), tenant_id, (user or {}).get("id"), (user or {}).get("email", "system"), action, kind,
         record_id, json.dumps(detail) if detail is not None else None, now()),
    )


def month():
    return time.strftime("%Y-%m")


def bump_usage(tenant_id, field, n=1):
    m = month()
    if not one("SELECT tenant_id FROM usage WHERE tenant_id=? AND month=?", (tenant_id, m)):
        try:
            execute("INSERT INTO usage (tenant_id, month, ai_calls, fetches) VALUES (?,?,0,0)", (tenant_id, m))
        except Exception:
            pass
    execute("UPDATE usage SET " + field + "=" + field + "+? WHERE tenant_id=? AND month=?", (n, tenant_id, m))


def get_usage(tenant_id):
    r = one("SELECT * FROM usage WHERE tenant_id=? AND month=?", (tenant_id, month()))
    return r or {"ai_calls": 0, "fetches": 0, "month": month()}


# ---------- undo journal ----------
# Every write made while a request (or the background job it started) is running is recorded here with the
# item's state before and after. Undo puts the earliest saved state back, unless a later change touched the item.

_batch = contextvars.ContextVar("undo_batch", default=None)


def _raw(tbl, tenant_id, rid):
    """Snapshot one journaled row. Password hashes are never stored in the journal."""
    if tbl == "tenants":
        return dict(one("SELECT * FROM tenants WHERE id=?", (rid,)) or {}) or None
    if tbl == "users":
        r = one("SELECT id, email, name, created_at FROM users WHERE id=?", (rid,))
        return dict(r) if r else None
    if tbl == "password":
        r = one("SELECT pw_hash FROM users WHERE id=?", (rid,))
        return {"pw_hash": r["pw_hash"]} if r else None
    if tbl == "memberships":
        uid, tid = rid.split("|", 1)
        r = one("SELECT * FROM memberships WHERE user_id=? AND tenant_id=?", (uid, tid))
        return dict(r) if r else None
    return dict(one("SELECT * FROM records WHERE tenant_id=? AND id=?", (tenant_id, rid)) or {}) or None


@contextmanager
def journaled(tbl, tenant_id, rid, kind=None):
    """Wrap a raw write so its before and after state are journaled."""
    before = _raw(tbl, tenant_id, rid)
    yield
    _journal(tenant_id, tbl, rid, kind or tbl, before, _raw(tbl, tenant_id, rid))


def begin_batch(label, method="", path="", reversible=True, note=None):
    """Start journaling for one request. The batch row is only written when the first change happens."""
    b = {"id": new_id("u_"), "label": label, "method": method, "path": path, "actor": None,
         "reversible": reversible, "note": note, "created": False}
    _batch.set(b)
    return b


def current_batch():
    return _batch.get()


def bind_actor(user):
    b = _batch.get()
    if not b or not user:
        return
    b["actor"] = user.get("email")
    if b["created"]:
        execute("UPDATE undo_batches SET actor=? WHERE id=?", (b["actor"], b["id"]))


def mark_irreversible(reason, tenant_id=None):
    """Mark the current action as not undoable. Writes its entry at once, so the user still sees why."""
    b = _batch.get()
    if b:
        b["reversible"] = False
        b["note"] = reason
        if b["created"]:
            execute("UPDATE undo_batches SET reversible=0, note=? WHERE id=?", (reason, b["id"]))
        elif tenant_id:
            _create_batch_row(b, tenant_id)


def relabel_current(label):
    b = _batch.get()
    if b:
        b["label"] = label
        if b["created"]:
            execute("UPDATE undo_batches SET label=? WHERE id=?", (label, b["id"]))


def _create_batch_row(b, tenant_id):
    execute(
        "INSERT INTO undo_batches (id,tenant_id,label,actor,method,path,at,reversible,note,status)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (b["id"], tenant_id, b["label"], b["actor"] or "system", b["method"], b["path"], now(),
         1 if b["reversible"] else 0, b["note"], "done"),
    )
    b["created"] = True


def _journal(tenant_id, tbl, rid, kind, before, after):
    b = _batch.get()
    if not b or before == after:
        return
    if not b["created"]:
        _create_batch_row(b, tenant_id)
    bj = json.dumps(before, default=str) if before is not None else None
    aj = json.dumps(after, default=str) if after is not None else None
    if tbl == "password":  # password hashes are stored only encrypted, with a key kept outside the database
        f = journal_fernet()
        bj = f.encrypt(bj.encode()).decode() if bj else None
        aj = f.encrypt(aj.encode()).decode() if aj else None
    execute(
        "INSERT INTO undo_changes (id,batch_id,tenant_id,tbl,record_id,kind,before,after,at) VALUES (?,?,?,?,?,?,?,?,?)",
        (new_id("c_"), b["id"], tenant_id, tbl, rid, kind, bj, aj, now()),
    )


def journal_fernet():
    key = os.environ.get("AIGTM_JOURNAL_KEY", "")
    if not key:
        raise RuntimeError("AIGTM_JOURNAL_KEY is not set")
    from cryptography.fernet import Fernet
    return Fernet(key.encode())


def journal_key_configured():
    return bool(os.environ.get("AIGTM_JOURNAL_KEY"))


def _load(tbl, text):
    if text is None:
        return None
    if tbl == "password":
        try:
            text = journal_fernet().decrypt(text.encode()).decode()
        except Exception:
            raise ValueError("Cannot undo this password change: the journal key has changed")
    return json.loads(text)


def _canon(row):
    return json.dumps(row, sort_keys=True, default=str) if row is not None else "null"


def batch_info(tenant_id, bid):
    r = one("SELECT * FROM undo_batches WHERE id=? AND tenant_id=?", (bid, tenant_id))
    return dict(r) if r else None


def batch_kinds(bid):
    return {r["kind"] for r in query("SELECT DISTINCT kind FROM undo_changes WHERE batch_id=?", (bid,))}


def activity(tenant_id, limit=100):
    rows = query(
        "SELECT b.*, (SELECT COUNT(*) FROM undo_changes c WHERE c.batch_id=b.id) AS n"
        " FROM undo_batches b WHERE b.tenant_id=? ORDER BY b.at DESC LIMIT ?", (tenant_id, limit))
    return rows


def _restore(tbl, tenant_id, rid, row):
    if tbl == "password":
        execute("UPDATE users SET pw_hash=? WHERE id=?", (row["pw_hash"], rid))
        return
    if tbl == "users":
        if row is None:
            execute("DELETE FROM users WHERE id=?", (rid,))
        else:
            execute("UPDATE users SET email=?, name=? WHERE id=?", (row["email"], row["name"], rid))
        return
    if tbl == "memberships":
        uid, tid = rid.split("|", 1)
        execute("DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (uid, tid))
        if row is not None:
            execute("INSERT INTO memberships (user_id,tenant_id,role) VALUES (?,?,?)", (row["user_id"], row["tenant_id"], row["role"]))
        return
    if tbl == "tenants":
        if row is None:
            raise ValueError("Cannot restore a workspace")
        execute("UPDATE tenants SET config=?, name=?, is_sample=? WHERE id=?",
                (row.get("config"), row.get("name"), row.get("is_sample") or 0, rid))
        return
    execute("DELETE FROM records WHERE tenant_id=? AND id=?", (tenant_id, rid))
    if row is None:
        return
    try:
        execute(
            "INSERT INTO records (id,tenant_id,kind,parent_id,account_id,status,dedup_key,data,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (row["id"], row["tenant_id"], row["kind"], row.get("parent_id"), row.get("account_id"), row.get("status"),
             row.get("dedup_key"), row["data"], row.get("created_at"), row.get("updated_at")),
        )
    except Exception as e:
        raise ValueError("Cannot restore this item: a newer item now uses the same reference (%s)" % str(e)[:120])


def revert_batch(tenant_id, bid, actor_email):
    """Put back the state each changed item had before this action. Refuses if a later change touched the same item."""
    b = batch_info(tenant_id, bid)
    if not b:
        raise ValueError("That action was not found")
    if b["status"] == "reverted":
        raise ValueError("This action has already been undone")
    if not b["reversible"]:
        raise ValueError(b.get("note") or "This action cannot be undone")
    changes = query("SELECT * FROM undo_changes WHERE batch_id=? AND tenant_id=? ORDER BY at, id", (bid, tenant_id))
    first, last = {}, {}
    for c in changes:
        key = (c["tbl"], c["record_id"])
        first.setdefault(key, c)
        last[key] = c
    for (tbl, rid), c in last.items():
        expected = _load(tbl, c["after"])
        if _canon(_raw(tbl, tenant_id, rid)) != _canon(expected):
            raise ValueError("A later action changed this item. Undo that later action first (see Activity & undo).")
    for (tbl, rid), c in first.items():
        before = _load(tbl, c["before"])
        current = _raw(tbl, tenant_id, rid)
        _restore(tbl, tenant_id, rid, before)
        _journal(tenant_id, tbl, rid, c["kind"], current, _raw(tbl, tenant_id, rid))
    execute("UPDATE undo_batches SET status='reverted', reverted_at=?, reverted_by=? WHERE id=?", (now(), actor_email, bid))
