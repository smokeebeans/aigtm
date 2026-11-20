"""Checks: dated manual signal, draft edit (needs re-approval), workspace delete and reset. Run against a local server."""
import os, sys
sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import call  # logs in on import (DEMO_PASSWORD)

me = call("GET", "/api/me")
# a throwaway workspace to delete
call("POST", "/api/workspaces", {"name": "Delete Me Test"})
me2 = call("GET", "/api/me")
tid = me2["tenant"]["id"]
call("DELETE", "/api/workspaces/" + tid, {"confirm_name": "wrong"}, expect=400)
call("DELETE", "/api/workspaces/" + tid, {"confirm_name": "Delete Me Test"})
assert all(w["tenant_id"] != tid for w in call("GET", "/api/me")["workspaces"])
# manual signal with analyst overrides
s = call("POST", "/api/signals/manual", {"url": "https://www.sebi.gov.in/", "company": "SEBI", "type": "regulatory", "strength": "Strong",
                                        "published": "2026-11-10", "relevance": 80, "relevance_note": "test note"})
assert s["type"] == "regulatory" and s["strength"] == "Strong" and s["extracted_by"] == "analyst", s
assert s["inference"]["relevance"] == 80 and s["published_at"], s
# draft edit resets approval
seq = call("GET", "/api/records/sequence")["items"][0]
n = [x for x in seq["steps"] if x["status"] != "sent"][0]["n"]
call("POST", "/api/outreach/%s/approve" % seq["id"], {"n": n})
call("POST", "/api/outreach/%s/edit" % seq["id"], {"n": n, "body": "Edited body text"})
st = [x for x in call("GET", "/api/records/sequence/" + seq["id"])["steps"] if x["n"] == n][0]
assert st["status"] == "draft" and st["body"] == "Edited body text", st
print("ADMIN ENDPOINTS PASSED")
