"""AIGTM API server (FastAPI). Run: python -m app.main  (or uvicorn app.main:app)."""
import csv
import io
import os
import re
import secrets
import time
import urllib.error

from fastapi import Body, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from fastapi.responses import HTMLResponse

from . import ai, auth, compliance as CP, config as C, db, delivery as D, engagement as E, intelligence as I, jobs, seed, sources
from . import undo_policy as UP
from . import framework_api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
app = FastAPI(title="AIGTM", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.include_router(framework_api.router)
app.mount("/static", StaticFiles(directory=os.path.join(ROOT, "static")), name="static")

KINDS = {"signal", "opportunity", "account", "contact", "sequence", "content", "lead", "activity", "handover", "plan", "list", "brief", "newsletter"}
EDITABLE = {
    "signal": {"pinned", "notes", "company", "country"},
    "brief": {"headline", "what_happened", "why_it_matters", "recommended_action"},
    "opportunity": {"what_happened", "why_it_matters", "business_problem", "relevant_offer", "why_buyer", "business_impact",
                    "recommended_approach", "rationale", "owner", "notes", "open_questions"},
    "account": {"name", "website", "facts", "field_sources", "inference", "ecosystem", "lists", "excluded", "excluded_reason", "notes", "owner",
                "verification", "country", "rm_user_id"},
    "contact": {"name", "title", "department", "seniority", "role", "profile_url", "email", "phone", "region", "lawful_basis",
                "verification_note", "notes", "opportunity_id"},
    "lead": {"owner", "follow_up_date", "notes", "engagement"},
    "content": {"title", "body", "persona", "funnel_stage"},
    "handover": {"owner", "recommended_approach", "discovery_questions", "risks"},
    "plan": {"phases", "kpis"},
    "list": {"name", "description"},
}
OPP_STATUSES = set(I.OPP_STATUSES)


@app.on_event("startup")
def startup():
    db.init()
    CP.init()
    jobs.mark_stale()
    seed.ensure_seed()
    jobs.start_scheduler(run_scheduled)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # Every write is journaled under one action, so it can be undone from Activity & undo or the confirmation toast.
    batch = None
    path = request.url.path
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and path.startswith("/api/"):
        label, policy, note = UP.describe(request.method, path)
        batch = db.begin_batch(label, request.method, path, reversible=policy != UP.BLOCKED, note=note)
    resp = await call_next(request)
    if batch and batch["created"]:
        resp.headers["X-Undo-Batch"] = batch["id"]
        resp.headers["X-Undo-Reversible"] = "1" if batch["reversible"] else "0"
        resp.headers["X-Undo-Note"] = UP.header_value(batch["note"])
        resp.headers["X-Undo-Label"] = UP.header_value(batch["label"])
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    preview = request.url.path.startswith(("/p/", "/v/", "/api/newsletters/", "/api/dispatches/"))
    if not preview:
        h.setdefault("X-Frame-Options", "DENY")  # email previews may be shown inside the app
    # Content-Security-Policy: no inline or third-party scripts; styles may be inline (the app sets style attributes).
    h.setdefault("Content-Security-Policy",
                 "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                 "img-src 'self' data: https:; font-src 'self' data:; connect-src 'self'; "
                 "object-src 'none'; base-uri 'self'; form-action 'self'; "
                 + ("frame-ancestors 'self'" if preview else "frame-ancestors 'none'"))
    if auth.secure_cookies():
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


@app.exception_handler(ValueError)
def value_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ai.AIUnavailable)
def ai_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=503)


def _password_change(uid, write):
    """Journal a password change so Undo can restore the old one. Needs AIGTM_JOURNAL_KEY; without it the change is not undoable."""
    tids = [m["tenant_id"] for m in db.query("SELECT tenant_id FROM memberships WHERE user_id=?", (uid,))]
    if not db.journal_key_configured():
        db.mark_irreversible("Password changes cannot be undone until the journal key (AIGTM_JOURNAL_KEY) is set.", tids[0] if tids else None)
        write()
        return
    with db.journaled("password", tids[0] if tids else None, uid, "password"):
        write()


def ctx(request, need_tenant=True):
    c = auth.current(request, need_tenant)
    db.bind_actor(c.user)
    return c


def set_cookie(resp, token):
    resp.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=auth.secure_cookies())


# ------------------------------------------------------------------ pages

@app.get("/")
def index():
    return FileResponse(os.path.join(ROOT, "static", "index.html"))


@app.get("/healthz")
def healthz():
    db.one("SELECT 1 AS ok")
    return {"ok": True}


# ------------------------------------------------------------------ auth & workspaces

@app.post("/api/auth/register")
def register(request: Request, p: dict = Body(...)):
    if os.environ.get("AIGTM_ALLOW_SIGNUP", "1") != "1":
        raise HTTPException(403, "Sign-up is closed. Ask a workspace owner to add you.")
    email, pw = (p.get("email") or "").strip().lower(), p.get("password") or ""
    if not re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(400, "Use a valid email")
    if CP.password_problem(pw):
        raise HTTPException(400, "Password: " + CP.password_problem(pw))
    if not p.get("accept_terms"):
        raise HTTPException(400, "Please accept the Terms and the Privacy Policy")
    if db.one("SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "That email already has an account")
    uid = auth.create_user(email, p.get("name") or email.split("@")[0], pw)
    CP.accept({"id": uid, "email": email}, CP.CONSENT_DOCS)
    tid = None
    if p.get("workspace_name"):
        tid = new_workspace(p["workspace_name"], uid, p.get("website", ""))
    resp = JSONResponse({"ok": True})
    set_cookie(resp, auth.start_session(uid, tid))
    return resp


@app.post("/api/auth/login")
def login(request: Request, p: dict = Body(...)):
    email = (p.get("email") or "").strip().lower()
    key = email + "|" + (request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else ""))
    if CP.login_blocked(key):
        raise HTTPException(429, "Too many failed attempts. Wait 15 minutes and try again.")
    u = db.one("SELECT * FROM users WHERE email=?", (email,))
    if not u or not auth.check_pw(p.get("password") or "", u["pw_hash"]):
        CP.login_failed(key)
        time.sleep(0.5)
        raise HTTPException(401, "Wrong email or password")
    CP.login_ok(key)
    resp = JSONResponse({"ok": True})
    set_cookie(resp, auth.start_session(u["id"]))
    return resp


@app.post("/api/auth/logout")
def logout(request: Request):
    tok = request.cookies.get(auth.COOKIE)
    if tok:
        auth.end_session(tok)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.get("/api/me")
def me(request: Request):
    c = ctx(request, need_tenant=False)
    out = {"user": c.user, "workspaces": auth.memberships(c.user["id"]), "ai": ai.providers_available(), "tenant": None,
           "consents_needed": CP.consents_needed(c.user["id"]), "policy_version": CP.VERSION}
    if c.tenant:
        out["tenant"] = {"id": c.tid, "name": c.tenant["name"], "is_sample": c.tenant["is_sample"], "role": c.role,
                         "perms": sorted(auth.ROLE_PERMS[c.role])}
    return out


def new_workspace(name, owner_id, website=""):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "workspace"
    base, i = slug, 1
    while db.one("SELECT id FROM tenants WHERE slug=?", (slug,)):
        i += 1
        slug = "%s-%d" % (base, i)
    tid = db.create_tenant(name, slug, C.normalise(C.default_config(name, website)))
    auth.add_member(owner_id, tid, "owner")
    db.audit(tid, {"id": owner_id}, "workspace_created", None, None, {"name": name})
    return tid


@app.post("/api/workspaces")
def create_workspace(request: Request, p: dict = Body(...)):
    c = ctx(request, need_tenant=False)
    if not (p.get("name") or "").strip():
        raise HTTPException(400, "Workspace name required")
    tid = new_workspace(p["name"].strip(), c.user["id"], p.get("website", ""))
    auth.switch_tenant(c.token, c.user["id"], tid)
    return {"tenant_id": tid}


@app.delete("/api/workspaces/{tid}")
def delete_workspace(request: Request, tid: str, p: dict = Body(default={})):
    """Permanently delete a workspace and all its data. Owner only; the name must be typed to confirm."""
    c = ctx(request, need_tenant=False)
    m = db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (c.user["id"], tid))
    if not m or m["role"] != "owner":
        raise HTTPException(403, "Only an owner of that workspace can delete it")
    t = db.get_tenant(tid)
    if (p.get("confirm_name") or "").strip() != t["name"]:
        raise HTTPException(400, "Type the workspace name exactly to confirm deletion")
    for table in ("records", "jobs", "usage", "memberships"):
        db.execute("DELETE FROM %s WHERE tenant_id=?" % table, (tid,))
    db.execute("UPDATE sessions SET tenant_id=NULL WHERE tenant_id=?", (tid,))
    db.execute("DELETE FROM tenants WHERE id=?", (tid,))
    db.audit(None, c.user, "workspace_deleted", None, tid, {"name": t["name"]})
    rest = auth.memberships(c.user["id"])
    if rest:
        auth.switch_tenant(c.token, c.user["id"], rest[0]["tenant_id"])
    return {"ok": True}


@app.post("/api/workspaces/reset")
def reset_workspace(request: Request, p: dict = Body(default={})):
    """Delete all pipeline data in the current workspace, keeping its configuration, users and audit log."""
    c = ctx(request)
    if c.role != "owner":
        raise HTTPException(403, "Only an owner can reset a workspace")
    if (p.get("confirm_name") or "").strip() != c.tenant["name"]:
        raise HTTPException(400, "Type the workspace name exactly to confirm")
    rows = db.query("SELECT id FROM records WHERE tenant_id=?", (c.tid,))
    n = len(rows)
    for r in rows:  # one at a time, so each deleted record can be restored by Undo
        db.delete(c.tid, r["id"])
    db.execute("DELETE FROM jobs WHERE tenant_id=?", (c.tid,))
    db.execute("UPDATE tenants SET is_sample=0 WHERE id=?", (c.tid,))
    db.audit(c.tid, c.user, "workspace_reset", None, None, {"records_deleted": n})
    return {"ok": True, "records_deleted": n}


@app.post("/api/me")
def update_me(request: Request, p: dict = Body(...)):
    """Change your own name or sign-in email. Requires your current password."""
    c = ctx(request, need_tenant=False)
    u = db.one("SELECT * FROM users WHERE id=?", (c.user["id"],))
    if not auth.check_pw(p.get("password") or "", u["pw_hash"]):
        raise HTTPException(403, "Current password is wrong")
    email = (p.get("email") or u["email"]).strip().lower()
    if not re.match(r"[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(400, "Enter a valid email")
    if email != u["email"] and db.one("SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "That email is already used")
    jtid = c.tid or (db.one("SELECT tenant_id FROM memberships WHERE user_id=? LIMIT 1", (u["id"],)) or {}).get("tenant_id")
    with db.journaled("users", jtid, u["id"], "user"):
        db.execute("UPDATE users SET email=?, name=? WHERE id=?", (email, (p.get("name") or u["name"]).strip(), u["id"]))
    if p.get("new_password"):
        if CP.password_problem(p["new_password"]):
            raise HTTPException(400, "New password: " + CP.password_problem(p["new_password"]))
        _password_change(u["id"], lambda: db.execute("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_pw(p["new_password"]), u["id"])))
        db.execute("DELETE FROM sessions WHERE user_id=? AND token<>?", (u["id"], c.token))  # sign out other devices
    return {"ok": True}


@app.post("/api/workspaces/switch")
def switch(request: Request, p: dict = Body(...)):
    c = ctx(request, need_tenant=False)
    auth.switch_tenant(c.token, c.user["id"], p.get("tenant_id"))
    return {"ok": True}


# ------------------------------------------------------------------ Module 1: setup

@app.get("/api/config")
def get_config(request: Request):
    c = ctx(request)
    return {"config": c.tenant["config"], "completeness": C.setup_completeness(c.tenant["config"]), "issues": C.validate(c.tenant["config"]),
            "signal_types": C.SIGNAL_TYPES, "weight_labels": C.WEIGHT_LABELS, "news_regions": list(sources.NEWS_REGIONS)}


@app.put("/api/config")
def put_config(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("configure")
    cfg = C.normalise(dict(c.tenant["config"], **(p.get("config") or {})))
    for k in ("last_scan_at",):
        if c.tenant["config"]["signals"].get(k):
            cfg["signals"][k] = c.tenant["config"]["signals"][k]
    issues = C.validate(cfg)
    if issues:
        raise HTTPException(400, " ".join(issues))
    db.save_tenant_config(c.tid, cfg, name=cfg["company"]["name"] or None)
    db.audit(c.tid, c.user, "config_saved", None, None, {"sections": list((p.get("config") or {}).keys())})
    if "scoring" in (p.get("config") or {}) or "icp" in (p.get("config") or {}):
        I.rescore_all(db.get_tenant(c.tid))
    return {"ok": True}


@app.post("/api/setup/assistant")
def assistant(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("configure")
    site_text = ""
    if p.get("website"):
        try:
            url = p["website"] if p["website"].startswith("http") else "https://" + p["website"]
            site_text = sources.fetch_page(url)["text"]
        except Exception:
            site_text = ""
    proposal = E.setup_assistant(c.tenant, p.get("text", ""), site_text)
    merged = E.merge_config(c.tenant["config"], proposal)
    return {"proposal": merged, "read_website": bool(site_text)}


# ------------------------------------------------------------------ generic records

def _filter(rows, q):
    if not q:
        return rows
    q = q.lower()
    return [r for r in rows if q in str(r).lower()]


@app.get("/api/records/{kind}")
def list_records(request: Request, kind: str, account_id: str = None, status: str = None, parent_id: str = None, q: str = None, limit: int = 300,
                 country: str = None):
    c = ctx(request)
    if kind not in KINDS:
        raise HTTPException(404, "Unknown kind")
    rows = db.find(c.tid, kind, account_id=account_id, status=status, parent_id=parent_id, limit=min(limit, 2000))
    if country and kind not in ("plan", "list", "activity", "newsletter"):
        ids = E.account_ids_for(c.tid, country)
        rows = [r for r in rows if E.in_market(r, ids) or (kind == "signal" and not r.get("account_id") and E.country_match(r.get("country"), country))]
    if kind == "brief":
        # Show each brief's verified contacts (with LinkedIn) and list briefs that have a LinkedIn contact first.
        D.live_view(c.tenant, rows)
        rows = sorted(rows, key=lambda b: 0 if any(x.get("profile_url") for x in (b.get("contacts") or [])) else 1)
    return {"items": _filter(rows, q)}


@app.get("/api/records/{kind}/{rid}")
def get_record(request: Request, kind: str, rid: str):
    c = ctx(request)
    if kind not in KINDS:
        raise HTTPException(404, "Unknown kind")
    r = db.get(c.tid, rid, kind)
    if not r:
        raise HTTPException(404, "Not found")
    return r


@app.patch("/api/records/{kind}/{rid}")
def patch_record(request: Request, kind: str, rid: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("write" if kind != "lead" else "read")
    if kind == "lead" and not (c.can("write") or c.can("sales")):
        raise HTTPException(403, "Not allowed")
    r = db.get(c.tid, rid, kind)
    if not r:
        raise HTTPException(404, "Not found")
    patch = {k: v for k, v in p.items() if k in EDITABLE.get(kind, set())}
    # Text written or edited by a person is labelled as analyst work, not AI output.
    if kind in ("opportunity", "content", "handover") and set(patch) - {"owner", "notes"}:
        patch["generated_by"] = "analyst (%s)" % c.user["email"]
    status = None
    if kind == "opportunity" and p.get("status") in OPP_STATUSES:
        status = p["status"]
    if kind == "content" and p.get("status") in ("draft", "approved", "archived"):
        c.need("approve") if p["status"] == "approved" else None
        status = p["status"]
        if status == "approved":
            patch["approved_by"] = c.user["email"]
    if kind == "signal" and p.get("status") in ("new", "reviewed", "dismissed", "promoted"):
        status = p["status"]
    out = db.update(c.tid, rid, patch, status=status)
    if kind == "signal" and "company" in patch:
        acc = I.link_signal_to_account(db.get_tenant(c.tid), out)
        if acc:
            I.refresh_confidence_for_account(db.get_tenant(c.tid), acc["id"])
            I.score_account(db.get_tenant(c.tid), acc["id"])
    if kind in ("account", "contact") and patch:
        aid = rid if kind == "account" else r["account_id"]
        I.score_account(db.get_tenant(c.tid), aid)
    db.audit(c.tid, c.user, "edit", kind, rid, {"fields": list(patch) + (["status"] if status else [])})
    return db.get(c.tid, rid)


@app.delete("/api/records/{kind}/{rid}")
def delete_record(request: Request, kind: str, rid: str):
    c = ctx(request)
    c.need("configure")
    if not db.get(c.tid, rid, kind):
        raise HTTPException(404, "Not found")
    db.delete(c.tid, rid)
    db.audit(c.tid, c.user, "delete", kind, rid)
    return {"ok": True}


# ------------------------------------------------------------------ Modules 2-4: signals, opportunities, confidence

@app.post("/api/scan")
def scan(request: Request, p: dict = Body(default={})):
    c = ctx(request)
    c.need("write")
    return {"job_id": jobs.start(c.tid, "scan", I.run_scan, c.tid, c.user, query_override=(p.get("query") or None))}


@app.get("/api/scan-config")
def get_scan_config(request: Request):
    c = ctx(request)
    flt = I.scan_filter(c.tenant["config"])
    runs = db.find(c.tid, "scan_run", limit=5)
    return {"filter": flt, "label": I.filter_label(flt), "runs": runs, "confidence_classes": I.CONF_CLASSES,
            "strengths": list(C.STRENGTH_POINTS), "types": [{"key": t["key"], "label": t["label"]} for t in C.SIGNAL_TYPES]}


@app.put("/api/scan-config")
def put_scan_config(request: Request, p: dict = Body(...)):
    """Save which signals the next scans look for and keep (type, strength, confidence). Stays active until changed."""
    c = ctx(request)
    c.need("write")
    cfg = c.tenant["config"]
    keys = [t["key"] for t in C.SIGNAL_TYPES]
    flt = {"types": [t for t in p.get("types") or [] if t in keys], "strengths": [x for x in p.get("strengths") or [] if x in C.STRENGTH_POINTS],
           "confidence": [x for x in p.get("confidence") or [] if x in I.CONF_CLASSES], "saved_at": time.time(), "saved_by": c.user["email"]}
    cfg["signals"]["scan_filter"] = flt
    db.save_tenant_config(c.tid, cfg)
    db.audit(c.tid, c.user, "scan_config_saved", None, None, {"filter": I.filter_label(I.scan_filter(cfg))})
    return {"filter": I.scan_filter(cfg), "label": I.filter_label(I.scan_filter(cfg))}


@app.post("/api/signals/manual")
def manual_signal(request: Request, p: dict = Body(...)):
    """Add a signal from a URL the analyst found. The page is fetched so the evidence is real."""
    c = ctx(request)
    c.need("write")
    url = (p.get("url") or "").strip()
    if not url.startswith("http"):
        raise HTTPException(400, "Paste the full source URL")
    try:
        page = sources.fetch_page(url)
    except urllib.error.HTTPError as e:
        # The publisher refused our request (often 403 for automated fetches). Say so, instead of a 500.
        raise HTTPException(422, "The source site refused the request (HTTP %s). Open the link in a browser to check it, then add the signal by hand." % e.code)
    except Exception:
        raise HTTPException(422, "Could not load that page. Check the link opens in a browser, then try again.")
    item = {"title": page["title"] or url, "link": page["url"], "summary": page["description"] or page["text"][:500],
            "published": None, "publisher": sources.domain_of(page["url"]), "publisher_domain": sources.domain_of(page["url"]), "via": "manual"}
    stored, _ = I.ingest_items(c.tenant, [item], c.user)
    if not stored:
        # The analyst asserted relevance: store it as reviewed rather than silently drop it.
        data = {"company": p.get("company") or "Unidentified", "company_in_source": I._in_text(p.get("company", ""), page["text"]),
                "type": p.get("type") or "initiative", "type_label": I._type_label(p.get("type") or "initiative"), "title": item["title"],
                "facts": {"headline": item["title"], "summary": item["summary"], "evidence_quote": item["title"], "publisher": item["publisher"], "published_at": None},
                "description": item["title"], "source_url": item["link"], "publisher": item["publisher"], "publisher_domain": item["publisher_domain"],
                "authority": sources.authority_of(item["publisher_domain"]), "published_at": None, "detected_at": time.time(),
                "inference": {"relevance": 50, "relevance_note": "Added manually by %s" % c.user["email"], "recommended_action": "Qualify", "by": "human"},
                "strength": p.get("strength") or "Medium", "conflict": False, "extracted_by": "human", "verified_by_human": False, "pinned": False}
        rec, _ = db.put(c.tid, "signal", data, status="reviewed", dedup_key=I.signal_dedup_key(item))
        stored = [rec]
    sig = stored[0]
    # The analyst's own reading of the source overrides the automatic classification.
    over = {"extracted_by": "analyst", "inference": dict(sig.get("inference") or {}, by="analyst (%s)" % c.user["email"])}
    if p.get("company"):
        over.update(company=p["company"], company_in_source=I._in_text(p["company"], page["title"] + " " + page["text"]))
    if p.get("type") in [t["key"] for t in C.SIGNAL_TYPES]:
        over.update(type=p["type"], type_label=I._type_label(p["type"]))
    if p.get("strength") in C.STRENGTH_POINTS:
        over["strength"] = p["strength"]
    if p.get("published"):
        try:
            ts = time.mktime(time.strptime(p["published"][:10], "%Y-%m-%d")) + 43200
            over["published_at"] = ts
            over["facts"] = dict(sig.get("facts") or {}, published_at=ts)
        except ValueError:
            raise HTTPException(400, "Published date must be YYYY-MM-DD")
    if p.get("relevance") is not None or p.get("relevance_note") or p.get("recommended_action"):
        inf = over["inference"]
        if p.get("relevance") is not None:
            inf["relevance"] = max(0, min(100, int(p["relevance"])))
        inf["relevance_note"] = p.get("relevance_note") or inf.get("relevance_note", "")
        inf["recommended_action"] = p.get("recommended_action") or inf.get("recommended_action", "")
    if p.get("evidence_quote") and I._in_text(p["evidence_quote"], page["title"] + " " + page["description"] + " " + page["text"]):
        over["facts"] = dict(over.get("facts") or sig.get("facts") or {}, evidence_quote=p["evidence_quote"])
    if p.get("description"):
        over["description"] = p["description"]
    if p.get("country"):
        over["country"] = p["country"].strip()
    sig = db.update(c.tid, sig["id"], over, status="reviewed")
    acc = I.link_signal_to_account(c.tenant, sig)
    if acc:
        I.refresh_confidence_for_account(c.tenant, acc["id"])
        I.score_account(c.tenant, acc["id"])
    else:
        I.refresh_confidence_unlinked(c.tenant)
    db.audit(c.tid, c.user, "manual_signal", "signal", sig["id"], {"url": url})
    return db.get(c.tid, sig["id"])


@app.post("/api/signals/{sid}/verify")
def verify_signal(request: Request, sid: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    s = db.get(c.tid, sid, "signal")
    if not s:
        raise HTTPException(404, "Not found")
    patch = {"company_in_source": True} if p.get("verified") else {}
    db.update(c.tid, sid, dict(patch, **{"verified_by_human": bool(p.get("verified")), "human_conflict": bool(p.get("conflict")),
                           "verified_by": c.user["email"], "verified_at": time.time(), "verification_note": p.get("note", "")}), status="reviewed")
    if s.get("account_id"):
        I.refresh_confidence_for_account(c.tenant, s["account_id"])
        I.score_account(c.tenant, s["account_id"])
    else:
        I.refresh_confidence_unlinked(c.tenant)
    db.audit(c.tid, c.user, "verify_signal", "signal", sid, p)
    return db.get(c.tid, sid)


LINK_STATUSES = {"works", "broken", "not_checked"}


@app.post("/api/signals/{sid}/link-status")
def set_signal_link_status(request: Request, sid: str, p: dict = Body(...)):
    """Record whether the source link opens. Separate from human verification: never changes verified_by_human."""
    c = ctx(request)
    c.need("write")
    s = db.get(c.tid, sid, "signal")
    if not s:
        raise HTTPException(404, "Not found")
    status = p.get("status")
    if status not in LINK_STATUSES:
        raise HTTPException(400, "status must be one of: works, broken, not_checked")
    db.update(c.tid, sid, {"link_status": status, "link_checked_at": time.time(), "link_checked_by": c.user["email"]})
    db.audit(c.tid, c.user, "link_status_signal", "signal", sid, {"status": status})
    return db.get(c.tid, sid)


@app.post("/api/signals/{sid}/opportunity")
def signal_to_opp(request: Request, sid: str):
    c = ctx(request)
    c.need("write")
    s = db.get(c.tid, sid, "signal")
    if not s:
        raise HTTPException(404, "Not found")
    if not s.get("account_id"):
        raise HTTPException(400, "Set the company on this signal first, so it links to an account")
    ex = db.find_by_dedup(c.tid, "opportunity", sid)
    rec = ex or I.build_opportunity(c.tenant, s, user=c.user)
    I.score_account(c.tenant, s["account_id"])
    db.audit(c.tid, c.user, "build_opportunity", "opportunity", rec["id"] if rec else None)
    return rec


@app.post("/api/accounts/{aid}/confidence/validate")
def validate_confidence(request: Request, aid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")
    acc = db.get(c.tid, aid, "account")
    sc = dict(acc.get("search_confidence") or {}, human_validated=bool(p.get("validated", True)), validated_by=c.user["email"], validated_at=time.time())
    db.update(c.tid, aid, {"search_confidence": sc})
    I.score_account(c.tenant, aid)
    db.audit(c.tid, c.user, "validate_confidence", "account", aid, p)
    return {"ok": True}


# ------------------------------------------------------------------ Modules 5-7: accounts, decision makers, scoring

@app.post("/api/accounts")
def add_account(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    if not (p.get("name") or "").strip():
        raise HTTPException(400, "Account name required")
    acc = I.get_or_create_account(c.tenant, p["name"], origin="manual", website=(p.get("website") or "").strip())
    patch = {}
    if p.get("website"):
        patch["website"] = p["website"].strip()
    if p.get("list_id"):
        patch["lists"] = list(set((acc.get("lists") or []) + [p["list_id"]]))
    if p.get("industry"):
        patch["facts"] = dict(acc.get("facts") or {}, industry=p["industry"])
        patch["field_sources"] = dict(acc.get("field_sources") or {}, industry="entered by " + c.user["email"])
    if patch:
        db.update(c.tid, acc["id"], patch)
    I.score_account(c.tenant, acc["id"])
    db.audit(c.tid, c.user, "add_account", "account", acc["id"])
    return db.get(c.tid, acc["id"])


@app.post("/api/accounts/{aid}/enrich")
def enrich(request: Request, aid: str):
    c = ctx(request)
    c.need("write")
    return {"job_id": jobs.start(c.tid, "enrich", I.enrich_account, c.tid, aid, c.user)}


@app.post("/api/accounts/{aid}/rescore")
def rescore(request: Request, aid: str):
    c = ctx(request)
    I.refresh_confidence_for_account(c.tenant, aid)
    return I.score_account(c.tenant, aid)


@app.get("/api/accounts/{aid}/full")
def account_full(request: Request, aid: str):
    """The connected view: everything the platform knows about one account, in pipeline order."""
    c = ctx(request)
    acc = db.get(c.tid, aid, "account")
    if not acc:
        raise HTTPException(404, "Not found")
    leads = db.find(c.tid, "lead", account_id=aid)
    return {
        "account": acc,
        "signals": db.find(c.tid, "signal", account_id=aid),
        "opportunities": db.find(c.tid, "opportunity", account_id=aid),
        "contacts": db.find(c.tid, "contact", account_id=aid),
        "committee": I.committee_coverage(c.tenant, aid),
        "sequences": db.find(c.tid, "sequence", account_id=aid),
        "content": db.find(c.tid, "content", account_id=aid),
        "leads": leads,
        "handovers": db.find(c.tid, "handover", account_id=aid),
        "lists": db.find(c.tid, "list"),
    }


@app.post("/api/lists")
def add_list(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    rec, _ = db.put(c.tid, "list", {"name": p.get("name") or "Untitled list", "description": p.get("description", ""), "created_by": c.user["email"]}, status="active")
    return rec


@app.post("/api/contacts")
def add_contact(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    acc = db.get(c.tid, p.get("account_id") or "", "account")
    if not acc or not (p.get("name") or "").strip():
        raise HTTPException(400, "Choose an account and enter a name")
    if not (p.get("source_url") or "").startswith("http"):
        raise HTTPException(400, "Every contact needs a source link (company page, licensed database record, or public professional profile)")
    if re.search(r"(instagram|facebook|tiktok)\.com", p["source_url"]):
        raise HTTPException(400, "Personal social media accounts are not an allowed source (governance rule)")
    if CP.is_suppressed(c.tid, p["name"].strip(), acc.get("name", ""), p.get("profile_url") or ""):
        raise HTTPException(409, "This person has opted out or asked to be erased; they cannot be added again (suppression list)")
    data = {k: (p.get(k) or "") for k in ("name", "title", "department", "seniority", "profile_url", "email", "phone", "source_url", "region", "lawful_basis", "verification_note")}
    data.update(role=p.get("role") or I.role_for_title(p.get("title")), source_type=p.get("source_type") or "manual",
                verified=False, opportunity_id=p.get("opportunity_id"), added_by=c.user["email"])
    rec, created = db.put(c.tid, "contact", data, account_id=acc["id"], status="found", dedup_key=acc["id"] + ":" + I.norm_company(p["name"]))
    if not created:
        raise HTTPException(409, "This contact already exists on the account")
    I.score_account(c.tenant, acc["id"])
    db.audit(c.tid, c.user, "add_contact", "contact", rec["id"])
    return rec


@app.post("/api/contacts/{cid}/profile")
def set_contact_profile(request: Request, cid: str, p: dict = Body(...)):
    """Set or clear a decision maker's professional profile link (shown under 'Who to talk to')."""
    c = ctx(request)
    c.need("write")
    ct = db.get(c.tid, cid, "contact")
    if not ct:
        raise HTTPException(404, "Not found")
    url = (p.get("profile_url") or "").strip()
    if url and not re.match(r"^https://[^\s]+$", url):
        raise HTTPException(400, "Enter the full profile link, starting with https://")
    db.update(c.tid, cid, {"profile_url": url})
    db.audit(c.tid, c.user, "set_contact_profile", "contact", cid, {"profile_url": url})
    return db.get(c.tid, cid)


@app.post("/api/contacts/{cid}/verify")
def verify_contact(request: Request, cid: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    ct = db.get(c.tid, cid, "contact")
    if not ct:
        raise HTTPException(404, "Not found")
    note = p.get("note") or ""
    if p.get("verified") and not note:
        raise HTTPException(400, "Say how you verified this contact (for example: checked company leadership page on a date)")
    db.update(c.tid, cid, {"verified": bool(p.get("verified")), "verification_note": note, "verified_by": c.user["email"], "verified_at": time.time()},
              status="verified" if p.get("verified") else "found")
    I.score_account(c.tenant, ct["account_id"])
    db.audit(c.tid, c.user, "verify_contact", "contact", cid, {"verified": bool(p.get("verified"))})
    return db.get(c.tid, cid)


# ------------------------------------------------------------------ Module 8: outreach

@app.post("/api/outreach/draft")
def draft(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    ct = db.get(c.tid, p.get("contact_id") or "", "contact")
    if not ct:
        raise HTTPException(404, "Contact not found")
    if not ct.get("verified") and not p.get("allow_unverified"):
        raise HTTPException(400, "Verify this contact before drafting outreach (governance: verified contacts only)")
    return {"job_id": jobs.start(c.tid, "outreach", E.draft_sequence, c.tid, ct["id"], p.get("opportunity_id"), c.user, kind=p.get("kind") or "sequence")}


@app.post("/api/outreach/{seq_id}/approve")
def approve(request: Request, seq_id: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("approve")
    return E.approve_step(c.tenant, c.user, seq_id, int(p["n"]), {"subject": p.get("subject"), "body": p.get("body")} if p.get("body") else None)


@app.post("/api/outreach/{seq_id}/edit")
def edit_step(request: Request, seq_id: str, p: dict = Body(...)):
    """Save changes to a draft message without approving it."""
    c = ctx(request)
    c.need("write")
    seq = E._seq(c.tenant, seq_id)
    s = E._step(seq, int(p["n"]))
    if s["status"] == "sent":
        raise HTTPException(400, "Sent messages cannot be edited")
    if p.get("subject") is not None:
        s["subject"] = p["subject"]
    if p.get("body"):
        s["body"] = p["body"]
    s["status"] = "draft"  # an edit always needs fresh approval
    s["approved_by"] = s["approved_at"] = None
    s["edited_by"] = c.user["email"]
    if p.get("angle"):
        seq["angle"] = p["angle"]
    db.update(c.tid, seq_id, {"steps": seq["steps"], "angle": seq.get("angle", ""), "generated_by": "analyst (%s)" % c.user["email"]},
              status="pending_approval")
    db.audit(c.tid, c.user, "edit_message", "sequence", seq_id, {"step": s["n"]})
    return {"ok": True}


@app.post("/api/outreach/{seq_id}/sent")
def sent(request: Request, seq_id: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    E.mark_sent(c.tenant, c.user, seq_id, int(p["n"]))
    return {"ok": True}


@app.post("/api/outreach/{seq_id}/reply")
def reply(request: Request, seq_id: str, p: dict = Body(...)):
    c = ctx(request)
    if not (c.can("write") or c.can("sales")):
        raise HTTPException(403, "Not allowed")
    E.log_reply(c.tenant, c.user, seq_id, int(p["n"]), p.get("summary") or "Replied")
    return {"ok": True}


# ------------------------------------------------------------------ Modules 9-11: content, leads, handover

@app.get("/api/content/types")
def content_types(request: Request):
    ctx(request)
    return E.CONTENT_TYPES


@app.post("/api/content/generate")
def content_gen(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    return {"job_id": jobs.start(c.tid, "content", E.generate_content, c.tid, p.get("type") or "linkedin_post", p.get("account_id") or None,
                                 p.get("opportunity_id") or None, p.get("industry", ""), p.get("persona", ""), p.get("brief", ""), c.user)}


@app.post("/api/leads")
def add_lead(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("write")
    if not db.get(c.tid, p.get("contact_id") or "", "contact"):
        raise HTTPException(404, "Contact not found")
    return E.ensure_lead(c.tenant, p["contact_id"], user=c.user)


@app.post("/api/leads/{lid}/stage")
def lead_stage(request: Request, lid: str, p: dict = Body(...)):
    c = ctx(request)
    if not (c.can("write") or c.can("sales")):
        raise HTTPException(403, "Not allowed")
    if not db.get(c.tid, lid, "lead"):
        raise HTTPException(404, "Not found")
    return {"handover": E.set_lead_stage(c.tenant, c.user, lid, p.get("stage"), p.get("note", ""))}


@app.post("/api/leads/{lid}/activity")
def lead_activity(request: Request, lid: str, p: dict = Body(...)):
    c = ctx(request)
    if not db.get(c.tid, lid, "lead"):
        raise HTTPException(404, "Not found")
    E.log_activity(c.tenant, c.user, lid, p.get("type") or "note", p.get("note") or "")
    db.update(c.tid, lid, {"last_engagement_at": time.time()} if p.get("type") in ("meeting", "call", "reply", "visit", "download") else {})
    return {"ok": True}


@app.post("/api/leads/{lid}/handover")
def rebuild_handover(request: Request, lid: str):
    c = ctx(request)
    c.need("write")
    return E.build_handover(c.tid, lid, user=c.user)


@app.post("/api/handovers/{hid}/decide")
def decide(request: Request, hid: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("sales")
    if not db.get(c.tid, hid, "handover"):
        raise HTTPException(404, "Not found")
    E.decide_handover(c.tenant, c.user, hid, p.get("decision"), p.get("note", ""))
    return {"ok": True}


# ------------------------------------------------------------------ Modules 12-13: governance, planner, metrics

@app.post("/api/plan/generate")
def plan_gen(request: Request):
    c = ctx(request)
    c.need("write")
    return {"job_id": jobs.start(c.tid, "plan", E.generate_plan, c.tid, c.user)}


@app.get("/api/metrics")
def get_metrics(request: Request, country: str = None):
    c = ctx(request)
    return E.metrics(c.tenant, country)


@app.get("/api/countries")
def countries(request: Request):
    """The markets shown in the country selector, with how many accounts each has."""
    c = ctx(request)
    accs = db.find(c.tid, "account", limit=5000)
    return {"countries": [{"name": n, "accounts": sum(1 for a in accs if E.country_match(a.get("country"), n))} for n in E.COUNTRIES],
            "default": c.tenant["config"].get("default_country") or "Singapore"}


@app.get("/api/governance")
def governance(request: Request):
    c = ctx(request)
    members = db.query("SELECT u.id, u.email, u.name, m.role FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.tenant_id=? ORDER BY u.email", (c.tid,))
    return {"members": members, "roles": auth.ROLE_PERMS and {k: sorted(v) for k, v in auth.ROLE_PERMS.items()},
            "usage": db.get_usage(c.tid), "providers": ai.providers_available(),
            "default_models": {"claude": ai.DEFAULT_CLAUDE_MODEL, "openai": ai.DEFAULT_OPENAI_MODEL},
            "data_quality": E.data_quality(c.tenant), "jobs": jobs.recent(c.tid),
            "env_integrations": {"serpapi": bool(os.environ.get("SERPAPI_API_KEY")), "smtp": D.smtp_configured(c.tenant)},
            "rules": GOVERNANCE_RULES}


GOVERNANCE_RULES = [
    "AI identifies, summarises and recommends. Humans approve every external message.",
    "No claim about a prospect unless verified evidence backs it.",
    "Every signal stores its source link and date.",
    "Confirm the lawful basis and permitted channel per region before outreach.",
    "Honour opt-outs immediately.",
    "Record only the personal data needed for the role and channel.",
    "Never reference a person's private life, health, family or personal circumstances.",
    "Keep a log of approvals, sends and replies (Audit log).",
    "No scraping of personal social media accounts. Company pages, checked public professional information and licensed data only.",
]


@app.get("/api/audit")
def audit_log(request: Request, limit: int = 200):
    c = ctx(request)
    return {"items": db.query("SELECT * FROM audit WHERE tenant_id=? ORDER BY at DESC LIMIT ?", (c.tid, min(limit, 1000)))}


@app.post("/api/members")
def add_member(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("members")
    email = (p.get("email") or "").strip().lower()
    role = p.get("role") or "viewer"
    if role == "owner" and c.role != "owner":
        raise HTTPException(403, "Only an owner can add owners")
    u = db.one("SELECT id FROM users WHERE email=?", (email,))
    if "@" not in email:
        raise HTTPException(400, "Enter a valid email address")
    if not u:
        pw = p.get("password") or ""
        if not pw and role == "sales":
            # Email-only RM: receives intelligence by email and responds from the email links; no app sign-in until a password is set.
            pw = secrets.token_urlsafe(32)
        elif len(pw) < 8:
            raise HTTPException(400, "New users need an initial password of at least 8 characters (share it with them privately)")
        uid = auth.create_user(email, p.get("name") or email.split("@")[0], pw, tenant_id=c.tid)
    else:
        uid = u["id"]
    auth.add_member(uid, c.tid, role)
    db.audit(c.tid, c.user, "member_added", None, None, {"email": email, "role": role})
    return {"ok": True}


@app.patch("/api/members/{uid}")
def rename_member(request: Request, uid: str, p: dict = Body(...)):
    """Change how a member's name is shown (e.g. RMs by first name only). Updates the name on their records too."""
    c = ctx(request)
    c.need("members")
    name = (p.get("name") or "").strip()[:80]
    if not name:
        raise HTTPException(400, "Enter a name")
    if not db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (uid, c.tid)):
        raise HTTPException(404, "Not a member of this workspace")
    with db.journaled("users", c.tid, uid, "user"):
        db.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
    n = 0
    for kind in ("brief", "dispatch"):
        for r in db.find(c.tid, kind, limit=5000):
            if r.get("rm_user_id") == uid and r.get("rm_name") != name:
                db.update(c.tid, r["id"], {"rm_name": name})
                n += 1
    db.audit(c.tid, c.user, "member_renamed", None, uid, {"name": name, "records": n})
    return {"ok": True, "records_updated": n}


@app.post("/api/members/{uid}/password")
def set_member_password(request: Request, uid: str, p: dict = Body(...)):
    """An owner/admin sets a sign-in password for a member (e.g. an email-only RM). The admin types it and shares it privately."""
    c = ctx(request)
    c.need("members")
    if uid == c.user["id"]:
        raise HTTPException(400, "Change your own password in Profile")
    tenants = [m["tenant_id"] for m in db.query("SELECT tenant_id FROM memberships WHERE user_id=?", (uid,))]
    if c.tid not in tenants:
        raise HTTPException(404, "Not a member of this workspace")
    mine = {m["tenant_id"] for m in db.query("SELECT tenant_id FROM memberships WHERE user_id=? AND role IN ('owner','admin')", (c.user["id"],))}
    if any(t not in mine for t in tenants):
        raise HTTPException(403, "This person also belongs to a workspace you don't administer; they must reset their own password")
    if CP.password_problem(p.get("password")):
        raise HTTPException(400, "Password: " + CP.password_problem(p.get("password")))
    _password_change(uid, lambda: db.execute("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_pw(p["password"]), uid)))
    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.audit(c.tid, c.user, "member_password_set", None, uid, {})
    return {"ok": True}


@app.delete("/api/members/{uid}")
def remove_member(request: Request, uid: str):
    c = ctx(request)
    c.need("members")
    if uid == c.user["id"]:
        raise HTTPException(400, "You cannot remove yourself")
    with db.journaled("memberships", c.tid, "%s|%s" % (uid, c.tid), "membership"):
        db.execute("DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (uid, c.tid))
    db.audit(c.tid, c.user, "member_removed", None, uid)
    return {"ok": True}


@app.post("/api/retention/run")
def retention(request: Request):
    c = ctx(request)
    c.need("configure")
    days = int(c.tenant["config"]["governance"].get("retention_days") or 365)
    db.purge_older_than(c.tid, ["activity"], time.time() - days * 86400)
    n = 0
    for s in db.find(c.tid, "signal", status="dismissed", limit=5000):
        if s["updated_at"] < time.time() - days * 86400:
            db.delete(c.tid, s["id"])
            n += 1
    db.audit(c.tid, c.user, "retention_run", None, None, {"days": days, "dismissed_signals_deleted": n})
    return {"ok": True, "deleted_signals": n}


@app.get("/api/jobs/{jid}")
def job(request: Request, jid: str):
    c = ctx(request)
    j = jobs.get(c.tid, jid)
    if not j:
        raise HTTPException(404, "Not found")
    return j


@app.get("/api/export/{kind}.csv")
def export(request: Request, kind: str):
    c = ctx(request)
    if kind not in ("signal", "opportunity", "account", "contact", "lead"):
        raise HTTPException(404, "Not exportable")
    rows = db.find(c.tid, kind, limit=5000)
    cols = {
        "signal": ["company", "type_label", "title", "source_url", "publisher", "published_at", "strength", "status"],
        "opportunity": ["company", "status", "what_happened", "relevant_offer", "rationale"],
        "account": ["name", "website", "verification", "status"],
        "contact": ["name", "title", "role", "email", "profile_url", "source_url", "verified", "verification_note"],
        "lead": ["contact_name", "account_name", "status", "icp_score", "tier", "outreach_status", "response_status", "owner", "follow_up_date"],
    }[kind]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols + (["score", "tier"] if kind == "account" else []))
    for r in rows:
        line = [r.get(k, "") for k in cols]
        if kind == "account":
            line += [(r.get("score") or {}).get("total", ""), (r.get("score") or {}).get("tier", "")]
        w.writerow(line)
    db.audit(c.tid, c.user, "export", kind, None, {"rows": len(rows)})
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=%s.csv" % kind})


# ------------------------------------------------------------------ intelligence delivery loop

def base_url(request):
    return os.environ.get("AIGTM_BASE_URL") or str(request.base_url).rstrip("/").replace("http://", "https://" if auth.secure_cookies() else "http://")


@app.get("/api/delivery/members")
def delivery_members(request: Request):
    c = ctx(request)
    return {"members": db.query("SELECT u.id, u.email, u.name, m.role FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.tenant_id=? ORDER BY u.name",
                                (c.tid,)), "smtp": D.smtp_configured(c.tenant), "reject_reasons": D.REJECT_REASONS,
            "settings": D.settings(c.tenant), "next_meeting": D.next_meeting(c.tenant)}


@app.get("/api/delivery/settings")
def get_delivery_settings(request: Request):
    c = ctx(request)
    return {"settings": D.settings(c.tenant), "defaults": {"confirmations": D.ACCEPT_CONFIRMATIONS, "outreach_modes": D.OUTREACH_MODES},
            "allocation_modes": D.ALLOCATION_MODES, "weekdays": D.WEEKDAYS, "next_meeting": D.next_meeting(c.tenant)}


@app.put("/api/delivery/settings")
def put_delivery_settings(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("configure")
    return {"settings": D.save_settings(c.tenant, c.user, p)}


@app.get("/api/email/settings")
def get_email_settings(request: Request):
    c = ctx(request)
    c.need("configure")
    return D.email_settings_public(c.tenant)


@app.put("/api/email/settings")
def put_email_settings(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("configure")
    try:
        return D.save_email_settings(c.tenant, c.user, p)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/email/settings")
def delete_email_settings(request: Request):
    c = ctx(request)
    c.need("configure")
    D.clear_email_settings(c.tenant, c.user)
    return {"ok": True}


@app.post("/api/email/test")
def post_email_test(request: Request, p: dict = Body(default={})):
    c = ctx(request)
    c.need("configure")
    if not D.smtp_configured(c.tenant):
        raise HTTPException(400, "Save the email settings first")
    return D.test_email(c.tenant, c.user, p.get("to"))


@app.get("/api/allocation")
def get_allocation(request: Request, country: str = None):
    """Approved intelligence waiting for an RM, plus past allocation meetings."""
    c = ctx(request)
    ids = E.account_ids_for(c.tid, country)
    accounts = {a["id"]: a for a in db.find(c.tid, "account", limit=5000)}
    queue = D.live_view(c.tenant, [b for b in db.find(c.tid, "brief", status="approved", limit=2000) if E.in_market(b, ids)])
    for b in queue:
        a = accounts.get(b.get("account_id")) or {}
        sc = a.get("score") or {}
        b["score"], b["tier"], b["suggested_rm"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier")), a.get("rm_user_id") or b.get("rm_user_id")
    queue.sort(key=lambda b: -(b.get("score") or 0))
    recent = [b for b in db.find(c.tid, "brief", limit=2000) if b.get("released_at") and E.in_market(b, ids)]
    recent.sort(key=lambda b: -b["released_at"])
    return {"queue": queue, "sessions": db.find(c.tid, "allocation_session", limit=30),
            "recent": [{k: b.get(k) for k in ("id", "account_name", "headline", "rm_name", "rm_email", "released_at", "allocated_via", "status", "reviewer")} for b in recent[:20]],
            "settings": D.settings(c.tenant), "next_meeting": D.next_meeting(c.tenant)}


@app.get("/api/director")
def director(request: Request, country: str = None):
    c = ctx(request)
    if c.role == "sales":
        raise HTTPException(403, "The director overview is for management")
    return D.director_overview(c.tenant, country)


def _rm_brief(c, bid):
    b = db.get(c.tid, bid, "brief")
    if not b:
        raise HTTPException(404, "Not found")
    if b.get("rm_user_id") != c.user["id"] and not c.can("approve"):
        raise HTTPException(403, "Only the assigned RM (or a reviewer) can do this")
    return b


@app.post("/api/briefs/{bid}/email-sent")
def brief_email_sent(request: Request, bid: str, p: dict = Body(default={})):
    c = ctx(request)
    _rm_brief(c, bid)
    return D.rm_email_sent(c.tenant, c.user, bid, p.get("to", ""), p.get("note", ""))


@app.post("/api/briefs/{bid}/instruction")
def brief_instruction(request: Request, bid: str, p: dict = Body(...)):
    c = ctx(request)
    _rm_brief(c, bid)
    try:
        return D.rm_instruction(c.tenant, c.user, bid, p.get("text"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/briefs/{bid}/instruction/{idx}/done")
def brief_instruction_done(request: Request, bid: str, idx: int):
    c = ctx(request)
    c.need("approve")
    try:
        return D.instruction_done(c.tenant, c.user, bid, idx)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/briefs/{bid}/reassign")
def brief_reassign(request: Request, bid: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("approve")
    try:
        return D.reassign(c.tenant, c.user, bid, p.get("rm_user_id"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/dispatches")
def list_dispatches(request: Request, country: str = None):
    c = ctx(request)
    if c.role == "sales":
        raise HTTPException(403, "For the EvolvWorks team")
    return D.dispatch_log(c.tenant, country)


@app.post("/api/dispatches")
def create_dispatch(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("approve")
    try:
        d = D.prepare_dispatch(c.tenant, c.user, p.get("rm_user_id"), base_url(request), p.get("country"), p.get("brief_ids"))
        if p.get("send") and D.smtp_configured(c.tenant):  # send straight from the app when email sending is set up
            D.send_mail(c.tenant, d["rm_email"], d["subject"], d["html"], "Open this email in an HTML email client: %s" % d["view_url"])
            d = D.dispatch_sent(c.tenant, c.user, d["id"], "app")
        elif p.get("sent_via"):  # already sent from Gmail / Outlook (recorded after the fact)
            d = D.dispatch_sent(c.tenant, c.user, d["id"], p["sent_via"], p.get("note", ""), p.get("sent_at"))
        return {k: v for k, v in d.items() if k != "html"}
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/dispatches/{did}/html")
def dispatch_html(request: Request, did: str):
    c = ctx(request)
    d = db.get(c.tid, did, "dispatch")
    if not d:
        raise HTTPException(404, "Not found")
    return HTMLResponse(d["html"])


@app.post("/api/dispatches/{did}/sent")
def dispatch_mark_sent(request: Request, did: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")
    try:
        if p.get("via") == "app":
            d = db.get(c.tid, did, "dispatch")
            if not D.smtp_configured(c.tenant):
                raise RuntimeError("Email sending is not set up yet (Governance → Email sending)")
            D.send_mail(c.tenant, d["rm_email"], d["subject"], d["html"], "Open this email in an HTML email client: %s" % d["view_url"])
        return {k: v for k, v in D.dispatch_sent(c.tenant, c.user, did, p.get("via") or "gmail", p.get("note", ""), p.get("sent_at")).items() if k != "html"}
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/dispatches/{did}/delivery")
def dispatch_mark_delivery(request: Request, did: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("approve")
    try:
        return {k: v for k, v in D.dispatch_delivery(c.tenant, c.user, did, p.get("outcome"), p.get("note", "")).items() if k != "html"}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/v/{token}")
def dispatch_view(token: str):
    """Tracked 'view in browser' link: records the open even when the email client blocks images."""
    tenant, d = D.find_dispatch(token)
    if not d:
        return HTMLResponse("<h2 style='font-family:Arial'>This email link is not valid.</h2>", status_code=404)
    st = D.link_state(d, "link_issued_at")
    if st:
        return HTMLResponse("<h2 style='font-family:Arial'>This email link has %s.</h2>" % ("expired" if st == "expired" else "been withdrawn"), status_code=410)
    D.dispatch_viewed(tenant, d)
    return HTMLResponse(d["html"], headers={"X-Robots-Tag": "noindex"})


@app.post("/api/briefs/{bid}/approve")
def approve_brief(request: Request, bid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")
    try:
        return D.approve_for_allocation(c.tenant, c.user, bid, p.get("edits"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/allocation")
def post_allocation(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("approve")
    try:
        return D.allocate(c.tenant, c.user, p.get("items") or [], p.get("mode") or "weekly", p.get("attendees", ""), p.get("note", ""), p.get("held_on"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/briefs/prepare")
def prepare_briefs(request: Request, p: dict = Body(default={})):
    c = ctx(request)
    c.need("write")
    if p.get("opportunity_id"):
        return {"brief": D.build_brief(c.tenant, p["opportunity_id"], c.user)}
    return {"prepared": D.prepare_all(c.tenant, c.user)}


@app.post("/api/briefs/{bid}/release")
def release_brief(request: Request, bid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")  # the human validation gate: only reviewers release intelligence to RMs
    brief = D.release(c.tenant, c.user, bid, p.get("rm_user_id"), p.get("edits"))
    try:
        brief = D.send_to_rm(c.tenant, c.user, bid, base_url(request))
    except (ValueError, RuntimeError) as e:
        return {**brief, "email_error": str(e)[:200]}
    return brief


@app.post("/api/briefs/{bid}/send-to-rm")
def send_brief_to_rm(request: Request, bid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")
    try:
        return D.send_to_rm(c.tenant, c.user, bid, base_url(request))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/briefs/{bid}/return-to-review")
def return_brief_to_review(request: Request, bid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")  # same human gate as releasing
    D.return_to_review(c.tenant, c.user, bid, (p.get("note") or "").strip())
    return {"ok": True}


@app.post("/api/briefs/return-to-review-bulk")
def return_briefs_to_review_bulk(request: Request, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")  # same human gate as releasing
    moved, skipped = 0, []
    for bid in (p.get("ids") or [])[:500]:
        try:
            D.return_to_review(c.tenant, c.user, str(bid), (p.get("note") or "").strip())
            moved += 1
        except ValueError as e:
            skipped.append({"id": str(bid), "reason": str(e)})
    return {"moved": moved, "skipped": skipped}

@app.get("/api/activity")
def activity_log(request: Request, limit: int = 100):
    c = ctx(request)
    c.need("read")
    rows = db.activity(c.tid, max(1, min(limit, 300)))
    items = [{
        "id": r["id"], "label": r["label"], "actor": r["actor"], "at": r["at"], "status": r["status"],
        "reversible": bool(r["reversible"]), "note": r["note"], "changes": r["n"],
        "reverted_at": r["reverted_at"], "reverted_by": r["reverted_by"], "mine": r["actor"] == c.user["email"],
    } for r in rows]
    return {"items": items}


@app.post("/api/undo/{bid}")
def undo_action(request: Request, bid: str):
    c = ctx(request)
    b = db.batch_info(c.tid, bid)
    if not b:
        raise HTTPException(404, "That action was not found")
    perm = UP.permission_for(db.batch_kinds(bid))
    if b["actor"] != c.user["email"] and not c.can(perm):
        raise HTTPException(403, "Only the person who did this, or someone with permission to change it, can undo it")
    db.revert_batch(c.tid, bid, c.user["email"])
    label = b["label"]
    db.relabel_current(("Redid: " + label[len("Undid: "):]) if label.startswith("Undid: ") else "Undid: " + label)
    return {"ok": True, "label": label}


@app.post("/api/briefs/{bid}/respond")
def respond_brief(request: Request, bid: str, p: dict = Body(...)):
    c = ctx(request)
    b = db.get(c.tid, bid, "brief")
    if not b:
        raise HTTPException(404, "Not found")
    if b.get("rm_user_id") != c.user["id"] and not c.can("approve"):
        raise HTTPException(403, "Only the assigned RM (or a reviewer) can respond")
    D.mark_opened(c.tenant, b, "app")
    return D.respond(c.tenant, db.get(c.tid, bid), p.get("action"), c.user["email"], "app", p.get("reason"), p.get("note", ""), p.get("park_until"),
                     p.get("confirmation"), p.get("outreach"))


@app.post("/api/handovers/{hid}/approve")
def approve_handover(request: Request, hid: str, p: dict = Body(default={})):
    """EvolvWorks team approval of a handover card before it goes to sales (works without email)."""
    c = ctx(request)
    c.need("approve")
    h = db.get(c.tid, hid, "handover")
    if not h:
        raise HTTPException(404, "Not found")
    note = (p.get("note") or "").strip()
    if not note:
        raise HTTPException(400, "Record how you checked this handover")
    db.update(c.tid, hid, {"approval": {"by": c.user["email"], "at": time.time(), "note": note}})
    E.log_activity(c.tenant, c.user, h["lead_id"], "approval", "EvolvWorks team approved the handover card: " + note)
    db.audit(c.tid, c.user, "handover_approved", "handover", hid, {"note": note})
    return {"ok": True}


@app.get("/api/approvals")
def approvals(request: Request, country: str = None):
    """Everything waiting for EvolvWorks team approval, in one list."""
    c = ctx(request)
    ids = E.account_ids_for(c.tid, country)
    pick = lambda kind, **kw: [r for r in db.find(c.tid, kind, limit=2000, **kw) if E.in_market(r, ids)]
    steps = [{"sequence_id": q["id"], "contact_name": q["contact_name"], "account_name": q["account_name"], "account_id": q["account_id"],
              "n": s["n"], "channel": s["channel"], "subject": s.get("subject"), "body": s["body"]}
             for q in pick("sequence") for s in q["steps"] if s["status"] == "draft"]
    content = [x for x in db.find(c.tid, "content", limit=500) if x["status"] == "draft" and (ids is None or not x.get("account_id") or x["account_id"] in ids)]
    accounts = {a["id"]: a for a in db.find(c.tid, "account", limit=5000)}
    briefs = D.live_view(c.tenant, pick("brief", status="draft"))
    for b in briefs:
        sc = (accounts.get(b.get("account_id")) or {}).get("score") or {}
        b["score"], b["tier"], b["gate"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier")), sc.get("gate")
        b["score_breakdown"] = [{"label": x["label"], "points": x["points"], "reason": x["reason"]} for x in sc.get("breakdown") or []]
    briefs.sort(key=lambda b: -(b.get("score") or 0))
    return {
        "withheld": pick("brief", status="withheld"),
        "awaiting_allocation": len(pick("brief", status="approved")),
        "allocation_mode": D.settings(c.tenant)["allocation_mode"], "next_meeting": D.next_meeting(c.tenant),
        "briefs": briefs,
        "messages": steps,
        "handovers": [h for h in pick("handover", status="pending") if not h.get("approval")],
        "content": content,
        "unverified_signals": [s for s in pick("signal") if not s.get("verified_by_human") and s.get("status") != "dismissed"],
        "unverified_contacts": [x for x in pick("contact") if not x.get("verified")],
        "approved_recent": db.query("SELECT user_email, action, kind, at FROM audit WHERE tenant_id=? AND action IN "
                                    "('brief_released','approve_message','handover_approved','handover_verified','edit','verify_signal','verify_contact') "
                                    "ORDER BY at DESC LIMIT 15", (c.tid,)),
    }


@app.post("/api/handovers/{hid}/email")
def email_handover(request: Request, hid: str, p: dict = Body(...)):
    """Verify a sales handover, release it to the RM and email it with Accept / Hold / Reject buttons."""
    c = ctx(request)
    c.need("approve")
    if not D.smtp_configured(c.tenant):
        raise HTTPException(400, "Email sending is not set up yet (Governance → Email sending).")
    b = D.build_from_handover(c.tenant, hid, c.user, p.get("verification_note"))
    if b["status"] == "draft":
        D.release(c.tenant, c.user, b["id"], p.get("rm_user_id"))
    results = D.send_newsletters(c.tenant, c.user, base_url(request), db.get(c.tid, b["id"], "brief")["rm_user_id"])
    return {"brief_id": b["id"], "results": results}


@app.post("/api/newsletters/send")
def send_newsletter(request: Request, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")
    if not D.smtp_configured(c.tenant):
        raise HTTPException(400, "Email sending is not set up yet (Governance → Email sending). Released items are available in the RM inbox.")
    return {"results": D.send_newsletters(c.tenant, c.user, base_url(request), p.get("rm_user_id"))}


@app.get("/api/newsletters/{nid}/html")
def newsletter_html(request: Request, nid: str):
    c = ctx(request)
    n = db.get(c.tid, nid, "newsletter")
    if not n:
        raise HTTPException(404, "Not found")
    return HTMLResponse(n["html"])


@app.get("/api/tracker")
def get_tracker(request: Request, country: str = None, rm: str = None):
    c = ctx(request)
    # RMs (sales role) only see their own opportunities; the EvolvWorks team sees the whole pipeline.
    rm_id = c.user["id"] if c.role == "sales" else (c.user["id"] if rm == "me" else None)
    return D.tracker(c.tenant, country, rm_id)


@app.get("/api/inbox")
def rm_inbox(request: Request, country: str = None, mine: int = 0):
    """What the RM reads: released opportunities with score, who to contact (LinkedIn), and a ready-to-use email."""
    c = ctx(request)
    ids = E.account_ids_for(c.tid, country)
    items = [b for b in db.find(c.tid, "brief", limit=2000) if b["status"] not in ("draft", "withheld", "approved") and E.in_market(b, ids)]
    if c.role == "sales" or mine:
        items = [b for b in items if b.get("rm_user_id") == c.user["id"]]
    accounts = {a["id"]: a for a in db.find(c.tid, "account", limit=5000)}
    D.live_view(c.tenant, items)
    for b in items:
        b["email_template"] = D.email_template(c.tenant, b)
        sc = (accounts.get(b.get("account_id")) or {}).get("score") or {}
        b["score"], b["tier"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier"))
        b["score_breakdown"] = [{"label": x["label"], "points": x["points"], "weight": x["weight"], "reason": x["reason"]} for x in sc.get("breakdown") or []]
    labels = D.settings(c.tenant)
    return {"items": items, "confirmations": labels["confirmations"], "outreach_modes": labels["outreach_modes"], "reject_reasons": D.REJECT_REASONS,
            "rm_view": c.role == "sales"}


@app.post("/api/briefs/{bid}/check-links")
def brief_check_links(request: Request, bid: str):
    c = ctx(request)
    c.need("approve")
    if not db.get(c.tid, bid, "brief"):
        raise HTTPException(404, "Not found")
    return D.check_links(c.tenant, bid, c.user)


@app.post("/api/briefs/{bid}/withhold")
def brief_withhold(request: Request, bid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("approve")
    if not (p.get("note") or "").strip():
        raise HTTPException(400, "Say why this should not go to the RM")
    D.withhold(c.tenant, c.user, bid, p["note"].strip())
    return {"ok": True}


@app.post("/api/newsletters/share")
def newsletter_share(request: Request, p: dict = Body(default={})):
    """Freeze the current email preview at an unguessable public link (read-only; buttons lead to the RM inbox)."""
    c = ctx(request)
    c.need("approve")
    style = "simple" if p.get("style") == "simple" else "rich"
    live = bool(p.get("live"))  # live: the buttons record real responses (for sending the email from another mailbox)
    html = (newsletter_live(request, style=style, country=p.get("country"), rm=p.get("rm_user_id")) if live else
            newsletter_preview(request, style=style, country=p.get("country"), live=0)).body.decode()
    token = secrets.token_urlsafe(18)
    rec, _ = db.put(c.tid, "newsletter", {"subject": "Shared %s (%s)" % ("live email" if live else "preview", style), "html": html, "share_token": token,
                                          "by": c.user["email"], "style": style, "live": live, "share_issued_at": time.time()}, status="shared")
    db.audit(c.tid, c.user, "preview_shared", "newsletter", rec["id"], {"style": style})
    return {"url": "%s/p/%s" % (base_url(request), token), "id": rec["id"]}


@app.get("/p/{token}")
def shared_preview(token: str):
    if len(token) < 20:
        raise HTTPException(404, "Not found")
    rows = db.query("SELECT tenant_id, id FROM records WHERE kind='newsletter' AND status='shared' AND data LIKE ?",
                    ('%"share_token": "' + token.replace("%", "") + '"%',))
    if len(rows) != 1:
        return HTMLResponse("<h2 style='font-family:Arial'>This preview link has been withdrawn.</h2>", status_code=404)
    rec = db.get(rows[0]["tenant_id"], rows[0]["id"])
    st = D.link_state(rec, "share_issued_at")
    if st:
        return HTMLResponse("<h2 style='font-family:Arial'>This preview link has %s.</h2>" % ("expired" if st == "expired" else "been withdrawn"), status_code=410)
    return HTMLResponse(rec["html"], headers={"X-Robots-Tag": "noindex"})


@app.get("/api/newsletters/preview")
def newsletter_preview(request: Request, style: str = "rich", country: str = None, live: int = 0):
    """Preview the RM email with the opportunities currently released (or awaiting review if none). Nothing is sent."""
    c = ctx(request)
    ids = E.account_ids_for(c.tid, country)
    pool = [b for b in db.find(c.tid, "brief", limit=200) if E.in_market(b, ids)]
    # Released items first; opportunities still in EvolvWorks review are included so the preview shows the full set.
    items = [b for b in pool if b["status"] in ("released", "delivered", "approved", "draft")]
    D.live_view(c.tenant, items)
    accounts = {a["id"]: a for a in db.find(c.tid, "account", limit=5000)}
    for b in items:
        sc = (accounts.get(b.get("account_id")) or {}).get("score") or {}
        b["score"], b["tier"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier"))
    items.sort(key=lambda b: -(b.get("score") or 0))
    rm = {"name": "Relationship Manager", "email": ""}
    return HTMLResponse(D.render_newsletter(c.tenant, rm, items[:6], base_url(request), style="simple" if style == "simple" else "rich", live_buttons=bool(live)))


@app.get("/api/newsletters/live")
def newsletter_live(request: Request, style: str = "rich", country: str = None, rm: str = None):
    """The real RM email for released intelligence, with working Accept / Hold / Reject links (each click is tracked).
    Used to send the email from another mailbox (e.g. a connected Gmail) while SMTP is not set up."""
    c = ctx(request)
    c.need("approve")
    ids = E.account_ids_for(c.tid, country)
    items = [b for b in db.find(c.tid, "brief", limit=200) if E.in_market(b, ids) and b.get("token") and b["status"] in ("released", "delivered", "parked")
             and (not rm or b.get("rm_user_id") == rm)]
    D.live_view(c.tenant, items)
    accounts = {a["id"]: a for a in db.find(c.tid, "account", limit=5000)}
    for b in items:
        sc = (accounts.get(b.get("account_id")) or {}).get("score") or {}
        b["score"], b["tier"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier"))
    items.sort(key=lambda b: -(b.get("score") or 0))
    rmu = (D._user(rm) if rm else None) or {"name": "Relationship Manager", "email": ""}
    html = D.render_newsletter(c.tenant, rmu, items, base_url(request), style="simple" if style == "simple" else "rich", live_buttons=True)
    db.audit(c.tid, c.user, "newsletter_exported", "brief", None, {"items": len(items), "style": style})
    return HTMLResponse(html)


# ------------------------------------------------------------------ legal pages, consent, data rights

@app.get("/legal/{slug}")
def legal(slug: str):
    page = CP.legal_page(slug)
    if not page:
        raise HTTPException(404, "Not found")
    return HTMLResponse(page)


@app.get("/api/legal")
def legal_index():
    return {"version": CP.VERSION, "docs": CP.DOCS, "consent_docs": CP.CONSENT_DOCS}


@app.post("/api/consent")
def post_consent(request: Request, p: dict = Body(...)):
    c = ctx(request, need_tenant=False)
    return {"needed": CP.accept(c.user, p.get("docs") or [], c.tid)}


@app.get("/api/me/export")
def my_export(request: Request):
    c = ctx(request, need_tenant=False)
    db.audit(c.tid, c.user, "self_export")
    return JSONResponse(CP.export_user(c.user), headers={"Content-Disposition": "attachment; filename=my-aigtm-data.json"})


@app.post("/api/me/delete-request")
def my_delete_request(request: Request, p: dict = Body(default={})):
    c = ctx(request)
    return CP.request_account_deletion(c.user, c.tid, p.get("note", ""))


@app.get("/api/privacy")
def privacy_overview(request: Request):
    c = ctx(request)
    c.need("configure")
    dsrs = db.find(c.tid, "dsr", limit=500)
    now = time.time()
    for d in dsrs:
        d["overdue"] = d["status"] == "open" and d.get("due_at", now) < now
        d["days_left"] = round((d.get("due_at", now) - now) / 86400)
    return {"dsrs": dsrs, "suppressions": db.find(c.tid, "suppression", limit=500), "retention": CP.retention_settings(c.tenant),
            "backups": CP.backup_status(), "types": CP.DSR_TYPES, "deadlines": CP.DSR_DEADLINE_DAYS, "policy_version": CP.VERSION,
            "acceptance": db.query("SELECT u.email, u.name, MAX(c.at) AS at FROM memberships m JOIN users u ON u.id=m.user_id "
                                   "LEFT JOIN consents c ON c.user_id=u.id AND c.version=? WHERE m.tenant_id=? GROUP BY u.email, u.name", (CP.VERSION, c.tid))}


@app.get("/api/privacy/search")
def privacy_search(request: Request, q: str = ""):
    c = ctx(request)
    c.need("configure")
    return {"results": CP.search_subject(c.tid, q)}


@app.get("/api/privacy/contact/{cid}/export")
def privacy_export(request: Request, cid: str):
    c = ctx(request)
    c.need("configure")
    db.audit(c.tid, c.user, "dsr_export", "contact", cid)
    return JSONResponse(CP.export_contact(c.tid, cid), headers={"Content-Disposition": "attachment; filename=data-subject-%s.json" % cid})


@app.post("/api/privacy/contact/{cid}/suppress")
def privacy_suppress(request: Request, cid: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("configure")
    return CP.suppress_contact(c.tid, c.user, cid, p.get("reason") or "objection")


@app.post("/api/privacy/contact/{cid}/erase")
def privacy_erase(request: Request, cid: str, p: dict = Body(...)):
    c = ctx(request)
    c.need("configure")
    if p.get("confirm") != "ERASE":
        raise HTTPException(400, "Type ERASE to confirm permanent erasure")
    return CP.erase_contact(c.tid, c.user, cid, p.get("reason") or "erasure request")


@app.post("/api/privacy/dsr")
def privacy_dsr(request: Request, p: dict = Body(...)):
    c = ctx(request)
    c.need("configure")
    return CP.log_dsr(c.tid, c.user, p)


@app.post("/api/privacy/dsr/{did}/close")
def privacy_dsr_close(request: Request, did: str, p: dict = Body(default={})):
    c = ctx(request)
    c.need("configure")
    return CP.close_dsr(c.tid, c.user, did, p.get("outcome"))


@app.post("/api/privacy/retention/run")
def privacy_retention(request: Request):
    c = ctx(request)
    c.need("configure")
    return CP.run_retention(c.tenant, c.user)


@app.get("/api/admin/backup/download")
def backup_download(request: Request):
    """Owner-only: download a fresh copy of the whole database (used to move hosting). Audited."""
    c = ctx(request)
    if c.role != "owner":
        raise HTTPException(403, "Only an owner can download the database")
    path = CP.backup()
    if not path:
        raise HTTPException(400, "Postgres databases are backed up by the database provider")
    import shutil
    fresh = path + ".download"
    src = __import__("sqlite3").connect(db.SQLITE_PATH)
    dst = __import__("sqlite3").connect(fresh)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    db.audit(c.tid, c.user, "database_downloaded", None, None, {})
    return FileResponse(fresh, filename="aigtm-%s.db" % time.strftime("%Y%m%d-%H%M"), media_type="application/octet-stream")


@app.post("/api/privacy/backup")
def privacy_backup(request: Request):
    c = ctx(request)
    c.need("configure")
    path = CP.backup()
    db.audit(c.tid, c.user, "backup_run", None, None, {"file": os.path.basename(path) if path else None})
    return CP.backup_status()


# Public, token-based response pages used from the RM's email (no sign-in needed).
# The button opens a confirmation page; the response is recorded only on submit, so
# corporate email link-scanners cannot fake a response by "clicking" the link.

PIXEL = bytes.fromhex("47494638396101000100800000ffffff00000021f90401000000002c00000000010001000002024401003b")


def _page(title, body):
    return HTMLResponse(
        '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>%s</title><link rel="icon" href="/static/favicon.png"></head>'
        '<body style="margin:0;background:#f7f6fb;font:15px/1.5 -apple-system,Segoe UI,Arial,sans-serif;color:#1a1630">'
        '<div style="max-width:560px;margin:0 auto;padding:28px 16px">'
        '<div style="height:4px;border-radius:4px;background:linear-gradient(100deg,#a63bd8,#7b3fe0,#4b3fe6,#1b22cc)"></div>'
        '<img src="/static/evolvworks-logo.png" alt="EvolvWorks" width="170" style="display:block;margin:18px 0">'
        '<div style="background:#fff;border:1px solid #e6e2f0;border-radius:12px;padding:20px">%s</div>'
        '<p style="font-size:12px;color:#8e89a3;margin-top:12px"><a href="/legal/privacy" style="color:#8e89a3">Privacy</a> · <a href="/legal/terms" style="color:#8e89a3">Terms</a> · <a href="/legal/cookies" style="color:#8e89a3">Cookies</a></p></div></body></html>' % (D._e(title), body))


@app.post("/api/links/{kind}/{rid}/revoke")
def revoke_shared_link(request: Request, kind: str, rid: str):
    """Withdraw a shared link (email response, dispatch view or newsletter share) so it stops working at once."""
    c = ctx(request)
    c.need("approve")
    if kind not in ("brief", "dispatch", "newsletter"):
        raise HTTPException(404, "Unknown link type")
    D.revoke_link(c.tenant, c.user, kind, rid)
    return {"ok": True}


@app.get("/r/{token}/o.gif")
def open_pixel(token: str):
    tenant, b = D.find_by_token(token)
    if b:
        D.mark_opened(tenant, b)
    return Response(PIXEL, media_type="image/gif", headers={"Cache-Control": "no-store"})


@app.get("/r/{token}")
def respond_page(token: str, a: str = "actioned"):
    tenant, b = D.find_by_token(token)
    if not b:
        return _page("Link not valid", "<h2>This link is not valid</h2><p>It may have been replaced by a newer newsletter.</p>")
    st = D.link_state(b, "released_at")
    if st:
        return _page("Link %s" % st, "<h2>This link has %s</h2><p>Ask your EvolvWorks contact for an updated link.</p>" % ("expired" if st == "expired" else "been withdrawn"))
    D.mark_opened(tenant, b, "link")
    a = a if a in D.ACTIONS else "actioned"
    cur = ""
    if b.get("response"):
        r = b["response"]
        cur = '<p style="background:#f3f1fa;border-radius:8px;padding:8px 10px;font-size:13px">Current response: <b>%s</b> by %s. Submitting again updates it.</p>' % (D.ACTIONS[r["action"]], D._e(r["by"]))
    opt = lambda v, t: '<label style="display:block;margin:6px 0"><input type="radio" name="action" value="%s" %s> %s</label>' % (v, "checked" if v == a else "", t)
    labels = D.settings(tenant)
    conf = "".join('<label style="display:block;margin:4px 0"><input type="radio" name="confirmation" value="%s" %s> %s</label>' % (k, "checked" if k == "followup" else "", D._e(v)) for k, v in labels["confirmations"].items())
    outr = "".join('<label style="display:block;margin:4px 0"><input type="radio" name="outreach" value="%s" %s> %s</label>' % (k, "checked" if k == "evolvworks" else "", D._e(v)) for k, v in labels["outreach_modes"].items())
    accept_block = ('<div style="margin:10px 0;padding:10px 12px;background:#f3f1fa;border-radius:8px"><b>If accepting: what have you done?</b>%s'
                    '<div style="margin-top:8px"><b>Who does the outreach?</b>%s</div></div>' % (conf, outr))
    reasons = "".join('<option value="%s">%s</option>' % (k, D._e(v)) for k, v in D.REJECT_REASONS.items())
    park = time.strftime("%Y-%m-%d", time.localtime(time.time() + 14 * 86400))
    body = ('<div style="font:600 12px Arial;color:#6236e0;text-transform:uppercase">%s</div><h2 style="margin:6px 0 10px">%s</h2>'
            '<p style="color:#5f5a75">%s</p>%s'
            '<form method="post" action="/r/%s">%s%s%s%s'
            '<div style="margin:10px 0"><label>Hold until<br><input type="date" name="park_until" value="%s" style="padding:6px;border:1px solid #e6e2f0;border-radius:6px"></label></div>'
            '<div style="margin:10px 0"><label>If rejecting, why?<br><select name="reason" style="padding:6px;border:1px solid #e6e2f0;border-radius:6px">%s</select></label></div>'
            '<div style="margin:10px 0"><label>Your name (optional)<br><input name="responder" maxlength="80" style="width:100%%;padding:8px;border:1px solid #e6e2f0;border-radius:6px"></label></div>'
            '<div style="margin:10px 0"><label>Note (optional)<br><textarea name="note" rows="3" style="width:100%%;padding:8px;border:1px solid #e6e2f0;border-radius:6px"></textarea></label></div>'
            '<button style="background:linear-gradient(100deg,#a63bd8,#6236e0);color:#fff;border:0;border-radius:8px;padding:10px 18px;font-weight:600;cursor:pointer">Confirm response</button></form>'
            % (D._e(b.get("account_name")), D._e(b["headline"]), D._e(b.get("why_it_matters")), cur, token,
               opt("actioned", "&#10003; <b>Accept</b>: I am taking this forward"), opt("parked", "<b>Hold</b>: remind me on the date below"),
               opt("rejected", "<b>Reject</b>: this is not useful or not correct"), accept_block, park, reasons))
    return _page("Respond to intelligence", body)


@app.post("/r/{token}")
async def respond_submit(token: str, request: Request):
    tenant, b = D.find_by_token(token)
    if not b:
        return _page("Link not valid", "<h2>This link is not valid</h2>")
    st = D.link_state(b, "released_at")
    if st:
        return _page("Link %s" % st, "<h2>This link has %s</h2>" % ("expired" if st == "expired" else "been withdrawn"))
    form = dict((await request.form()).items())
    try:
        who = (form.get("responder") or "").strip()[:80]
        D.respond(tenant, b, form.get("action"), ("%s (via %s's email)" % (who, b.get("rm_name") or "RM")) if who else (b.get("rm_email") or "rm"), "email", form.get("reason") if form.get("action") == "rejected" else None,
                  form.get("note", ""), form.get("park_until"), form.get("confirmation"), form.get("outreach"))
    except ValueError as e:
        return _page("Could not record", "<h2>Could not record your response</h2><p>%s</p><p><a href='/r/%s'>Try again</a></p>" % (D._e(e), token))
    label = D.ACTIONS[form.get("action")]
    return _page("Thank you", "<h2>Recorded: %s</h2><p>Your response is now in the %s workspace and visible to management.</p>"
                 "<p><a href='/#/inbox' style='color:#6236e0'>Open your RM inbox</a></p>" % (D._e(label), D._e(tenant["name"])))


# ------------------------------------------------------------------ scheduler

_DAILY = {"day": None}


def run_scheduled():
    now = time.time()
    today = time.strftime("%Y-%m-%d")
    if _DAILY["day"] != today:  # once a day: backup, session clean-up, retention
        _DAILY["day"] = today
        try:
            CP.backup()
            CP.purge_sessions()
            for t in db.query("SELECT id FROM tenants"):
                CP.run_retention(db.get_tenant(t["id"]))
        except Exception as e:  # never stop the scheduler
            print("[aigtm] daily maintenance failed:", e)
    for t in db.query("SELECT id FROM tenants"):
        tenant = db.get_tenant(t["id"])
        D.resurface_parked(tenant)  # parked intelligence returns to the RM on its date
        s = tenant["config"]["signals"]
        every = {"daily": 86400, "weekly": 7 * 86400}.get(s.get("schedule", "off"))
        if every and now - (s.get("last_scan_at") or 0) >= every:
            running = db.one("SELECT id FROM jobs WHERE tenant_id=? AND type='scan' AND status='running'", (t["id"],))
            if not running:
                jobs.start(t["id"], "scan", I.run_scan, t["id"], None)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8100")))
