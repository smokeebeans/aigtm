"""Saved scan configuration drives the full scan workflow (not just a view filter)."""
import os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from smoke_flow import call

call("PUT", "/api/scan-config", {"strengths": ["Strong"], "types": [], "confidence": []})
cfg = call("GET", "/api/scan-config")
assert cfg["filter"]["strengths"] == ["Strong"] and "Strong" in cfg["label"]
job = call("POST", "/api/scan", {})["job_id"]
for _ in range(120):
    j = call("GET", "/api/jobs/" + job)
    if j["status"] != "running":
        break
    time.sleep(2)
assert j["status"] == "done", j
r = j["result"]
print("scan:", {k: r[k] for k in ("fetched", "new_signals", "opportunities", "briefs", "filter", "mode")})
run = call("GET", "/api/scan-config")["runs"][0]
assert run["id"] == r["scan_id"] and run["status"] == "done"
names = [s["step"] for s in run["steps"]]
assert names == ["Discovery", "Validation", "Scoring & strength", "Account mapping", "Evidence & confidence", "Opportunity identification", "Final output"], names
for sid in run.get("signal_ids", []):
    s = call("GET", "/api/records/signal/" + sid)
    assert s["strength"] == "Strong", s["strength"]
    assert [p["step"] for p in s["pipeline"]][:3] == ["Discovery", "Validation", "Scoring & strength"]
    assert any(p["step"] == "Opportunity" for p in s["pipeline"])
print("kept", len(run.get("signal_ids", [])), "signals, all Strong; steps:", [(x["step"], x["count"]) for x in run["steps"]])
# persistence: config still active
assert call("GET", "/api/scan-config")["filter"]["strengths"] == ["Strong"]
call("PUT", "/api/scan-config", {"types": [], "strengths": [], "confidence": []})
print("SCAN CONFIG PASSED")
