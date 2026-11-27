"""Privacy, consent, data-subject rights, retention, backups and sign-in protection.

The legal texts live in docs/legal/*.md and are served as pages at /legal/<doc>.
"""
import html
import json
import os
import re
import sqlite3
import time

from . import db

ROOT = os.path.dirname(os.path.dirname(__file__))
LEGAL_DIR = os.path.join(ROOT, "docs", "legal")
VERSION = "2026-11-27"  # bump when a policy changes materially: users are asked to accept again
DOCS = {
    "privacy": "Privacy Policy", "terms": "Terms & Conditions", "cookies": "Cookie Policy", "dpa": "Data Processing Agreement",
    "retention": "Data Retention & Deletion", "breach": "Data Breach Response", "subprocessors": "Sub-processors", "transfers": "International Transfers",
}
CONSENT_DOCS = ["terms", "privacy"]
DAY = 86400
# Statutory response times for data-subject requests
DSR_DEADLINE_DAYS = {"UK": 30, "Singapore": 30, "California / US": 45, "Other": 30}
DSR_TYPES = {"access": "Access / copy of data", "erasure": "Erasure", "objection": "Objection / stop contacting", "correction": "Correction",
             "portability": "Portability", "opt_out": "Opt out of sale/sharing (CCPA)"}


def init():
    db.execute("""CREATE TABLE IF NOT EXISTS consents (
        user_id TEXT NOT NULL, doc TEXT NOT NULL, version TEXT NOT NULL, at REAL, PRIMARY KEY (user_id, doc, version))""")


# ------------------------------------------------------------------ legal pages

def _inline(s):
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2" rel="noopener">\1</a>', s)
    return s


def md_to_html(text):
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:\-|]+\|$", lines[i + 1].strip()):
            head = [c.strip() for c in ln.strip().strip("|").split("|")]
            rows, i = [], i + 2
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><tr>%s</tr>%s</table>" % ("".join("<th>%s</th>" % _inline(h) for h in head),
                                                        "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % _inline(c) for c in r) for r in rows)))
            continue
        m = re.match(r"^(#{1,3}) (.*)", ln)
        if m:
            out.append("<h%d>%s</h%d>" % (len(m.group(1)), _inline(m.group(2)), len(m.group(1))))
        elif re.match(r"^\s*([-*]|\d+\.) ", ln):
            tag = "ol" if re.match(r"^\s*\d+\.", ln) else "ul"
            items = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+\.) ", lines[i]):
                items.append("<li>%s</li>" % _inline(re.sub(r"^\s*([-*]|\d+\.) ", "", lines[i])))
                i += 1
            out.append("<%s>%s</%s>" % (tag, "".join(items), tag))
            continue
        elif ln.strip():
            out.append("<p>%s</p>" % _inline(ln))
        i += 1
    return "\n".join(out)


def legal_page(slug):
    if slug not in DOCS:
        return None
    with open(os.path.join(LEGAL_DIR, slug + ".md"), encoding="utf-8") as f:
        body = md_to_html(f.read())
    nav = " · ".join('<a href="/legal/%s"%s>%s</a>' % (k, ' style="font-weight:700"' if k == slug else "", v) for k, v in DOCS.items())
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s · EvolvWorks AI GTM</title><link rel="icon" href="/static/favicon.png"><style>'
            'body{margin:0;background:#f7f6fb;color:#1a1630;font:15px/1.6 -apple-system,Segoe UI,Arial,sans-serif}'
            '.w{max-width:860px;margin:0 auto;padding:24px 16px}.c{background:#fff;border:1px solid #e6e2f0;border-radius:12px;padding:24px}'
            'a{color:#6236e0}h1{margin-top:0}table{border-collapse:collapse;width:100%%;margin:10px 0;font-size:14px}'
            'th,td{border:1px solid #e6e2f0;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f3f1fa}'
            '.nav{font-size:13px;margin:14px 0}.d{background:#fff7e6;border:1px solid #f3d9a6;border-radius:8px;padding:8px 12px;font-size:13px;margin-bottom:14px}'
            '@media (prefers-color-scheme:dark){body{background:#141220;color:#ece9f7}.c{background:#1d1a2c;border-color:#2e2a44}th{background:#26223a}th,td{border-color:#2e2a44}a{color:#a98bff}.d{background:#2b2414;border-color:#5a4520}}'
            '</style></head><body><div class="w"><a href="/"><img src="/static/evolvworks-logo.png" alt="EvolvWorks" width="160"></a>'
            '<div class="nav">%s</div><div class="c"><div class="d">Draft pending review by qualified legal counsel. Version %s.</div>%s</div></div></body></html>'
            % (html.escape(DOCS[slug]), nav, VERSION, body))


# ------------------------------------------------------------------ consent (terms + privacy acceptance)

def consents_needed(user_id):
    have = {r["doc"] for r in db.query("SELECT doc FROM consents WHERE user_id=? AND version=?", (user_id, VERSION))}
    return [d for d in CONSENT_DOCS if d not in have]


def accept(user, docs, tenant_id=None):
    docs = [d for d in docs if d in CONSENT_DOCS]
    for d in docs:
        if not db.one("SELECT doc FROM consents WHERE user_id=? AND doc=? AND version=?", (user["id"], d, VERSION)):
            db.execute("INSERT INTO consents (user_id, doc, version, at) VALUES (?,?,?,?)", (user["id"], d, VERSION, time.time()))
    db.audit(tenant_id, user, "policies_accepted", None, None, {"docs": docs, "version": VERSION})
    return consents_needed(user["id"])


# ------------------------------------------------------------------ platform user's own data (access / portability / erasure request)

def export_user(user):
    uid = user["id"]
    u = db.one("SELECT id, email, name, created_at FROM users WHERE id=?", (uid,))
    out = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "account": u,
           "memberships": db.query("SELECT m.tenant_id, t.name AS workspace, m.role FROM memberships m JOIN tenants t ON t.id=m.tenant_id WHERE m.user_id=?", (uid,)),
           "policy_acceptances": db.query("SELECT doc, version, at FROM consents WHERE user_id=?", (uid,)),
           "activity_log": db.query("SELECT tenant_id, action, kind, record_id, detail, at FROM audit WHERE user_id=? OR user_email=? ORDER BY at DESC LIMIT 5000", (uid, u["email"])),
           "intelligence_assigned_to_me": []}
    for m in out["memberships"]:
        for b in db.find(m["tenant_id"], "brief", limit=5000):
            if b.get("rm_user_id") == uid:
                out["intelligence_assigned_to_me"].append({k: b.get(k) for k in ("id", "account_name", "headline", "status", "released_at", "opened_at", "response",
                                                                                 "rm_emails", "instructions")})
    return out


def request_account_deletion(user, tenant_id, note=""):
    rec, _ = db.put(tenant_id, "dsr", {"subject": user["email"], "subject_kind": "platform_user", "user_id": user["id"], "type": "erasure",
                                       "jurisdiction": "Other", "received_at": time.time(), "due_at": time.time() + 30 * DAY, "note": (note or "")[:500],
                                       "log": [{"at": time.time(), "by": user["email"], "event": "received (self-service)"}]}, status="open")
    db.audit(tenant_id, user, "dsr_received", "dsr", rec["id"], {"type": "erasure", "self": True})
    return rec


# ------------------------------------------------------------------ business contacts: search, export, suppress, erase

def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def suppression_key(name, org="", profile_url=""):
    if profile_url:
        return "url:" + profile_url.lower().split("?")[0].rstrip("/").replace("https://", "").replace("http://", "").split(".linkedin.com")[-1]
    return "name:%s|%s" % (_norm(name), _norm(org))


def is_suppressed(tid, name, org="", profile_url=""):
    keys = {suppression_key(name, org)}
    if profile_url:
        keys.add(suppression_key(name, org, profile_url))
    return any(db.find_by_dedup(tid, "suppression", k) for k in keys)


def search_subject(tid, q):
    q = _norm(q)
    if len(q) < 2:
        return []
    out = []
    accounts = {a["id"]: a for a in db.find(tid, "account", limit=5000)}
    for c in db.find(tid, "contact", limit=10000):
        hay = _norm(" ".join([c.get("name", ""), c.get("email", ""), c.get("profile_url", ""), c.get("title", "")]))
        if q in hay:
            leads = [l for l in db.find(tid, "lead", limit=10000) if l.get("contact_id") == c["id"]]
            out.append({"contact_id": c["id"], "name": c.get("name"), "title": c.get("title"), "organisation": (accounts.get(c.get("account_id")) or {}).get("name"),
                        "profile_url": c.get("profile_url"), "email": c.get("email"), "leads": len(leads), "do_not_contact": bool(c.get("do_not_contact")),
                        "added": c.get("created_at")})
    out += [{"suppressed": True, "key": s["dedup_key"] if "dedup_key" in s else "", "name": s.get("name"), "organisation": s.get("organisation"), "at": s.get("created_at")}
            for s in db.find(tid, "suppression", limit=5000) if q in _norm(s.get("name", "") + " " + s.get("organisation", ""))]
    return out


def export_contact(tid, contact_id):
    c = db.get(tid, contact_id, "contact")
    if not c:
        raise ValueError("Not found")
    acc = db.get(tid, c.get("account_id"), "account") or {}
    leads = [l for l in db.find(tid, "lead", limit=10000) if l.get("contact_id") == contact_id]
    seqs = [s for s in db.find(tid, "sequence", limit=10000) if s.get("contact_id") == contact_id]
    acts = [a for a in db.find(tid, "activity", limit=20000) if a.get("parent_id") in {l["id"] for l in leads} or a.get("lead_id") in {l["id"] for l in leads}]
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "controller": "EvolvWorks / client workspace",
            "sources": "Public business sources listed below", "contact": c, "organisation": acc.get("name"), "leads": leads,
            "outreach_sequences": seqs, "activity": acts}


def _add_suppression(tid, user, name, org, profile_url, reason):
    for key in {suppression_key(name, org)} | ({suppression_key(name, org, profile_url)} if profile_url else set()):
        db.put(tid, "suppression", {"name": name, "organisation": org, "reason": reason, "by": user["email"]}, status="active", dedup_key=key)


def suppress_contact(tid, user, contact_id, reason="objection"):
    """Stop all contact (objection / opt-out). Keeps the record but blocks outreach and re-adding."""
    c = db.get(tid, contact_id, "contact")
    if not c:
        raise ValueError("Not found")
    acc = db.get(tid, c.get("account_id"), "account") or {}
    db.update(tid, contact_id, {"do_not_contact": True, "do_not_contact_reason": reason, "do_not_contact_at": time.time()})
    for s in db.find(tid, "sequence", limit=10000):
        if s.get("contact_id") == contact_id and s["status"] not in ("stopped", "completed"):
            db.update(tid, s["id"], {"stopped_reason": "Contact opted out"}, status="stopped")
    for l in db.find(tid, "lead", limit=10000):
        if l.get("contact_id") == contact_id:
            db.update(tid, l["id"], {"do_not_contact": True}, status="Disqualified")
    _add_suppression(tid, user, c.get("name"), acc.get("name", ""), c.get("profile_url", ""), reason)
    db.audit(tid, user, "contact_suppressed", "contact", contact_id, {"reason": reason})
    return {"ok": True}


def erase_contact(tid, user, contact_id, reason="erasure request"):
    """Erase a business contact everywhere in the workspace, keeping only a minimal suppression entry so they are not re-added."""
    c = db.get(tid, contact_id, "contact")
    if not c:
        raise ValueError("Not found")
    acc = db.get(tid, c.get("account_id"), "account") or {}
    n = 0
    lead_ids = set()
    for l in db.find(tid, "lead", limit=10000):
        if l.get("contact_id") == contact_id:
            lead_ids.add(l["id"])
            db.delete(tid, l["id"])
            n += 1
    for kind in ("sequence", "handover"):
        for r in db.find(tid, kind, limit=10000):
            if r.get("contact_id") == contact_id or r.get("lead_id") in lead_ids:
                db.delete(tid, r["id"])
                n += 1
    for a in db.find(tid, "activity", limit=50000):
        if a.get("parent_id") in lead_ids or a.get("lead_id") in lead_ids:
            db.delete(tid, a["id"])
            n += 1
    for b in db.find(tid, "brief", limit=5000):  # remove from intelligence briefs (contacts list and email template)
        cs = [x for x in (b.get("contacts") or []) if x.get("contact_id") != contact_id]
        if len(cs) != len(b.get("contacts") or []):
            db.update(tid, b["id"], {"contacts": cs})
            n += 1
    db.delete(tid, contact_id)
    _add_suppression(tid, user, c.get("name"), acc.get("name", ""), c.get("profile_url", ""), reason)
    db.audit(tid, user, "contact_erased", "contact", contact_id, {"records_removed": n + 1, "reason": reason})
    return {"ok": True, "records_removed": n + 1}


def log_dsr(tid, user, p):
    j = p.get("jurisdiction") if p.get("jurisdiction") in DSR_DEADLINE_DAYS else "Other"
    t = p.get("type") if p.get("type") in DSR_TYPES else "access"
    subject = (p.get("subject") or "").strip()
    if not subject:
        raise ValueError("Who is the request from?")
    now = time.time()
    rec, _ = db.put(tid, "dsr", {"subject": subject[:200], "subject_kind": p.get("subject_kind") or "business_contact", "type": t, "jurisdiction": j,
                                 "received_at": now, "due_at": now + DSR_DEADLINE_DAYS[j] * DAY, "note": (p.get("note") or "")[:1000],
                                 "contact_id": p.get("contact_id"), "log": [{"at": now, "by": user["email"], "event": "received"}]}, status="open")
    db.audit(tid, user, "dsr_received", "dsr", rec["id"], {"type": t, "jurisdiction": j})
    return rec


def close_dsr(tid, user, dsr_id, outcome):
    d = db.get(tid, dsr_id, "dsr")
    if not d:
        raise ValueError("Not found")
    db.update(tid, dsr_id, {"closed_at": time.time(), "outcome": (outcome or "completed")[:500],
                            "log": list(d.get("log") or []) + [{"at": time.time(), "by": user["email"], "event": "closed: " + (outcome or "completed")[:200]}]}, status="closed")
    db.audit(tid, user, "dsr_closed", "dsr", dsr_id, {"outcome": outcome})
    return db.get(tid, dsr_id)


# ------------------------------------------------------------------ retention (daily) and backups

def retention_settings(tenant):
    g = (tenant.get("config") or {}).get("governance") or {}
    num = lambda k, d: max(30, int(g.get(k) or d))
    return {"signals_days": num("retention_days", 365), "contact_days": num("contact_retention_days", 730),
            "email_log_days": num("email_log_retention_days", 365), "audit_days": num("audit_retention_days", 730)}


def run_retention(tenant, user=None):
    tid, now, s = tenant["id"], time.time(), retention_settings(tenant)
    res = {"signals": 0, "contacts": 0, "email_logs": 0, "audit": 0}
    for sig in db.find(tid, "signal", status="dismissed", limit=20000):  # only signals dismissed as not relevant
        if (sig.get("updated_at") or now) < now - s["signals_days"] * DAY:
            db.delete(tid, sig["id"])
            res["signals"] += 1
    cutoff = now - s["contact_days"] * DAY
    leads = {}
    for l in db.find(tid, "lead", limit=20000):
        leads.setdefault(l.get("contact_id"), []).append(l)
    actor = user or {"email": "system (retention)"}
    for c in db.find(tid, "contact", limit=20000):
        last = max([c.get("updated_at") or 0] + [max(l.get("updated_at") or 0, l.get("last_engagement_at") or 0) for l in leads.get(c["id"], [])])
        if last and last < cutoff:
            erase_contact(tid, actor, c["id"], "retention period ended (no activity)")
            res["contacts"] += 1
    for d in db.find(tid, "dispatch", limit=5000) + db.find(tid, "newsletter", limit=5000):
        if (d.get("created_at") or now) < now - s["email_log_days"] * DAY and d.get("html"):
            db.update(tid, d["id"], {"html": "<p>Removed under the retention policy.</p>"})
            res["email_logs"] += 1
    db.execute("DELETE FROM audit WHERE tenant_id=? AND at < ?", (tid, now - s["audit_days"] * DAY))
    db.audit(tid, actor, "retention_run", None, None, dict(res, settings=s))
    return res


def purge_sessions():
    db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))


def backup(keep=14):
    """Daily SQLite backup on the persistent disk (Postgres: use the provider's managed backups)."""
    if db.IS_PG:
        return None
    folder = os.path.join(os.path.dirname(db.SQLITE_PATH) or ".", "backups")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "aigtm-%s.db" % time.strftime("%Y%m%d"))
    if os.path.exists(path):
        return path
    src = sqlite3.connect(db.SQLITE_PATH)
    dst = sqlite3.connect(path)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    files = sorted(f for f in os.listdir(folder) if f.startswith("aigtm-") and f.endswith(".db"))
    for f in files[:-keep]:
        os.remove(os.path.join(folder, f))
    return path


def backup_status():
    if db.IS_PG:
        return {"type": "postgres", "files": []}
    folder = os.path.join(os.path.dirname(db.SQLITE_PATH) or ".", "backups")
    files = sorted(f for f in os.listdir(folder)) if os.path.isdir(folder) else []
    return {"type": "sqlite", "folder": folder, "files": files[-14:], "latest": files[-1] if files else None}


# ------------------------------------------------------------------ sign-in protection

_FAILS = {}


def login_blocked(key):
    now = time.time()
    hits = [t for t in _FAILS.get(key, []) if now - t < 900]
    _FAILS[key] = hits
    return len(hits) >= 8  # 8 failures in 15 minutes per email+IP


def login_failed(key):
    _FAILS.setdefault(key, []).append(time.time())


def login_ok(key):
    _FAILS.pop(key, None)


def password_problem(pw):
    if len(pw or "") < 10:
        return "Use at least 10 characters"
    if pw.lower() == pw or not re.search(r"\d", pw):
        return "Use a mix of upper and lower case letters and at least one number"
    return None
