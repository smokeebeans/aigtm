"""Move rejected or on-hold intelligence back to Review & release (draft), for all workspaces.

Only briefs that were released to an RM and then rejected or put on hold are changed.
Handover cards are skipped. The RM's answer stays on the record, and each brief gets a history entry.

Dry run by default (lists what would change). Add --apply to write the changes.

Usage:
  DATABASE_URL=postgresql://... python scripts/reopen_rejected_briefs.py          # list only
  DATABASE_URL=postgresql://... python scripts/reopen_rejected_briefs.py --apply  # make the change
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import db  # noqa: E402  (db reads DATABASE_URL)

APPLY = "--apply" in sys.argv
ACTOR = {"email": "system (reopen rejected briefs script)"}


def candidates(tid):
    out = []
    for status in ("rejected", "parked"):
        for b in db.find(tid, "brief", status=status, limit=5000):
            if b.get("handover_id"):
                continue
            out.append(b)
    return out


def main():
    tenants = db.query("SELECT id, name FROM tenants")
    total = 0
    for t in tenants:
        tid = t["id"]
        briefs = candidates(tid)
        if not briefs:
            continue
        print("\nWorkspace: %s (%s)" % (t.get("name") or tid, tid))
        for b in briefs:
            resp = b.get("response") or {}
            print("  - %s | %s | RM: %s | %s by %s" % (
                b.get("account_name") or b.get("account_id"), (b.get("headline") or "")[:70],
                b.get("rm_name") or b.get("rm_email") or "-", b["status"], resp.get("by") or "-"))
            total += 1
            if APPLY:
                history = list(b.get("history") or []) + [{
                    "at": time.time(), "event": "back to review", "by": ACTOR["email"],
                    "note": "RM %s; returned to Review & release" % ("on hold" if b["status"] == "parked" else "rejected")}]
                db.update(tid, b["id"], {"released_at": None, "reviewer": None, "delivered_at": None, "history": history}, status="draft")
                db.audit(tid, ACTOR, "brief_reopened_for_review", "brief", b["id"], {"from": b["status"]})
    print("\n%s %d brief(s)." % ("Moved back to review:" if APPLY else "Would move back to review (dry run):", total))
    if not APPLY and total:
        print("Run again with --apply to make the change.")


if __name__ == "__main__":
    main()
