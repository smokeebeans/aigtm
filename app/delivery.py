"""Intelligence delivery loop (from client feedback):

    AI discovers -> a person validates -> a reviewer releases -> the RM gets it in their inbox
    -> the RM responds Actioned / Parked / Rejected -> the response comes back and is tracked.

A "brief" is one piece of validated intelligence for one account, assigned to one RM.
"""
import html
import os
import secrets
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from . import db, engagement as E, intelligence as I

DAY = 86400
REJECT_REASONS = {
    "incorrect": "Information is incorrect",
    "not_relevant": "Not relevant to our business",
    "already_known": "Already known / existing relationship",
    "other": "Other",
}
ACTIONS = {"actioned": "Accepted", "parked": "On hold", "rejected": "Rejected"}


def _hist(brief, event, by, note=""):
    h = list(brief.get("history") or [])
    h.append({"at": time.time(), "event": event, "by": by, "note": note})
    return h


def _user(uid):
    return db.one("SELECT id, email, name FROM users WHERE id=?", (uid,)) if uid else None


# ------------------------------------------------------------------ prepare (AI + analyst output -> draft brief)

def how_we_know(signals):
    verified = [s for s in signals if s.get("verified_by_human")]
    pubs = {s.get("publisher_domain") or s.get("publisher") for s in signals}
    dates = [s.get("published_at") for s in signals if s.get("published_at")]
    newest = (time.time() - max(dates)) / DAY if dates else None
    parts = ["%d source%s from %d independent publisher%s" % (len(signals), "" if len(signals) == 1 else "s", len(pubs), "" if len(pubs) == 1 else "s")]
    parts.append("%d checked by a person against the original article" % len(verified))
    if newest is not None:
        parts.append("newest published %d day%s ago" % (round(newest), "" if round(newest) == 1 else "s"))
    return "; ".join(parts) + "."


def build_brief(tenant, opp_id, user=None):
    tid = tenant["id"]
    ex = db.find_by_dedup(tid, "brief", opp_id)
    if ex:
        return ex
    opp = db.get(tid, opp_id, "opportunity")
    if not opp:
        raise ValueError("Opportunity not found")
    acc = db.get(tid, opp["account_id"], "account")
    sigs = [s for s in db.find(tid, "signal", account_id=acc["id"]) if s.get("status") != "dismissed"]
    sigs.sort(key=lambda s: (s["id"] not in (opp.get("signal_ids") or []), -(s.get("published_at") or 0)))
    contacts = [c for c in db.find(tid, "contact", account_id=acc["id"]) if c.get("verified")]
    order = {"economic_buyer": 0, "decision_owner": 1, "influencer": 2, "approver": 3, "gatekeeper": 4}
    contacts.sort(key=lambda c: order.get(c.get("role"), 9))
    rm = acc.get("rm_user_id")
    data = {
        "opportunity_id": opp_id, "account_name": acc["name"], "country": acc.get("country") or "",
        "headline": "%s: %s" % (acc["name"], (sigs[0]["title"] if sigs else opp.get("what_happened", ""))[:140]),
        "what_happened": opp.get("what_happened", ""), "why_it_matters": opp.get("why_it_matters", ""),
        "recommended_action": opp.get("recommended_approach", ""), "offer": opp.get("relevant_offer", ""),
        "opportunity_status": opp.get("status"),
        "score": (acc.get("score") or {}).get("total"), "tier": (acc.get("score") or {}).get("tier"),
        "contacts": [{"name": c["name"], "title": c.get("title"), "role": c.get("role"), "email": c.get("email"),
                      "profile_url": c.get("profile_url"), "source_url": c.get("source_url"), "contact_id": c["id"]} for c in contacts[:3]],
        "sources": [{"signal_id": s["id"], "title": s["title"], "url": s["source_url"], "publisher": s.get("publisher"),
                     "date": s.get("published_at"), "verified": bool(s.get("verified_by_human")),
                     "verified_by": s.get("verified_by"), "verification_note": s.get("verification_note"),
                     "confidence": (s.get("confidence") or {}).get("class")} for s in sigs[:5]],
        "how_we_know": how_we_know(sigs[:5]),
        "rm_user_id": rm, "token": None, "history": [], "response": None,
        "reviewer": None, "released_at": None, "delivered_at": None, "opened_at": None, "park_until": None,
    }
    data["history"] = _hist(data, "prepared", (user or {}).get("email", "system"))
    rec, _ = db.put(tid, "brief", data, account_id=acc["id"], parent_id=opp_id, status="draft", dedup_key=opp_id)
    db.audit(tid, user, "brief_prepared", "brief", rec["id"])
    return rec


def build_from_handover(tenant, hid, user, verification_note):
    """A sales handover becomes an RM email after a person verifies it."""
    tid = tenant["id"]
    h = db.get(tid, hid, "handover")
    if not h:
        raise ValueError("Handover not found")
    if not (verification_note or "").strip():
        raise ValueError("Record how you verified this handover before it is sent")
    ex = db.find_by_dedup(tid, "brief", "ho:" + hid)
    if ex and ex["status"] in ("released", "delivered"):
        return ex
    acc = db.get(tid, h["account_id"], "account")
    sigs = {s["id"]: s for s in db.find(tid, "signal", account_id=h["account_id"])}
    srcs = []
    for s in db.find(tid, "signal", account_id=h["account_id"], limit=5):
        srcs.append({"signal_id": s["id"], "title": s["title"], "url": s["source_url"], "publisher": s.get("publisher"), "date": s.get("published_at"),
                     "verified": bool(s.get("verified_by_human")), "verified_by": s.get("verified_by"), "verification_note": s.get("verification_note"),
                     "confidence": (s.get("confidence") or {}).get("class")})
    opp = h.get("opportunity") or {}
    qs = h.get("discovery_questions") or []
    lead = db.get(tid, h["lead_id"], "lead")
    contacts = [{"name": c["name"], "title": c.get("title"), "role": c.get("role"), "email": c.get("email"), "profile_url": c.get("profile_url"),
                 "source_url": c.get("source_url"), "contact_id": None} for c in (h.get("contacts") or []) if c.get("verified")]
    contacts.sort(key=lambda c: c["name"] != h.get("contact_name"))
    data = {
        "kind_of": "handover", "handover_id": hid, "lead_id": h["lead_id"], "contact_id": (lead or {}).get("contact_id"),
        "opportunity_id": None, "account_name": h["account_name"], "country": (acc or {}).get("country") or "",
        "headline": "Sales handover: %s at %s" % (h["contact_name"], h["account_name"]),
        "what_happened": opp.get("what_happened") or (srcs[0]["title"] if srcs else ""),
        "why_it_matters": h.get("recommended_approach", ""),
        "recommended_action": "Book a first call. Start with: " + (qs[0] if qs else "confirm the need and timeline."),
        "discovery_questions": qs, "risks": h.get("risks") or [],
        "score": (h.get("account_overview") or {}).get("score"), "tier": (h.get("account_overview") or {}).get("tier"),
        "contacts": contacts[:3], "sources": srcs, "how_we_know": how_we_know(list(sigs.values())[:5]),
        "verification_note": verification_note, "verified_by": user["email"], "rm_user_id": (acc or {}).get("rm_user_id"),
        "token": None, "response": None, "reviewer": None, "released_at": None, "delivered_at": None, "opened_at": None, "park_until": None,
        "history": [{"at": time.time(), "event": "handover verified", "by": user["email"], "note": verification_note}],
    }
    if ex:
        db.update(tid, ex["id"], data, status="draft")
        return db.get(tid, ex["id"])
    rec, _ = db.put(tid, "brief", data, account_id=h["account_id"], parent_id=hid, status="draft", dedup_key="ho:" + hid)
    db.audit(tid, user, "handover_verified", "handover", hid, {"note": verification_note})
    return rec


def prepare_all(tenant, user=None):
    made = 0
    for o in db.find(tenant["id"], "opportunity", limit=500):
        if o["status"] in ("Strong opportunity", "Possible") and not db.find_by_dedup(tenant["id"], "brief", o["id"]):
            build_brief(tenant, o["id"], user)
            made += 1
    return made


# ------------------------------------------------------------------ release (human validation gate)

def release(tenant, user, brief_id, rm_user_id=None, edits=None):
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Brief not found")
    if b["status"] not in ("draft", "parked"):
        raise ValueError("Only draft or parked intelligence can be released")
    if not any(s.get("verified") for s in b.get("sources") or []):
        raise ValueError("At least one source must be verified by a person before release")
    rm_user_id = rm_user_id or b.get("rm_user_id")
    if not rm_user_id:
        raise ValueError("Choose the relationship manager who should receive this")
    if not db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (rm_user_id, tid)):
        raise ValueError("That RM is not a member of this workspace")
    patch = {k: v for k, v in (edits or {}).items() if k in ("headline", "what_happened", "why_it_matters", "recommended_action")}
    rm = _user(rm_user_id)
    patch.update(rm_user_id=rm_user_id, rm_email=rm["email"], rm_name=rm["name"], reviewer=user["email"],
                 released_at=time.time(), token=b.get("token") or secrets.token_urlsafe(24), delivered_at=None,
                 history=_hist(b, "released", user["email"], "to %s" % rm["email"]))
    db.update(tid, brief_id, patch, status="released")
    db.audit(tid, user, "brief_released", "brief", brief_id, {"rm": rm["email"]})
    return db.get(tid, brief_id)


# ------------------------------------------------------------------ RM response (comes back to the central system)

def respond(tenant, brief, action, by, via="app", reason=None, note="", park_until=None):
    tid = tenant["id"]
    if action not in ACTIONS:
        raise ValueError("Unknown response")
    if brief["status"] not in ("released", "delivered", "actioned", "parked", "rejected"):
        raise ValueError("This intelligence has not been released yet")
    resp = {"action": action, "note": (note or "")[:1000], "by": by, "via": via, "at": time.time()}
    patch = {}
    if action == "parked":
        try:
            ts = time.mktime(time.strptime(park_until or "", "%Y-%m-%d")) if park_until else time.time() + 14 * DAY
        except ValueError:
            raise ValueError("Park date must be YYYY-MM-DD")
        resp["park_until"] = patch["park_until"] = ts
    if action == "rejected":
        if reason not in REJECT_REASONS:
            raise ValueError("Choose why this is rejected")
        resp["reason"] = reason
        resp["reason_label"] = REJECT_REASONS[reason]
    patch.update(response=resp, history=_hist(brief, ACTIONS[action].lower(), by,
                                              (REJECT_REASONS.get(reason, "") + (": " if reason and note else "") + (note or "")).strip()))
    db.update(tid, brief["id"], patch, status=action)
    actor = {"email": by}
    # Handover emails: the RM's answer is the sales decision on that lead.
    if brief.get("handover_id"):
        decision = {"actioned": "accepted", "parked": "needs_qualification", "rejected": "rejected"}[action]
        label = "%s via %s%s" % (ACTIONS[action], via, (": " + note) if note else "")
        E.decide_handover(tenant, actor, brief["handover_id"], decision, label)
        if action == "parked":
            db.update(tid, brief["lead_id"], {"follow_up_date": time.strftime("%Y-%m-%d", time.localtime(resp["park_until"]))}, status="Nurture")
        db.update(tid, brief["lead_id"], {"rm_response": dict(resp, label=ACTIONS[action]), "last_engagement_at": time.time()})
        db.audit(tid, actor, "rm_" + action, "brief", brief["id"], {"via": via, "reason": reason, "note": note, "handover": brief["handover_id"]})
        return db.get(tid, brief["id"])
    # Feedback into the shared intelligence layer
    if action == "actioned":
        for c in (brief.get("contacts") or [])[:1]:
            lead = E.ensure_lead(tenant, c["contact_id"], user=actor)
            E.log_activity(tenant, actor, lead["id"], "rm_action", "RM accepted intelligence: %s%s" % (brief["headline"][:120], (" (" + note + ")") if note else ""))
            db.update(tid, lead["id"], {"engagement": "RM accepted intelligence", "last_engagement_at": time.time(),
                                        "rm_response": dict(resp, label=ACTIONS[action])}, status="Engaged" if lead["status"] == "New" else None)
    if action in ("parked", "rejected"):  # record the RM's answer on the lead for the main contact too
        for c in (brief.get("contacts") or [])[:1]:
            lead = db.find_by_dedup(tid, "lead", c.get("contact_id") or "")
            if lead:
                E.log_activity(tenant, actor, lead["id"], "rm_" + action, "RM %s intelligence%s" % (ACTIONS[action].lower(), (": " + note) if note else ""))
                db.update(tid, lead["id"], {"rm_response": dict(resp, label=ACTIONS[action])},
                          status="Nurture" if action == "parked" and lead["status"] == "New" else None)
    if action == "rejected" and reason == "incorrect":
        for s in brief.get("sources") or []:
            sig = db.get(tid, s["signal_id"], "signal")
            if sig:
                db.update(tid, sig["id"], {"human_conflict": True, "verification_note": "Rejected by RM %s as incorrect: %s" % (by, note)}, status="reviewed")
        I.refresh_confidence_for_account(tenant, brief["account_id"])
        I.score_account(tenant, brief["account_id"])
    if action == "rejected" and reason == "not_relevant":
        db.update(tid, brief["account_id"], {"rm_feedback": "Marked not relevant by %s" % by})
    db.audit(tid, actor, "rm_" + action, "brief", brief["id"], {"via": via, "reason": reason, "note": note})
    return db.get(tid, brief["id"])


def find_by_token(token):
    if not token or len(token) < 20:
        return None, None
    rows = db.query("SELECT tenant_id, id FROM records WHERE kind='brief' AND data LIKE ?", ('%"token": "' + token.replace("%", "") + '"%',))
    if len(rows) != 1:
        return None, None
    tenant = db.get_tenant(rows[0]["tenant_id"])
    return tenant, db.get(tenant["id"], rows[0]["id"], "brief")


def mark_opened(tenant, brief, via="email"):
    if not brief.get("opened_at"):
        db.update(tenant["id"], brief["id"], {"opened_at": time.time(), "history": _hist(brief, "opened", brief.get("rm_email", ""), via)})


def resurface_parked(tenant):
    """Parked intelligence comes back to the RM on its date."""
    n = 0
    for b in db.find(tenant["id"], "brief", status="parked", limit=1000):
        if b.get("park_until") and b["park_until"] <= time.time():
            db.update(tenant["id"], b["id"], {"delivered_at": None, "resurfaced": (b.get("resurfaced") or 0) + 1,
                                              "history": _hist(b, "resurfaced", "system", "park date reached")}, status="released")
            n += 1
    return n


# ------------------------------------------------------------------ email newsletter

def smtp_configured():
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("MAIL_FROM"))


def _e(s):
    return html.escape(str(s or ""))


def render_newsletter(tenant, rm, briefs, base_url):
    btn = ('<a href="{u}" style="display:inline-block;padding:9px 16px;margin:0 6px 6px 0;border-radius:8px;'
           'font:600 14px Arial,sans-serif;text-decoration:none;color:{fg};background:{bg};border:1px solid {bd}">{t}</a>')
    cards = []
    for b in briefs:
        link = "%s/r/%s" % (base_url, b["token"])
        srcs = "".join('<li style="margin:2px 0"><a href="%s" style="color:#6236e0">%s</a> <span style="color:#8e89a3">%s, %s%s</span></li>'
                       % (_e(s["url"]), _e(s["title"]), _e(s.get("publisher")), time.strftime("%d %b %Y", time.gmtime(s["date"])) if s.get("date") else "",
                          ", verified" if s.get("verified") else "") for s in b.get("sources") or [])
        people = "".join('<li style="margin:2px 0"><b>%s</b>, %s%s</li>' % (_e(c["name"]), _e(c.get("title")),
                         (' &middot; <a href="%s" style="color:#6236e0">LinkedIn</a>' % _e(c["profile_url"])) if c.get("profile_url") else "")
                         for c in b.get("contacts") or [])
        resurfaced = '<div style="font:600 12px Arial;color:#a86400;margin-bottom:6px">Back from parked</div>' if b.get("resurfaced") else ""
        cards.append(
            '<div style="border:1px solid #e6e2f0;border-radius:12px;padding:18px;margin:0 0 16px;background:#fff">%s'
            '<div style="font:600 12px Arial;color:#6236e0;text-transform:uppercase;letter-spacing:.05em">%s%s &middot; %s</div>'
            '<div style="font:700 17px Arial;color:#1a1630;margin:6px 0 10px">%s</div>'
            '<div style="font:14px/1.5 Arial;color:#1a1630"><b>What happened.</b> %s</div>'
            '<div style="font:14px/1.5 Arial;color:#1a1630;margin-top:6px"><b>Why it matters.</b> %s</div>'
            '<div style="font:14px/1.5 Arial;color:#1a1630;margin-top:6px"><b>Suggested next step.</b> %s</div>'
            '%s'
            '<div style="font:13px Arial;color:#5f5a75;margin-top:10px"><b>Who to talk to</b><ul style="margin:4px 0 0;padding-left:18px">%s</ul></div>'
            '<div style="font:13px Arial;color:#5f5a75;margin-top:8px"><b>How we know this:</b> %s<ul style="margin:4px 0 0;padding-left:18px">%s</ul></div>'
            '<div style="margin-top:14px">%s%s%s</div></div>'
            % (resurfaced, _e(b.get("tier") or ""), (" &middot; score %s" % b["score"]) if b.get("score") is not None else "", _e(b.get("country") or "Global"),
               _e(b["headline"]), _e(b["what_happened"]), _e(b["why_it_matters"]), _e(b["recommended_action"]),
               ('<div style="font:13px/1.5 Arial;color:#1a1630;margin-top:8px"><b>First-call questions</b><ol style="margin:4px 0 0;padding-left:18px">%s</ol></div>'
                % "".join("<li>%s</li>" % _e(q) for q in b["discovery_questions"][:5])) if b.get("discovery_questions") else "",
               people or "<li>No verified contact yet</li>",
               _e(b.get("how_we_know")), srcs,
               btn.format(u=link + "?a=actioned", fg="#fff", bg="#1f8a4c", bd="#1f8a4c", t="&#10003; Accept"),
               btn.format(u=link + "?a=parked", fg="#a86400", bg="#fdf1dc", bd="#f3d9a6", t="Hold"),
               btn.format(u=link + "?a=rejected", fg="#c0352b", bg="#fbe6e4", bd="#f1c4bf", t="Reject")))
    pixel = "".join('<img src="%s/r/%s/o.gif" width="1" height="1" alt="" style="display:none">' % (base_url, b["token"]) for b in briefs)
    return (
        '<!doctype html><html><body style="margin:0;background:#f7f6fb;padding:24px 12px">'
        '<div style="max-width:640px;margin:0 auto">'
        '<div style="height:4px;border-radius:4px;background:linear-gradient(100deg,#a63bd8,#7b3fe0,#4b3fe6,#1b22cc)"></div>'
        '<div style="padding:18px 4px"><img src="%s/static/evolvworks-logo.png" alt="EvolvWorks" width="170" style="display:block">'
        '<div style="font:700 20px Arial;color:#1a1630;margin-top:14px">Validated intelligence for %s</div>'
        '<div style="font:14px Arial;color:#5f5a75;margin-top:4px">%d item%s for %s. Found by the AI agents, checked by a person. Please respond to each one.</div></div>'
        '%s'
        '<div style="font:12px Arial;color:#8e89a3;padding:8px 4px">Your response is recorded in the %s workspace. Reply to this email if anything looks wrong.</div>'
        '%s</div></body></html>'
        % (base_url, _e(rm["name"] or rm["email"]), len(briefs), "" if len(briefs) == 1 else "s", _e(tenant["name"]), "".join(cards), _e(tenant["name"]), pixel))


def send_newsletters(tenant, user, base_url, rm_user_id=None):
    """One digest per RM with all released, not-yet-delivered intelligence. Sends by SMTP when configured;
    always stores the newsletter so it can be previewed in the app."""
    tid = tenant["id"]
    pending = [b for b in db.find(tid, "brief", status="released", limit=2000) if not b.get("delivered_at")]
    if rm_user_id:
        pending = [b for b in pending if b.get("rm_user_id") == rm_user_id]
    by_rm = {}
    for b in pending:
        by_rm.setdefault(b["rm_user_id"], []).append(b)
    results = []
    for uid, items in by_rm.items():
        rm = _user(uid)
        body = render_newsletter(tenant, rm, items, base_url.rstrip("/"))
        subject = "%d validated intelligence item%s for you: %s" % (len(items), "" if len(items) == 1 else "s", tenant["name"])
        sent, error = False, None
        if smtp_configured():
            try:
                msg = MIMEMultipart("alternative")
                msg["Subject"], msg["From"], msg["To"] = subject, os.environ["MAIL_FROM"], rm["email"]
                msg.attach(MIMEText("Open this email in an HTML-capable client, or visit %s/#/inbox" % base_url, "plain"))
                msg.attach(MIMEText(body, "html"))
                port = int(os.environ.get("SMTP_PORT", "587"))
                cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
                with cls(os.environ["SMTP_HOST"], port, timeout=20) as s:
                    if port != 465 and os.environ.get("SMTP_STARTTLS", "1") == "1":
                        s.starttls()
                    if os.environ.get("SMTP_USER"):
                        s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASS", ""))
                    s.sendmail(os.environ["MAIL_FROM"], [rm["email"]], msg.as_string())
                sent = True
            except Exception as e:
                error = str(e)[:200]
        nl, _ = db.put(tid, "newsletter", {"rm_user_id": uid, "rm_email": rm["email"], "subject": subject, "html": body,
                                           "brief_ids": [b["id"] for b in items], "sent": sent, "error": error,
                                           "by": user["email"]}, status="sent" if sent else "preview")
        for b in items:
            db.update(tid, b["id"], {"delivered_at": time.time() if sent else b.get("delivered_at"), "newsletter_id": nl["id"],
                                     "history": _hist(b, "emailed" if sent else "newsletter prepared", user["email"],
                                                      rm["email"] if sent else (error or "SMTP not configured: available in RM inbox"))},
                      status="delivered" if sent else "released")
        db.audit(tid, user, "newsletter_sent" if sent else "newsletter_prepared", "newsletter", nl["id"], {"rm": rm["email"], "items": len(items), "error": error})
        results.append({"rm": rm["email"], "items": len(items), "sent": sent, "error": error, "newsletter_id": nl["id"]})
    return results


# ------------------------------------------------------------------ management tracking

def tracker(tenant, country=None):
    tid = tenant["id"]
    ids = E.account_ids_for(tid, country)
    briefs = [b for b in db.find(tid, "brief", limit=5000) if E.in_market(b, ids)]
    stages = ["draft", "released", "delivered", "actioned", "parked", "rejected"]
    counts = {s: sum(1 for b in briefs if b["status"] == s) for s in stages}
    counts["opened"] = sum(1 for b in briefs if b.get("opened_at"))
    rms = {}
    for b in briefs:
        if not b.get("rm_user_id") or b["status"] == "draft":
            continue
        r = rms.setdefault(b["rm_user_id"], {"rm": b.get("rm_name") or b.get("rm_email"), "email": b.get("rm_email"), "received": 0,
                                             "opened": 0, "actioned": 0, "parked": 0, "rejected": 0, "awaiting": 0, "_times": []})
        r["received"] += 1
        r["opened"] += 1 if b.get("opened_at") else 0
        if b["status"] in ("actioned", "parked", "rejected"):
            r[b["status"]] += 1
            if b.get("response") and b.get("released_at"):
                r["_times"].append((b["response"]["at"] - b["released_at"]) / 3600.0)
        else:
            r["awaiting"] += 1
    for r in rms.values():
        t = r.pop("_times")
        r["avg_response_hours"] = round(sum(t) / len(t), 1) if t else None
        done = r["actioned"] + r["parked"] + r["rejected"]
        r["response_rate"] = round(100.0 * done / r["received"]) if r["received"] else 0
    reasons = {}
    for b in briefs:
        if b["status"] == "rejected" and b.get("response"):
            k = b["response"].get("reason_label", "Other")
            reasons[k] = reasons.get(k, 0) + 1
    return {"counts": counts, "rms": list(rms.values()), "reject_reasons": reasons, "smtp": smtp_configured(),
            "items": [{k: b.get(k) for k in ("id", "headline", "account_name", "account_id", "country", "status", "rm_email", "rm_name", "reviewer",
                                             "released_at", "delivered_at", "opened_at", "response", "history", "park_until", "tier", "score")}
                      for b in sorted(briefs, key=lambda x: -(x.get("updated_at") or 0))]}
