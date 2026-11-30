"""End-to-end smoke test against a running local server: contact -> outreach -> approval -> lead -> handover.
Usage: DEMO_PASSWORD=... python tests/smoke_flow.py [base_url]"""
import http.cookiejar, json, os, sys, time, urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8100"
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
if os.environ.get("AIGTM_BEARER"):  # testing a private Cloud Run service with the tester's Google identity token
    _auth = [("Authorization", "Bearer " + os.environ["AIGTM_BEARER"])]
    op.addheaders = _auth
    _plain = urllib.request.build_opener()
    _plain.addheaders = _auth
    urllib.request.install_opener(_plain)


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


def wait(job):
    for _ in range(60):
        j = call("GET", "/api/jobs/" + job)
        if j["status"] != "running":
            assert j["status"] == "done", j
            return j["result"]
        time.sleep(1)


call("POST", "/api/auth/login", {"email": "demo@aigtm.local", "password": os.environ["DEMO_PASSWORD"]})
acc = call("GET", "/api/records/account?limit=1")["items"][0]
c = call("POST", "/api/contacts", {"account_id": acc["id"], "name": "Smoke Test Person %d" % int(time.time()), "title": "Chief Operating Officer", "source_url": "https://example.com/leadership"})
call("POST", "/api/contacts", {"account_id": acc["id"], "name": "Bad Source", "source_url": "https://instagram.com/x"}, expect=400)
call("POST", "/api/outreach/draft", {"contact_id": c["id"]}, expect=400)  # unverified: blocked
call("POST", "/api/contacts/%s/verify" % c["id"], {"verified": True, "note": "smoke test"})
wait(call("POST", "/api/outreach/draft", {"contact_id": c["id"]})["job_id"])
seq = [s for s in call("GET", "/api/records/sequence")["items"] if s["contact_id"] == c["id"]][0]
print("sequence steps:", [(s["n"], s["channel"]) for s in seq["steps"]])
assert any(s["channel"] == "email" for s in seq["steps"]), "Default rule allows email"
call("POST", "/api/outreach/%s/sent" % seq["id"], {"n": 99}, expect=400)
call("POST", "/api/outreach/%s/sent" % seq["id"], {"n": 2}, expect=400)  # not approved: blocked
call("POST", "/api/outreach/%s/approve" % seq["id"], {"n": 2})
call("POST", "/api/outreach/%s/sent" % seq["id"], {"n": 2})
call("POST", "/api/outreach/%s/reply" % seq["id"], {"n": 2, "summary": "Asked for the checklist"})
lead = [l for l in call("GET", "/api/records/lead")["items"] if l["contact_id"] == c["id"]][0]
assert lead["status"] == "Engaged", lead["status"]
r = call("POST", "/api/leads/%s/stage" % lead["id"], {"stage": "Qualified", "note": "need and timing confirmed"})
h = call("GET", "/api/records/handover/" + r["handover"]["handover_id"])
print("handover:", len(h["signals"]), "signals,", len(h["discovery_questions"]), "questions,", len(h["outreach_history"]), "outreach items")
call("POST", "/api/handovers/%s/decide" % h["id"], {"decision": "accepted", "note": "smoke"})
assert call("GET", "/api/records/lead/" + lead["id"])["status"] == "Sales-ready"
wait(call("POST", "/api/plan/generate")["job_id"])
wait(call("POST", "/api/content/generate", {"type": "linkedin_post", "account_id": acc["id"]})["job_id"])
cfg = call("GET", "/api/config")["config"]
bad = dict(cfg["scoring"], weights=dict(cfg["scoring"]["weights"], icp_fit=99))
call("PUT", "/api/config", {"config": {"scoring": bad}}, expect=400)  # weights must total 100
print("funnel:", [(f["stage"], f["n"]) for f in call("GET", "/api/metrics")["funnel"]])
print("SMOKE TEST PASSED")
