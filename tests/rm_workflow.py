"""RM workflow from client feedback: stage-1 review (link check, don't push) is separate from the RM decision;
Accept needs a one-click confirmation and an outreach choice; EvolvWorks outreach lands in the Outreach queue."""
import os, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import BASE, call

uid = call("GET", "/api/me")["user"]["id"]
opp0 = call("GET", "/api/records/opportunity?limit=50")["items"][0]
acc = call("GET", "/api/records/account/" + opp0["account_id"])
call("PATCH", "/api/records/account/" + acc["id"], {"rm_user_id": uid, "country": "Singapore"})
c = call("POST", "/api/contacts", {"account_id": acc["id"], "name": "RM Flow %d" % time.time(), "title": "COO", "source_url": "https://example.com/team",
                                   "profile_url": "https://www.linkedin.com/in/example"})
call("POST", "/api/contacts/%s/verify" % c["id"], {"verified": True, "note": "t"})
sig = call("GET", "/api/records/signal?account_id=" + acc["id"])["items"][0]
call("POST", "/api/signals/%s/verify" % sig["id"], {"verified": True, "note": "t"})
for b in call("GET", "/api/records/brief?limit=200")["items"]:
    if b["account_id"] == acc["id"] and b["status"] == "draft":
        call("DELETE", "/api/records/brief/" + b["id"])
opp = opp0
b = call("POST", "/api/briefs/prepare", {"opportunity_id": opp["id"]})["brief"]
# stage 1: link check + don't push + release anyway
b = call("POST", "/api/briefs/%s/check-links" % b["id"])
assert b["links_checked_at"] and all("link_status" in x for x in b["sources"]), b["sources"]
call("POST", "/api/briefs/%s/withhold" % b["id"], {}, expect=400)
call("POST", "/api/briefs/%s/withhold" % b["id"], {"note": "not relevant this quarter"})
assert call("GET", "/api/records/brief/" + b["id"])["status"] == "withheld"
assert any(x["id"] == b["id"] for x in call("GET", "/api/approvals")["withheld"])
call("POST", "/api/briefs/%s/release" % b["id"], {"rm_user_id": uid})
# RM inbox: contact, LinkedIn, email template, score
inbox = call("GET", "/api/inbox?mine=1")
item = [x for x in inbox["items"] if x["id"] == b["id"]][0]
assert item["email_template"]["subject"] and item["email_template"]["body"], item["email_template"]
assert item["contacts"] and "score_breakdown" in item
print("inbox item:", item["email_template"]["subject"], "| score", item["score"], "| linkedin", any(x.get("profile_url") for x in item["contacts"]))
# Accept needs confirmation + outreach choice
call("POST", "/api/briefs/%s/respond" % b["id"], {"action": "actioned"}, expect=400)
call("POST", "/api/briefs/%s/respond" % b["id"], {"action": "actioned", "confirmation": "note"}, expect=400)
call("POST", "/api/briefs/%s/respond" % b["id"], {"action": "actioned", "confirmation": "tracking", "outreach": "evolvworks"})
b2 = call("GET", "/api/records/brief/" + b["id"])
assert b2["status"] == "actioned" and b2["outreach"]["mode"] == "evolvworks" and b2["outreach"]["sequence_id"], b2.get("outreach")
seq = call("GET", "/api/records/sequence/" + b2["outreach"]["sequence_id"])
assert seq["outreach_mode"] == "evolvworks" and seq["execution_status"] == "EvolvWorks to execute"
t = call("GET", "/api/tracker?rm=me")
assert t["rm_view"] and t["counts"]["outreach_evolvworks"] >= 1 and t["confirmations"], t["counts"]
# email previews render both designs
for style in ("rich", "simple"):
    req = urllib.request.Request(BASE + "/api/newsletters/preview?style=" + style)
    from smoke_flow import op
    html = op.open(req).read().decode()
    assert "Ready-to-use email" in html and "Further reading" in html and "Accept" in html, style
print("RM WORKFLOW PASSED")
