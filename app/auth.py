"""Accounts, sessions, and role-based access. Each session is bound to one active tenant."""
import hashlib
import hmac
import os
import secrets

from fastapi import HTTPException, Request

from . import db

SESSION_DAYS = 14
IDLE_MINUTES = 30
COOKIE = "aigtm_session"

# What each role may do. Roles are per tenant (a user can be admin in one client and viewer in another).
ROLE_PERMS = {
    "owner": {"read", "write", "approve", "configure", "members", "sales"},
    "admin": {"read", "write", "approve", "configure", "sales"},
    "analyst": {"read", "write"},
    "sales": {"read", "sales"},
    "viewer": {"read"},
}
ROLES = list(ROLE_PERMS)


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000)
    return salt + "$" + dk.hex()


def check_pw(pw, stored):
    try:
        salt, _ = stored.split("$", 1)
    except ValueError:
        return False
    return hmac.compare_digest(hash_pw(pw, salt), stored)


def create_user(email, name, pw, tenant_id=None):
    uid = db.new_id("u_")
    with db.journaled("users", tenant_id, uid, "user") if tenant_id else _nojournal():
        db.execute(
            "INSERT INTO users (id,email,name,pw_hash,created_at) VALUES (?,?,?,?,?)",
            (uid, email.lower().strip(), name, hash_pw(pw), db.now()),
        )
    return uid


from contextlib import contextmanager as _cm


@_cm
def _nojournal():
    yield


def add_member(user_id, tenant_id, role):
    if role not in ROLE_PERMS:
        raise HTTPException(400, "Unknown role")
    with db.journaled("memberships", tenant_id, "%s|%s" % (user_id, tenant_id), "membership"):
        db.execute("DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id))
        db.execute("INSERT INTO memberships (user_id,tenant_id,role) VALUES (?,?,?)", (user_id, tenant_id, role))


def memberships(user_id):
    return db.query(
        "SELECT m.tenant_id, m.role, t.name, t.slug, t.is_sample FROM memberships m JOIN tenants t ON t.id=m.tenant_id"
        " WHERE m.user_id=? ORDER BY t.is_sample, t.name",
        (user_id,),
    )


def start_session(user_id, tenant_id=None):
    if tenant_id is None:
        ms = memberships(user_id)
        tenant_id = ms[0]["tenant_id"] if ms else None
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions (token,user_id,tenant_id,expires,last_seen) VALUES (?,?,?,?,?)",
        (token, user_id, tenant_id, db.now() + SESSION_DAYS * 86400, db.now()),
    )
    return token


def end_session(token):
    db.execute("DELETE FROM sessions WHERE token=?", (token,))


def switch_tenant(token, user_id, tenant_id):
    if not db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id)):
        raise HTTPException(403, "You are not a member of that workspace")
    db.execute("UPDATE sessions SET tenant_id=? WHERE token=?", (tenant_id, token))


class Ctx:
    def __init__(self, user, tenant, role, token):
        self.user, self.tenant, self.role, self.token = user, tenant, role, token

    @property
    def tid(self):
        return self.tenant["id"]

    def can(self, perm):
        return perm in ROLE_PERMS.get(self.role, set())

    def need(self, perm):
        if not self.can(perm):
            raise HTTPException(403, "Your role (%s) cannot do this. Needs: %s" % (self.role, perm))


def current(request: Request, need_tenant=True):
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Sign in required")
    s = db.one("SELECT * FROM sessions WHERE token=?", (token,))
    if not s or s["expires"] < db.now():
        raise HTTPException(401, "Session expired")
    # Idle timeout: 30 minutes without activity ends the session. Activity is recorded at most once a minute.
    now = db.now()
    last = dict(s).get("last_seen")
    if last and now - float(last) > IDLE_MINUTES * 60:
        db.execute("DELETE FROM sessions WHERE token=?", (token,))
        raise HTTPException(401, "Session expired after inactivity")
    if not last or now - float(last) > 60:
        db.execute("UPDATE sessions SET last_seen=? WHERE token=?", (now, token))
    user = db.one("SELECT id,email,name FROM users WHERE id=?", (s["user_id"],))
    if not user:
        raise HTTPException(401, "Sign in required")
    tenant, role = None, None
    if s["tenant_id"]:
        m = db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (user["id"], s["tenant_id"]))
        if m:
            tenant, role = db.get_tenant(s["tenant_id"]), m["role"]
    if need_tenant and not tenant:
        raise HTTPException(409, "Create or choose a workspace first")
    # State-changing calls must come from our own frontend (simple CSRF guard).
    if request.method not in ("GET", "HEAD") and request.headers.get("x-aigtm") != "1":
        raise HTTPException(403, "Missing request header")
    return Ctx(user, tenant, role, token)


def secure_cookies():
    return os.environ.get("AIGTM_SECURE_COOKIES", "0") == "1"
