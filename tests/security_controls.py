"""Security controls test (run against a local dev server with a throwaway database).
Covers: CSP header, shared-link expiry and withdrawal, idle session timeout.
Usage: DEMO_PASSWORD=... AIGTM_DB=<test db path> python tests/security_controls.py [base_url]
Requires a released brief (run tests/rm_workflow.py first on the same database)."""
import http.cookiejar, json, os, sqlite3, sys, time, urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8100"
DB = os.environ.get("AIGTM_DB")
assert DB and os.path.exists(DB), "Set AIGTM_DB to the test database file"


def client():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(op, method, path, body=None, expect=200):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "x-aigtm": "1"})
    try:
        r = op.open(req)
        code, data, hdr = r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        code, data, hdr = e.code, e.read(), e.headers
    out = json.loads(data) if data[:1] in (b"{", b"[") else data
    assert code == expect, "%s %s -> %s %s" % (method, path, code, out)
    return out, hdr


def db_exec(sql, params=()):
    c = sqlite3.connect(DB)
    c.execute(sql, params)
    c.commit()
    c.close()


def db_one(sql, params=()):
    c = sqlite3.connect(DB)
    row = c.execute(sql, params).fetchone()
    c.close()
    return row


op = client()
call(op, "POST", "/api/auth/login", {"email": "demo@aigtm.local", "password": os.environ["DEMO_PASSWORD"]})

# 1. CSP is served on the app page and forbids inline scripts
req = urllib.request.Request(BASE + "/")
csp = urllib.request.urlopen(req).headers.get("Content-Security-Policy", "")
assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0], csp
assert "frame-ancestors 'none'" in csp
print("CSP OK:", csp[:80], "...")

# 2. Shared links: a released brief's response link works, then expires after 30 days, and can be withdrawn
briefs, _ = call(op, "GET", "/api/records/brief?limit=200")
released = [b for b in briefs["items"] if b.get("token") and b.get("released_at")]
assert released, "No released brief with a token. Run tests/rm_workflow.py on this database first."
b = released[0]
page = urllib.request.urlopen(BASE + "/r/" + b["token"]).read().decode()
assert "Link" in page or "Opportunity" in page or "response" in page.lower(), "response page did not render"
print("response link works before expiry: OK")

# 2a. Expiry: move the release date back 31 days, then the link must report expired
rec = db_one("SELECT data FROM records WHERE id=?", (b["id"],))
data = json.loads(rec[0])
data["released_at"] = time.time() - 31 * 86400
db_exec("UPDATE records SET data=? WHERE id=?", (json.dumps(data), b["id"]))
body = urllib.request.urlopen(BASE + "/r/" + b["token"]).read().decode()
assert "expired" in body.lower() and "brief-response" not in body, body[:300]
print("expired link is refused: OK")
data["released_at"] = time.time()
db_exec("UPDATE records SET data=? WHERE id=?", (json.dumps(data), b["id"]))

# 2b. Withdrawal: revoke the link through the API; it must stop working straight away
call(op, "POST", "/api/links/brief/%s/revoke" % b["id"], {})
body = urllib.request.urlopen(BASE + "/r/" + b["token"]).read().decode()
assert "withdrawn" in body.lower(), body[:300]
print("withdrawn link is refused: OK")

# 3. Idle timeout: a session untouched for 31 minutes is rejected
jar = [h for h in op.handlers if hasattr(h, "cookiejar")][0].cookiejar
cookie = [c for c in jar if c.name == "aigtm_session"]
assert cookie, "no session cookie found"
sess = cookie[0].value
call(op, "GET", "/api/me")
db_exec("UPDATE sessions SET last_seen=? WHERE token=?", (time.time() - 31 * 60, sess))
call(op, "GET", "/api/me", expect=401)
print("idle session (31 min) is ended: OK")
call(op, "POST", "/api/auth/login", {"email": "demo@aigtm.local", "password": os.environ["DEMO_PASSWORD"]})
call(op, "GET", "/api/me")
print("SECURITY CONTROLS PASSED")
