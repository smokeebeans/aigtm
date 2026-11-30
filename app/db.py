"""Storage layer. SQLite locally, Postgres on Render (set DATABASE_URL).

Every read and write of tenant data goes through functions here that take a
tenant_id, so one client can never see another client's records.
"""
import json
import os
import sqlite3
import threading
import time
import uuid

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
        import psycopg  # installed on Render via requirements.txt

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
    if name:
        execute("UPDATE tenants SET config=?, name=? WHERE id=?", (json.dumps(config), name, tid))
    else:
        execute("UPDATE tenants SET config=? WHERE id=?", (json.dumps(config), tid))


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
    execute("UPDATE records SET " + ",".join(sets) + " WHERE tenant_id=? AND id=?", tuple(params))
    return get(tenant_id, rid)


def delete(tenant_id, rid):
    execute("DELETE FROM records WHERE tenant_id=? AND id=?", (tenant_id, rid))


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
