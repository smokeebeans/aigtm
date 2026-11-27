"""Legal pages, consent, data rights, suppression, retention, backups, sign-in protection, security headers."""
import json, os, sys, time, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import BASE, call, op

# legal pages are public and rendered
for slug in ("privacy", "terms", "cookies", "dpa", "retention", "breach", "subprocessors", "transfers"):
    h = urllib.request.urlopen(BASE + "/legal/" + slug).read().decode()
    assert "<h1>" in h and "Draft pending review" in h, slug
r = urllib.request.urlopen(BASE + "/legal/privacy")
assert r.headers.get("X-Content-Type-Options") == "nosniff" and r.headers.get("X-Frame-Options") == "DENY"

# consent
me = call("GET", "/api/me")
assert "consents_needed" in me and me["policy_version"]
left = call("POST", "/api/consent", {"docs": ["terms", "privacy"]})["needed"]
assert left == [] and call("GET", "/api/me")["consents_needed"] == []

# my data export
req = urllib.request.Request(BASE + "/api/me/export", headers={"x-aigtm": "1"})
data = json.loads(op.open(req).read())
assert data["account"]["email"] and "pw_hash" not in json.dumps(data)

# set password for an RM, weak password refused, login works, rate limit after failures
em = "rmpw%d@example.com" % int(time.time())
call("POST", "/api/members", {"email": em, "name": "Pw Test", "role": "sales"})
uid = [m for m in call("GET", "/api/delivery/members")["members"] if m["email"] == em][0]["id"]
call("POST", "/api/members/%s/password" % uid, {"password": "short"}, expect=400)
call("POST", "/api/members/%s/password" % uid, {"password": "GoodPassw0rd!"})
def login(pw):
    try:
        urllib.request.urlopen(urllib.request.Request(BASE + "/api/auth/login", data=json.dumps({"email": em, "password": pw}).encode(),
                                                      headers={"Content-Type": "application/json", "x-aigtm": "1"}))
        return 200
    except urllib.error.HTTPError as e:
        return e.code
assert login("GoodPassw0rd!") == 200
codes = [login("wrong") for _ in range(9)]
assert codes[-1] == 429, codes

# DSR register + erase with suppression
acc = call("GET", "/api/records/account?limit=1")["items"][0]
c = call("POST", "/api/contacts", {"account_id": acc["id"], "name": "Erase Me %d" % time.time(), "title": "CFO", "source_url": "https://example.com/team"})
d = call("POST", "/api/privacy/dsr", {"subject": c["name"], "type": "erasure", "jurisdiction": "UK"})
assert d["status"] == "open" and d["due_at"] > time.time() + 29 * 86400
res = call("GET", "/api/privacy/search?q=" + urllib.request.quote(c["name"]))["results"]
assert res and res[0]["contact_id"] == c["id"]
call("POST", "/api/privacy/contact/%s/erase" % c["id"], {"confirm": "nope"}, expect=400)
call("POST", "/api/privacy/contact/%s/erase" % c["id"], {"confirm": "ERASE"})
call("GET", "/api/records/contact/" + c["id"], expect=404)
call("POST", "/api/contacts", {"account_id": acc["id"], "name": c["name"], "title": "CFO", "source_url": "https://example.com/team"}, expect=409)
call("POST", "/api/privacy/dsr/%s/close" % d["id"], {"outcome": "Erased"})
pv = call("GET", "/api/privacy")
assert any(x["id"] == d["id"] and x["status"] == "closed" for x in pv["dsrs"]) and pv["suppressions"]

# retention + backup
r = call("POST", "/api/privacy/retention/run")
assert set(r) >= {"contacts", "signals", "email_logs", "audit"}
b = call("POST", "/api/privacy/backup")
assert b["type"] == "postgres" or b["latest"], b
print("COMPLIANCE PASSED")
