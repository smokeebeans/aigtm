"""Human approval queue: lists pending items; handover approval needs a note and is recorded."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import call
q = call("GET", "/api/approvals")
print("pending:", {k: len(v) for k, v in q.items() if isinstance(v, list)})
acc = call("GET", "/api/records/account?limit=1")["items"][0]
c = call("POST", "/api/contacts", {"account_id": acc["id"], "name": "Approval Test %d" % __import__("time").time(), "title": "CFO", "source_url": "https://example.com/team"})
call("POST", "/api/contacts/%s/verify" % c["id"], {"verified": True, "note": "t"})
lead = call("POST", "/api/leads", {"contact_id": c["id"]})
hid = call("POST", "/api/leads/%s/stage" % lead["id"], {"stage": "Qualified"})["handover"]["handover_id"]
assert any(h["id"] == hid for h in call("GET", "/api/approvals")["handovers"])
call("POST", "/api/handovers/%s/approve" % hid, {}, expect=400)
call("POST", "/api/handovers/%s/approve" % hid, {"note": "checked"})
assert call("GET", "/api/records/handover/" + hid)["approval"]["by"]
assert not any(h["id"] == hid for h in call("GET", "/api/approvals")["handovers"])
print("APPROVALS PASSED")
