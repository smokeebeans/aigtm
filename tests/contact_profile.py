"""LinkedIn / profile link on decision makers: set, reject bad links, clear.
Usage: DEMO_PASSWORD=... python tests/contact_profile.py [base_url]   (needs seeded samples or any contact)"""
import http.cookiejar, json, os, sys, urllib.error, urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8100"
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(method, path, body=None, expect=200):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", "x-aigtm": "1"})
    try:
        r = op.open(req)
        code, data = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, data = e.code, e.read()
    out = json.loads(data) if data[:1] in (b"{", b"[") else data
    assert code == expect, "%s %s -> %s %s" % (method, path, code, out)
    return out


call("POST", "/api/auth/login", {"email": "demo@aigtm.local", "password": os.environ["DEMO_PASSWORD"]})
contacts = call("GET", "/api/records/contact?limit=5")["items"]
if not contacts:  # fresh database: add one decision maker with a source link
    acc = call("GET", "/api/records/account?limit=1")["items"][0]
    contacts = [call("POST", "/api/contacts", {"account_id": acc["id"], "name": "Test Person", "title": "CEO",
                                               "source_url": "https://example.com/leadership"})]
cid = contacts[0]["id"]

good = "https://www.linkedin.com/in/nambiarrahul/"
assert call("POST", "/api/contacts/%s/profile" % cid, {"profile_url": good})["profile_url"] == good
for bad in ["http://www.linkedin.com/in/x", "javascript:alert(1)", "www.linkedin.com/in/x", "https://"]:
    call("POST", "/api/contacts/%s/profile" % cid, {"profile_url": bad}, expect=400)
assert call("POST", "/api/contacts/%s/profile" % cid, {"profile_url": ""})["profile_url"] == ""
call("POST", "/api/contacts/nope/profile", {"profile_url": good}, expect=404)
print("contact profile link checks passed")
