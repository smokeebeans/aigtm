"""Editable RM labels, weekly-review allocation, and workspace email settings (no real email is sent)."""
import os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import BASE, call
import smtpd_stub  # local fake SMTP server

uid = call("GET", "/api/me")["user"]["id"]
# 1. labels are editable and used by the inbox
call("PUT", "/api/delivery/settings", {"confirmations": {"followup": "Added to my pipeline review"}, "outreach_modes": {"self": "My team will reach out"}})
inbox = call("GET", "/api/inbox")
assert inbox["confirmations"]["followup"] == "Added to my pipeline review" and inbox["outreach_modes"]["self"] == "My team will reach out"
assert inbox["confirmations"]["contacted"] == "I have already reached out"

# 2. weekly allocation: approve without an RM, then allocate in a meeting
call("PUT", "/api/delivery/settings", {"allocation_mode": "weekly", "allocation_day": "Tuesday"})
st = call("GET", "/api/delivery/settings")
assert st["settings"]["allocation_mode"] == "weekly" and st["next_meeting"].startswith("Tue"), st
opp = call("GET", "/api/records/opportunity?limit=50")["items"][0]
for b in call("GET", "/api/records/brief?limit=200")["items"]:
    if b["opportunity_id"] == opp["id"]:
        call("DELETE", "/api/records/brief/" + b["id"])
sig = call("GET", "/api/records/signal?account_id=" + opp["account_id"])["items"][0]
call("POST", "/api/signals/%s/verify" % sig["id"], {"verified": True, "note": "t"})
b = call("POST", "/api/briefs/prepare", {"opportunity_id": opp["id"]})["brief"]
b = call("POST", "/api/briefs/%s/approve" % b["id"])
assert b["status"] == "approved"
assert not any(x["id"] == b["id"] for x in call("GET", "/api/inbox")["items"]), "approved but unallocated must not reach an RM"
q = call("GET", "/api/allocation")
assert any(x["id"] == b["id"] for x in q["queue"])
call("POST", "/api/allocation", {"items": []}, expect=400)
r = call("POST", "/api/allocation", {"items": [{"brief_id": b["id"], "rm_user_id": uid}], "mode": "weekly", "attendees": "EvolvWorks, Head of Sales", "note": "t"})
assert len(r["allocated"]) == 1 and not r["errors"], r
b = call("GET", "/api/records/brief/" + b["id"])
assert b["status"] == "released" and b["allocated_via"] == "weekly"
q = call("GET", "/api/allocation")
assert q["sessions"][0]["items"][0]["brief_id"] == b["id"]
# RM accepts with the custom label
r = call("POST", "/api/briefs/%s/respond" % b["id"], {"action": "actioned", "confirmation": "followup", "outreach": "self"})
assert r["response"]["confirmation_label"] == "Added to my pipeline review", r["response"]
call("PUT", "/api/delivery/settings", {"allocation_mode": "live", "confirmations": {}, "outreach_modes": {}})

# 3. email settings: saved per workspace, password never returned, test send through the local fake server
call("PUT", "/api/email/settings", {"host": "", "from": "x"}, expect=400)
e = call("PUT", "/api/email/settings", {"provider": "custom", "host": "127.0.0.1", "port": smtpd_stub.PORT, "user": "", "password": "secret-xyz",
                                        "from": "intel@example.com", "starttls": False})
assert e["configured"] and e["has_password"] and "password" not in e
assert "secret-xyz" not in str(call("GET", "/api/email/settings"))
t = call("POST", "/api/email/test", {"to": "rm@example.com"})
assert t["ok"], t
assert smtpd_stub.received and smtpd_stub.received[-1]["to"] == ["rm@example.com"]
assert call("GET", "/api/delivery/members")["smtp"] is True
call("GET", "/api/records/email_settings/x", expect=404)
call("DELETE", "/api/email/settings")
assert call("GET", "/api/delivery/members")["smtp"] is False
print("ALLOCATION + EMAIL SETTINGS PASSED")

# 4. RM actions + director overview
b = [x for x in call("GET", "/api/records/brief?limit=300")["items"] if x.get("released_at")][0]
call("POST", "/api/briefs/%s/email-sent" % b["id"], {"to": "Test Person", "note": "sent from Outlook"})
call("POST", "/api/briefs/%s/instruction" % b["id"], {"text": ""}, expect=400)
call("POST", "/api/briefs/%s/instruction" % b["id"], {"text": "Add the CFO as a contact"})
d = call("GET", "/api/director")
j = [x for x in d["journeys"] if x["id"] == b["id"]][0]
assert j["rm_emails"][-1]["note"] == "sent from Outlook" and j["instructions"][-1]["text"] == "Add the CFO as a contact"
assert d["kotak"]["emails_sent_by_rm"] >= 1 and d["evolvworks"]["instructions_open"] >= 1
assert any(f["what"] == "RM gave an instruction" and f["side"] == "rm" for f in d["feed"])
n = len(j["instructions"]) - 1
call("POST", "/api/briefs/%s/instruction/%d/done" % (b["id"], n))
assert [x for x in call("GET", "/api/director")["journeys"] if x["id"] == b["id"]][0]["instructions"][n]["done"]
print("DIRECTOR OVERVIEW PASSED")

# 5. email-only RM, reassign, per-RM live email
import random
em = "rm%d@example.com" % random.randint(1, 10**9)
call("POST", "/api/members", {"email": em, "name": "Test RM", "role": "sales"})
call("POST", "/api/members", {"email": "x" + em, "role": "analyst"}, expect=400)  # non-RMs still need a password
rm = [m for m in call("GET", "/api/delivery/members")["members"] if m["email"] == em][0]
b = [x for x in call("GET", "/api/records/brief?limit=300")["items"] if x.get("token") and x["status"] in ("released", "delivered", "parked")][0]
b2 = call("POST", "/api/briefs/%s/reassign" % b["id"], {"rm_user_id": rm["id"]})
assert b2["rm_email"] == em and b2["token"] == b["token"]
import urllib.request
from smoke_flow import op
html = op.open(urllib.request.Request(BASE + "/api/newsletters/live?rm=" + rm["id"], headers={"x-aigtm": "1"})).read().decode()
assert "Opportunity intelligence for Test RM" in html and b["token"] in html
print("EMAIL-ONLY RM + REASSIGN PASSED")

# 6. tracked RM emails (dispatch log)
call("POST", "/api/briefs/%s/reassign" % b["id"], {"rm_user_id": rm["id"]})
d = call("POST", "/api/dispatches", {"rm_user_id": rm["id"]})
assert d["status"] == "prepared" and "html" not in d
html = op.open(urllib.request.Request(BASE + "/api/dispatches/%s/html" % d["id"], headers={"x-aigtm": "1"})).read().decode()
assert "/v/" + d["token"] in html and "View it in your browser" in html
d = call("POST", "/api/dispatches/%s/sent" % d["id"], {"via": "gmail", "note": "t"})
assert d["status"] == "sent" and call("GET", "/api/records/brief/" + b["id"])["status"] in ("delivered", "parked")
urllib.request.urlopen(BASE + "/v/" + d["token"]).read()
log = call("GET", "/api/dispatches")
x = [y for y in log["dispatches"] if y["id"] == d["id"]][0]
assert x["opened_at"] and x["views"] == 1, x
call("POST", "/api/dispatches/%s/delivery" % d["id"], {"outcome": "not_received", "note": "quarantine"})
assert call("GET", "/api/dispatches")["open_follow_ups"] >= 1
call("POST", "/api/dispatches/%s/delivery" % d["id"], {"outcome": "confirmed"})
assert call("GET", "/api/director")["evolvworks"]["emails_confirmed"] >= 1
print("RM EMAIL LOG PASSED")
