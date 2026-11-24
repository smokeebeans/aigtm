"""End-to-end test of the intelligence delivery loop against a local server.
Discover -> validate -> release to RM -> email -> RM responds (Accept / Hold / Reject) -> lead + tracker updated.
Usage: DEMO_PASSWORD=... python tests/delivery_loop.py"""
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import BASE, call  # logs in (and runs the base smoke flow first)

me = call("GET", "/api/me")
uid = me["user"]["id"]
accs = call("GET", "/api/records/account?limit=50")["items"]
# every account gets an RM and a country
for a in accs:
    call("PATCH", "/api/records/account/" + a["id"], {"rm_user_id": uid, "country": "Singapore"})

# 1. prepare briefs from opportunities (needs at least one verified signal per account to release)
r = call("POST", "/api/briefs/prepare", {})
briefs = [b for b in call("GET", "/api/records/brief?limit=50")["items"] if b["status"] == "draft"]
assert briefs, "no draft briefs prepared"
b = briefs[0]
sig_ids = [s["signal_id"] for s in b["sources"]]
call("POST", "/api/briefs/%s/release" % b["id"], {"rm_user_id": uid}, expect=400 if not any(s["verified"] for s in b["sources"]) else 200)
if not any(s["verified"] for s in b["sources"]):
    call("POST", "/api/signals/%s/verify" % sig_ids[0], {"verified": True, "note": "test check"})
    call("DELETE", "/api/records/brief/" + b["id"])
    call("POST", "/api/briefs/prepare", {"opportunity_id": b["opportunity_id"]})
    b = [x for x in call("GET", "/api/records/brief?limit=50")["items"] if x["opportunity_id"] == b["opportunity_id"]][0]
    call("POST", "/api/briefs/%s/release" % b["id"], {"rm_user_id": uid})
b = call("GET", "/api/records/brief/" + b["id"])
assert b["status"] == "released" and b["token"], b["status"]

# 2. newsletter: sent through a local fake SMTP server configured as the workspace's email settings
import smtpd_stub
call("POST", "/api/newsletters/send", {}, expect=400)  # not set up yet -> buttons stay disabled
call("PUT", "/api/email/settings", {"provider": "custom", "host": "127.0.0.1", "port": smtpd_stub.PORT, "from": "intel@example.com", "starttls": False})
res = call("POST", "/api/newsletters/send", {})["results"]
print("newsletter:", res)
assert res and res[0]["sent"], res
import email as _email
_m = _email.message_from_string(smtpd_stub.received[-1]["data"])
_html = "".join(part.get_payload(decode=True).decode() for part in _m.walk() if part.get_content_type() == "text/html")
assert "/r/" + b["token"] in _html and "Accept" in _html, "response link missing from email"
html = urllib.request.urlopen(urllib.request.Request(BASE + "/api/newsletters/%s/html" % res[0]["newsletter_id"])).read() if False else None

# 3. RM opens the email and clicks Accept -> confirmation page -> submit
tok = b["token"]
page = urllib.request.urlopen(BASE + "/r/%s?a=actioned" % tok).read().decode()
assert "Confirm response" in page and "Accept" in page
data = urllib.parse.urlencode({"action": "actioned", "confirmation": "followup", "outreach": "evolvworks", "note": "Calling them Monday"}).encode()
done = urllib.request.urlopen(urllib.request.Request(BASE + "/r/" + tok, data=data)).read().decode()
assert "Recorded: Accepted" in done, done[:300]
b = call("GET", "/api/records/brief/" + b["id"])
assert b["status"] == "actioned" and b["response"]["via"] == "email" and b["opened_at"]
leads = call("GET", "/api/records/lead?limit=100")["items"]
lead = [l for l in leads if l["contact_id"] == b["contacts"][0]["contact_id"]][0] if b["contacts"] else None
if lead:
    assert lead["rm_response"]["label"] == "Accepted", lead.get("rm_response")
    print("lead updated:", lead["contact_name"], lead["status"], lead["rm_response"]["label"])

# 4. a second brief: Hold in the app, then Reject as incorrect via email link
others = [x for x in call("GET", "/api/records/brief?limit=50")["items"] if x["status"] == "draft"]
if others:
    o = others[0]
    for s in o["sources"][:1]:
        call("POST", "/api/signals/%s/verify" % s["signal_id"], {"verified": True, "note": "test"})
    call("DELETE", "/api/records/brief/" + o["id"])
    call("POST", "/api/briefs/prepare", {"opportunity_id": o["opportunity_id"]})
    o = [x for x in call("GET", "/api/records/brief?limit=50")["items"] if x["opportunity_id"] == o["opportunity_id"]][0]
    call("POST", "/api/briefs/%s/release" % o["id"], {"rm_user_id": uid})
    call("POST", "/api/briefs/%s/respond" % o["id"], {"action": "parked", "park_until": "2026-12-05"})
    assert call("GET", "/api/records/brief/" + o["id"])["status"] == "parked"
    call("POST", "/api/briefs/%s/respond" % o["id"], {"action": "rejected"}, expect=400)  # reason required
    data = urllib.parse.urlencode({"action": "rejected", "reason": "incorrect", "note": "Deal was cancelled"}).encode()
    urllib.request.urlopen(urllib.request.Request(BASE + "/r/" + call("GET", "/api/records/brief/" + o["id"])["token"], data=data)).read()
    o = call("GET", "/api/records/brief/" + o["id"])
    assert o["status"] == "rejected" and o["response"]["reason"] == "incorrect"
    sig = call("GET", "/api/records/signal/" + o["sources"][0]["signal_id"])
    assert sig["confidence"]["class"] == "Conflicting evidence", sig["confidence"]["class"]
    print("reject fed back: signal now", sig["confidence"]["class"])

# 5. sales handover: verify & email, RM holds it from the email
hos = [h for h in call("GET", "/api/records/handover?limit=50")["items"] if h["status"] == "pending"]
if hos:
    h = hos[0]
    call("POST", "/api/handovers/%s/email" % h["id"], {"rm_user_id": uid}, expect=400)  # verification note required
    r = call("POST", "/api/handovers/%s/email" % h["id"], {"rm_user_id": uid, "verification_note": "checked sources and contacts"})
    hb = call("GET", "/api/records/brief/" + r["brief_id"])
    data = urllib.parse.urlencode({"action": "parked", "park_until": "2026-12-01", "note": "Revisit after year-end"}).encode()
    urllib.request.urlopen(urllib.request.Request(BASE + "/r/" + hb["token"], data=data)).read()
    h2 = call("GET", "/api/records/handover/" + h["id"])
    l2 = call("GET", "/api/records/lead/" + h["lead_id"])
    assert h2["status"] == "needs_qualification" and l2["status"] == "Nurture" and l2["follow_up_date"] == "2026-12-01", (h2["status"], l2["status"])
    print("handover email -> Hold: handover", h2["status"], "| lead", l2["status"], l2["follow_up_date"])

# 6. tracker
t = call("GET", "/api/tracker")
print("tracker counts:", t["counts"], "| rms:", [(r["rm"], r["response_rate"]) for r in t["rms"]])
assert t["counts"]["actioned"] >= 1
# bad token
assert "not valid" in urllib.request.urlopen(BASE + "/r/" + "x" * 30).read().decode()
call("DELETE", "/api/email/settings")
print("DELIVERY LOOP PASSED")
