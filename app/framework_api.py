"""API for the AIGTM_Kotak_Framework. Every write passes through the rules in app/framework.py first.

Routes:
  GET  /api/framework/modules              module states and gate status for this workspace
  POST /api/framework/approvals            record a written Kotak approval (owner or admin)
  POST /api/framework/check                ask whether a module action is allowed right now
  POST /api/framework/sources              add a source-register entry
  POST /api/framework/funds                add a fund (Tab 1 and Tab 4 records)
  POST /api/framework/executives           track an executive (Tab 5, after list approval)
  POST /api/framework/deals                add a verified exchange deal signal (Tab 6, after activation)
  POST /api/framework/emerging             add an emerging India fund (Tab 3, after activation)
  POST /api/framework/sync/sec             read the SEC Form D feed and store new fund notices (Tab 1)
  POST /api/framework/sync/cbi             snapshot the Central Bank of Ireland fund registers (Tab 1)
  GET  /api/framework/records/{kind}       list records of one framework kind
"""
from fastapi import APIRouter, Body, HTTPException, Request

from . import auth, db
from . import framework as F
from . import cbi_register, sec_feed

router = APIRouter()

KINDS = {
    "fw_approval": "approval",
    "fw_source": "source",
    "fw_fund": "fund",
    "fw_exec": "executive",
    "fw_deal": "deal",
    "fw_emerging": "emerging",
    "fw_signal": "signal",
}
APPROVAL_GATES = {F.APPROVAL_POLICY, F.APPROVAL_PAID_SOURCE, F.APPROVAL_TARGET_LIST,
                  F.APPROVAL_EXEC_LIST, F.APPROVAL_ACTIVATE}


def _ctx(request: Request):
    c = auth.current(request)
    db.bind_actor(c.user)
    return c


def _approvals(tid):
    return {r.get("gate") for r in db.find(tid, "fw_approval", limit=500)}


def _gate(tid, module, action, paid_source=False):
    d = F.can_run(module, action, _approvals(tid), paid_source=paid_source)
    if not d.allowed:
        raise HTTPException(403, d.reason)


def _problems(problems):
    if problems:
        raise HTTPException(400, "; ".join(problems))


@router.get("/api/framework/modules")
def modules(request: Request):
    c = _ctx(request)
    return {"modules": F.module_summary(_approvals(c.tid))}


@router.post("/api/framework/approvals")
def record_approval(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    c.need("approve")
    gate = p.get("gate")
    if gate not in APPROVAL_GATES:
        raise HTTPException(400, "gate must be one of " + ", ".join(sorted(APPROVAL_GATES)))
    if not (p.get("evidence") or "").strip():
        raise HTTPException(400, "evidence is required (the written approval reference, e.g. an email or letter ID)")
    row, _ = db.put(c.tid, "fw_approval", {"gate": gate, "evidence": p["evidence"].strip(),
                                           "note": p.get("note", ""), "recorded_by": c.user["email"]})
    db.audit(c.tid, c.user, "framework.approval", "fw_approval", row["id"], gate)
    return row


@router.post("/api/framework/check")
def check(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    module = int(p.get("module", 0))
    d = F.can_run(module, p.get("action", "view"), _approvals(c.tid), paid_source=bool(p.get("paid_source")))
    return {"allowed": d.allowed, "reason": d.reason}


@router.post("/api/framework/sources")
def add_source(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    c.need("write")
    _problems(F.check_source(p))
    if p.get("free_or_paid") == "paid":
        _gate(c.tid, 1, "collect", paid_source=True)
    row, created = db.put(c.tid, "fw_source", {k: p.get(k, "") for k in
                          ("name", "url", "jurisdiction", "source_type", "access_method", "free_or_paid", "notes")},
                          dedup_key=p["url"].strip())
    return {"record": row, "created": created}


FUND_FIELDS = ("name", "jurisdiction", "pipeline", "strategy", "manager", "aum", "india_exposure",
               "priority", "tab", "source_url", "verification_status", "registration_number",
               "linkedin_url", "screenshot_ref", "linkedin_message", "email_draft", "rm_owner")


@router.post("/api/framework/funds")
def add_fund(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    c.need("write")
    _gate(c.tid, 1, "collect")
    _problems(F.check_fund_record(p) + F.check_priority_snapshot(p))
    row, created = db.put(c.tid, "fw_fund", {k: p.get(k, "") for k in FUND_FIELDS},
                          dedup_key=(p.get("name") or "").strip().lower() + "|" + (p.get("jurisdiction") or ""))
    return {"record": row, "created": created}


@router.post("/api/framework/executives")
def add_executive(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    c.need("write")
    _gate(c.tid, 5, "track")
    _problems(F.check_executive_movement(p))
    row, created = db.put(c.tid, "fw_exec", {k: p.get(k, "") for k in
                          ("name", "designation", "fund", "movement_type", "previous_designation",
                           "new_designation", "announcement_date", "effective_date", "source_url",
                           "verification_status", "screenshot_ref", "rm_owner")},
                          dedup_key=(p["name"].strip().lower() + "|" + (p.get("fund") or "") + "|"
                                     + (p.get("movement_type") or "") + "|" + (p.get("new_designation") or "")))
    return {"record": row, "created": created}


@router.post("/api/framework/deals")
def add_deal(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    c.need("write")
    _gate(c.tid, 6, "signal")
    _problems(F.check_exchange_disclosure(p))
    row, created = db.put(c.tid, "fw_deal", {k: p.get(k, "") for k in
                          ("security", "exchange", "deal_type", "buyer", "seller", "quantity", "price",
                           "transaction_date", "disclosure_url", "screenshot_ref", "rm_owner")},
                          dedup_key=p["disclosure_url"].strip())
    return {"record": row, "created": created}


@router.post("/api/framework/emerging")
def add_emerging(request: Request, p: dict = Body(...)):
    c = _ctx(request)
    c.need("write")
    _gate(c.tid, 3, "emerging_flag")
    if not (p.get("name") or "").strip() or not (p.get("source_url") or "").strip():
        raise HTTPException(400, "name and source_url are required")
    status = F.emerging_status(p)
    row, created = db.put(c.tid, "fw_emerging", {k: p.get(k, "") for k in
                          ("name", "jurisdiction", "source_url", "discovered_on", "registration_verified",
                           "registration_source_url", "rm_owner")},
                          status=status, dedup_key=p["source_url"].strip())
    return {"record": row, "created": created, "status": status}


@router.post("/api/framework/sync/sec")
def sync_sec(request: Request):
    c = _ctx(request)
    c.need("write")
    try:
        text = sec_feed.fetch_feed()
    except sec_feed.SecNotConfigured as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # network or SEC refusal: report, do not store anything
        raise HTTPException(502, "The SEC feed could not be read: %s" % e)
    items = sec_feed.parse_feed(text)
    new = 0
    for it in items:
        _, created = db.put(c.tid, "fw_signal", sec_feed.signal_from(it), dedup_key="sec:" + it["url"])
        new += 1 if created else 0
    return {"read": len(items), "new": new}


@router.post("/api/framework/sync/cbi")
def sync_cbi(request: Request):
    c = _ctx(request)
    c.need("write")
    try:
        recs = cbi_register.run_snapshot()
    except cbi_register.RegisterError as e:
        raise HTTPException(502, str(e))
    stored = new = 0
    errors = []
    for r in recs:
        if r.get("error"):
            errors.append(r["error"])
            continue
        stored += 1
        _, created = db.put(c.tid, "fw_signal", r,
                            dedup_key="cbi:%s:%s:%s" % (r["ctl"], r["as_at"], r["file_sha256"][:16]))
        new += 1 if created else 0
    return {"registers": stored, "new": new, "errors": errors}


@router.get("/api/framework/records/{kind}")
def list_framework(request: Request, kind: str, limit: int = 300):
    c = _ctx(request)
    if kind not in KINDS:
        raise HTTPException(404, "Unknown framework kind")
    return {"items": db.find(c.tid, kind, limit=min(limit, 2000))}
