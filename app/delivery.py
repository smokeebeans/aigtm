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
import urllib.parse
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
# What the RM has actually done or intends to do when accepting (one click, note optional)
ACCEPT_CONFIRMATIONS = {
    "contacted": "I have already reached out",
    "tracking": "Already tracking this opportunity",
    "followup": "Added to my follow-up list",
    "note": "Accepted (see note)",
}
# Accepting is not the same as executing outreach: the RM chooses who does it
OUTREACH_MODES = {
    "evolvworks": "Help me with outreach (EvolvWorks)",
    "self": "I will do the outreach myself",
}
ALLOCATION_MODES = {
    "live": "Live: the reviewer picks the RM when releasing",
    "weekly": "Weekly review: approved items are allocated to RMs in a weekly meeting",
}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]


def settings(tenant):
    """Per-workspace delivery settings: RM-facing labels (editable once agreed with the client), allocation mode, email style."""
    d = (tenant.get("config") or {}).get("delivery") or {}
    conf = dict(ACCEPT_CONFIRMATIONS)
    conf.update({k: str(v).strip()[:120] for k, v in (d.get("confirmations") or {}).items() if k in ACCEPT_CONFIRMATIONS and str(v).strip()})
    modes = dict(OUTREACH_MODES)
    modes.update({k: str(v).strip()[:120] for k, v in (d.get("outreach_modes") or {}).items() if k in OUTREACH_MODES and str(v).strip()})
    return {"confirmations": conf, "outreach_modes": modes,
            "allocation_mode": d.get("allocation_mode") if d.get("allocation_mode") in ALLOCATION_MODES else "live",
            "allocation_day": d.get("allocation_day") if d.get("allocation_day") in WEEKDAYS else "Monday",
            "email_style": "rich" if (d.get("email_style") or tenant["config"].get("email_style")) == "rich" else "simple"}


def save_settings(tenant, user, p):
    cur = (tenant["config"].get("delivery") or {})
    new = dict(cur)
    for key, allowed in (("confirmations", ACCEPT_CONFIRMATIONS), ("outreach_modes", OUTREACH_MODES)):
        if isinstance(p.get(key), dict):
            new[key] = {k: str(v).strip()[:120] for k, v in p[key].items() if k in allowed and str(v).strip()}
    if p.get("allocation_mode") in ALLOCATION_MODES:
        new["allocation_mode"] = p["allocation_mode"]
    if p.get("allocation_day") in WEEKDAYS:
        new["allocation_day"] = p["allocation_day"]
    if p.get("email_style") in ("rich", "simple"):
        new["email_style"] = p["email_style"]
    cfg = dict(tenant["config"], delivery=new)
    db.save_tenant_config(tenant["id"], cfg)
    tenant["config"] = cfg
    db.audit(tenant["id"], user, "delivery_settings_saved", None, None, {k: new.get(k) for k in ("allocation_mode", "allocation_day", "email_style")})
    return settings(tenant)


def next_meeting(tenant):
    day = WEEKDAYS.index(settings(tenant)["allocation_day"])
    t = time.localtime()
    ahead = (day - t.tm_wday) % 7
    return time.strftime("%a %d %b %Y", time.localtime(time.time() + ahead * DAY))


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
                     "link_status": s.get("link_status") or "not_checked",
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
                     "link_status": s.get("link_status") or "not_checked",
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

def release(tenant, user, brief_id, rm_user_id=None, edits=None, via="live"):
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Brief not found")
    if b["status"] not in ("draft", "approved", "parked", "withheld"):
        raise ValueError("Only draft, approved, held-back or parked intelligence can be released")
    rm_user_id = rm_user_id or b.get("rm_user_id")
    if not rm_user_id:
        raise ValueError("Choose the relationship manager who should receive this")
    if not db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (rm_user_id, tid)):
        raise ValueError("That RM is not a member of this workspace")
    patch = {k: v for k, v in (edits or {}).items() if k in ("headline", "what_happened", "why_it_matters", "recommended_action")}
    rm = _user(rm_user_id)
    patch.update(rm_user_id=rm_user_id, rm_email=rm["email"], rm_name=rm["name"], reviewer=user["email"],
                 released_at=time.time(), token=b.get("token") or secrets.token_urlsafe(24), delivered_at=None, allocated_via=via,
                 history=_hist(b, "released", user["email"], "to %s (%s)" % (rm["email"], "weekly allocation meeting" if via == "weekly" else "live allocation")))
    db.update(tid, brief_id, patch, status="released")
    db.audit(tid, user, "brief_released", "brief", brief_id, {"rm": rm["email"]})
    return db.get(tid, brief_id)


MAX_RM_EMAILS = 10


def send_to_rm(tenant, user, brief_id, base_url_value):
    """Email one released brief to its RM now. Up to MAX_RM_EMAILS sends per brief."""
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Brief not found")
    if b["status"] not in ("released", "delivered"):
        raise ValueError("Only released intelligence can be emailed to the RM")
    count = int(b.get("email_count") or 0)
    if count >= MAX_RM_EMAILS:
        raise ValueError("This brief has already been emailed %d times" % MAX_RM_EMAILS)
    if not smtp_configured(tenant):
        raise ValueError("Email sending is not set up")
    rm = _user(b["rm_user_id"])
    body = render_newsletter(tenant, rm, [b], base_url_value.rstrip("/"), style=settings(tenant)["email_style"])
    subject = "New validated intelligence: %s" % ((tenant.get("config") or {}).get("email_brand") or "EvolvWorks AIGTM")
    send_mail(tenant, rm["email"], subject, body, "Open this email in an HTML-capable client, or visit %s/#/inbox" % base_url_value.rstrip("/"))
    now = time.time()
    db.update(tid, brief_id, {"email_count": count + 1, "last_emailed_at": now, "delivered_at": now,
                              "history": _hist(b, "emailed", user["email"], rm["email"] + " (%d of %d)" % (count + 1, MAX_RM_EMAILS))},
              status="delivered")
    db.audit(tid, user, "brief_emailed_rm", "brief", brief_id, {"rm": rm["email"], "count": count + 1})
    return db.get(tid, brief_id)


def approve_for_allocation(tenant, user, brief_id, edits=None):
    """Weekly-review mode: stage 1 (EvolvWorks QC) passes the brief, but the RM is chosen later in the allocation meeting."""
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Brief not found")
    if b["status"] not in ("draft", "withheld"):
        raise ValueError("Only intelligence awaiting review can be approved")
    patch = {k: v for k, v in (edits or {}).items() if k in ("headline", "what_happened", "why_it_matters", "recommended_action")}
    patch.update(approved_by=user["email"], approved_at=time.time(), history=_hist(b, "approved for allocation", user["email"], "QC passed; RM to be allocated"))
    db.update(tid, brief_id, patch, status="approved")
    db.audit(tid, user, "brief_approved", "brief", brief_id, {})
    return db.get(tid, brief_id)


def allocate(tenant, user, items, mode="weekly", attendees="", note="", held_on=None):
    """Allocate approved intelligence to RMs (weekly review meeting, or a live sales meeting) and record the session."""
    if not items:
        raise ValueError("Choose at least one item and an RM for it")
    done, errors = [], []
    for it in items:
        try:
            b = release(tenant, user, it.get("brief_id"), it.get("rm_user_id"), via="weekly" if mode == "weekly" else "meeting")
            done.append({"brief_id": b["id"], "account_name": b.get("account_name"), "headline": b.get("headline"), "rm": b.get("rm_name") or b.get("rm_email")})
        except ValueError as e:
            errors.append({"brief_id": it.get("brief_id"), "error": str(e)})
    if done:
        rec, _ = db.put(tenant["id"], "allocation_session", {"mode": mode, "held_on": held_on or time.strftime("%Y-%m-%d"), "attendees": (attendees or "")[:300],
                                                             "note": (note or "")[:1000], "by": user["email"], "items": done}, status="done")
        db.audit(tenant["id"], user, "allocation_session", "allocation_session", rec["id"], {"mode": mode, "items": len(done)})
    return {"allocated": done, "errors": errors}


def reassign(tenant, user, brief_id, rm_user_id):
    """Move released intelligence to another RM (before or after they respond). The response links stay the same."""
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Brief not found")
    if not b.get("released_at"):
        raise ValueError("Release it first (Human approval or RM allocation)")
    if not db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (rm_user_id or "", tid)):
        raise ValueError("That RM is not a member of this workspace")
    rm = _user(rm_user_id)
    db.update(tid, brief_id, {"rm_user_id": rm_user_id, "rm_email": rm["email"], "rm_name": rm["name"],
                              "history": _hist(b, "reassigned", user["email"], "from %s to %s" % (b.get("rm_name") or b.get("rm_email"), rm["name"] or rm["email"]))})
    if b.get("account_id"):
        db.update(tid, b["account_id"], {"rm_user_id": rm_user_id})
    db.audit(tid, user, "brief_reassigned", "brief", brief_id, {"rm": rm["email"]})
    return db.get(tid, brief_id)


# ------------------------------------------------------------------ RM response (comes back to the central system)

def respond(tenant, brief, action, by, via="app", reason=None, note="", park_until=None, confirmation=None, outreach=None):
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
    if action == "actioned":
        labels = settings(tenant)
        confirmation = confirmation or ("note" if note else None)
        if confirmation not in ACCEPT_CONFIRMATIONS:
            raise ValueError("Choose what you have done or will do (already contacted, already tracking, follow-up list, or note)")
        if confirmation == "note" and not (note or "").strip():
            raise ValueError("Add a short note, or pick one of the other options")
        if outreach not in OUTREACH_MODES:
            raise ValueError("Choose who does the outreach: EvolvWorks or you")
        resp.update(confirmation=confirmation, confirmation_label=labels["confirmations"][confirmation],
                    outreach=outreach, outreach_label=labels["outreach_modes"][outreach])
    detail = REJECT_REASONS.get(reason, "") if action == "rejected" else (
        "%s; %s" % (resp["confirmation_label"], resp["outreach_label"]) if action == "actioned" else "")
    patch.update(response=resp, history=_hist(brief, ACTIONS[action].lower(), by,
                                              (detail + (": " if detail and note else "") + (note or "")).strip()))
    status = action
    # Not accepted (on hold or rejected) by the RM: send it back to Review & release for EvolvWorks to decide again.
    # The RM's answer stays on the record. Handover emails follow their own flow and are not sent back.
    if action in ("parked", "rejected") and not brief.get("handover_id"):
        status = "draft"
        patch.update(released_at=None, reviewer=None, delivered_at=None,
                     history=_hist(dict(brief, history=patch["history"]), "back to review", by,
                                   "RM %s; returned to Review & release" % ACTIONS[action].lower()))
    db.update(tid, brief["id"], patch, status=status)
    actor = {"email": by}
    # Handover emails: the RM's answer is the sales decision on that lead.
    if brief.get("handover_id"):
        decision = {"actioned": "accepted", "parked": "needs_qualification", "rejected": "rejected"}[action]
        label = "%s via %s%s" % (ACTIONS[action], via, (": " + note) if note else "")
        E.decide_handover(tenant, actor, brief["handover_id"], decision, label)
        if action == "actioned":
            start_outreach(tenant, db.get(tid, brief["id"]), resp, actor)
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
    if action == "actioned":
        start_outreach(tenant, db.get(tid, brief["id"]), resp, actor)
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


def live_view(tenant, briefs):
    """Show each brief with the account's current country and verified contacts (best first: decision role, then LinkedIn)."""
    tid = tenant["id"]
    accounts = {a["id"]: a for a in db.find(tid, "account", limit=5000)}
    order = {"economic_buyer": 0, "decision_owner": 1, "influencer": 2, "approver": 3, "gatekeeper": 4}
    for b in briefs:
        a = accounts.get(b.get("account_id")) or {}
        if a.get("country"):
            b["country"] = a["country"]
        cs = [c for c in db.find(tid, "contact", account_id=b.get("account_id")) if c.get("verified")]
        if cs:
            cs.sort(key=lambda c: (order.get(c.get("role"), 9), 0 if c.get("profile_url") else 1))
            b["contacts"] = [{"name": c["name"], "title": c.get("title"), "role": c.get("role"), "email": c.get("email"), "profile_url": c.get("profile_url"),
                              "source_url": c.get("source_url"), "contact_id": c["id"]} for c in cs[:3]]
        # Show each source's current verification and link status (the brief keeps a snapshot from when it was made).
        for src in b.get("sources") or []:
            cur = db.get(tid, src["signal_id"], "signal") if src.get("signal_id") else None
            if cur:
                src.update(verified=bool(cur.get("verified_by_human")), verified_by=cur.get("verified_by"),
                           verification_note=cur.get("verification_note"), link_status=cur.get("link_status") or "not_checked")
        sc = a.get("score") or {}
        b["score"], b["tier"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier"))
    return briefs


def _primary_contact(brief):
    cs = brief.get("contacts") or []
    return cs[0] if cs else None


def start_outreach(tenant, brief, resp, actor):
    """Accepting starts the outreach workflow. EvolvWorks-assisted outreach gets a sequence in the
    Outreach queue; RM-led outreach is recorded so the tracker shows who is acting."""
    tid = tenant["id"]
    c = _primary_contact(brief)
    seq_id = None
    if c and c.get("contact_id"):
        seqs = [q for q in db.find(tid, "sequence", parent_id=c["contact_id"])]
        if not seqs and resp["outreach"] == "evolvworks":
            try:
                seq_id = E.draft_sequence(tid, c["contact_id"], brief.get("opportunity_id"), actor)["sequence_id"]
            except Exception:
                seq_id = None
        elif seqs:
            seq_id = seqs[0]["id"]
        if seq_id:
            db.update(tid, seq_id, {"outreach_mode": resp["outreach"], "requested_by": resp["by"], "requested_at": resp["at"],
                                    "execution_status": "EvolvWorks to execute" if resp["outreach"] == "evolvworks" else "RM handling",
                                    "brief_id": brief["id"]})
        lead = E.ensure_lead(tenant, c["contact_id"], user=actor)
        db.update(tid, lead["id"], {"outreach_status": "EvolvWorks outreach requested" if resp["outreach"] == "evolvworks" else "RM doing outreach",
                                    "rm_response": dict(resp, label=ACTIONS["actioned"]), "last_engagement_at": time.time()},
                  status="Engaged" if resp.get("confirmation") == "contacted" and lead["status"] == "New" else None)
        E.log_activity(tenant, actor, lead["id"], "rm_outreach", "%s · %s" % (resp["confirmation_label"], resp["outreach_label"]))
    db.update(tid, brief["id"], {"outreach": {"mode": resp["outreach"], "label": resp["outreach_label"], "sequence_id": seq_id,
                                              "status": "requested" if resp["outreach"] == "evolvworks" else "rm_handling", "at": resp["at"]}})


# B2B email rules (UK PECR, Singapore Spam Control Act, US CAN-SPAM): every outreach email offers a simple opt-out.
OPT_OUT = "\n\nIf you would rather not hear from us, just reply \"no thanks\" and we will not contact you again."


def email_template(tenant, brief):
    """A ready-to-use first email for the RM: from the approved outreach sequence if one exists, otherwise composed from the brief."""
    c = _primary_contact(brief) or {}
    client = (tenant["config"].get("company") or {}).get("name") or tenant["name"]
    if c.get("contact_id"):
        for q in db.find(tenant["id"], "sequence", parent_id=c["contact_id"]):
            for st in q["steps"]:
                if st["channel"] == "email" and st.get("body"):
                    return {"to_name": c.get("name"), "to_title": c.get("title"), "linkedin": c.get("profile_url"), "email": c.get("email"),
                            "subject": st.get("subject") or brief["headline"][:80], "body": st["body"] + OPT_OUT, "from_sequence": q["id"]}
    first = (c.get("name") or "there").split()[0] if c.get("name") else "there"
    src = (brief.get("sources") or [{}])[0]
    when = time.strftime("%d %b %Y", time.gmtime(src["date"])) if src.get("date") else ""
    body = ("Dear %s,\n\nI noted %s%s.\n\n%s\n\n%s supports Singapore-based investors with India custody, clearing and fund services. "
            "Would a short conversation, or a one-page note on how others have handled this, be useful?\n\nKind regards,\n[Your name]\n%s"
            % (first, (brief.get("what_happened") or "").rstrip(".").replace("\n", " ")[:400], (" (%s, %s)" % (src.get("publisher") or "", when)) if src.get("publisher") else "",
               brief.get("why_it_matters") or "", client, client))
    topic = (brief.get("headline") or "").split(": ", 1)[-1]
    topic = topic if len(topic) <= 70 else topic[:67].rsplit(" ", 1)[0] + "…"
    subject = "%s: %s" % (brief.get("account_name"), topic) if topic else "%s and India %s" % (brief.get("account_name"), (brief.get("offer") or "custody").lower())
    return {"to_name": c.get("name"), "to_title": c.get("title"), "linkedin": c.get("profile_url"), "email": c.get("email"),
            "subject": subject, "body": body + OPT_OUT, "from_sequence": None}


def check_links(tenant, brief_id, user):
    """EvolvWorks QC: open every source link and record whether it works."""
    import urllib.request
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    srcs = b.get("sources") or []
    broken = 0
    for s in srcs:
        status = None
        try:
            req = urllib.request.Request(s["url"], headers={"User-Agent": "Mozilla/5.0 (compatible; AIGTM-LinkCheck/1.0)"})
            with urllib.request.urlopen(req, timeout=15) as r:
                status = r.status
        except Exception as e:
            status = getattr(e, "code", None) or 0
        s["link_status"] = "ok" if status and status < 400 else ("blocked (opens in a browser)" if status in (401, 403, 429, 999) else "broken")
        s["link_code"] = status
        broken += s["link_status"] == "broken"
    db.update(tid, brief_id, {"sources": srcs, "links_checked_at": time.time(), "links_checked_by": user["email"], "links_broken": broken,
                              "history": _hist(b, "links checked", user["email"], "%d of %d working" % (len(srcs) - broken, len(srcs)))})
    db.audit(tid, user, "links_checked", "brief", brief_id, {"broken": broken})
    return db.get(tid, brief_id)


def withhold(tenant, user, brief_id, note):
    """Internal decision not to push this opportunity to the RM (kept for the record)."""
    b = db.get(tenant["id"], brief_id, "brief")
    if b["status"] not in ("draft",):
        raise ValueError("Only intelligence awaiting review can be held back")
    db.update(tenant["id"], brief_id, {"withheld_note": note, "history": _hist(b, "not pushed to RM", user["email"], note)}, status="withheld")
    db.audit(tenant["id"], user, "brief_withheld", "brief", brief_id, {"note": note})


SEND_BACK_STATUSES = ("released", "parked", "rejected")


def return_to_review(tenant, user, brief_id, note=""):
    """Move a brief back to Review & release so it can be validated and released again.
    Released briefs: only before the RM has been emailed (delivered_at is set when the email goes out).
    On-hold and rejected briefs: always allowed, the RM's answer stays on the record."""
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Brief not found")
    if b["status"] not in SEND_BACK_STATUSES:
        raise ValueError("Only released, on-hold or rejected intelligence can go back to review")
    if b.get("handover_id"):
        raise ValueError("Handover cards are not intelligence briefs and cannot go back to review")
    if b["status"] == "released" and b.get("delivered_at"):
        raise ValueError("This brief has already been emailed to the RM and cannot go back to review")
    label = {"released": "returned from release", "parked": "RM put on hold; returned to review",
             "rejected": "RM rejected; returned to review"}[b["status"]]
    db.update(tid, brief_id, {"released_at": None, "reviewer": None, "delivered_at": None,
                              "history": _hist(b, "returned to review", user["email"], note or label)}, status="draft")
    db.audit(tid, user, "brief_returned_to_review", "brief", brief_id, {"note": note})
    return db.get(tid, brief_id)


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


def rm_email_sent(tenant, user, brief_id, to_name="", note=""):
    """The RM records that they sent the outreach email themselves (from their own mailbox)."""
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Not found")
    entry = {"at": time.time(), "by": user["email"], "to": (to_name or "")[:120], "note": (note or "")[:500]}
    db.update(tid, brief_id, {"rm_emails": list(b.get("rm_emails") or []) + [entry],
                              "history": _hist(b, "RM sent email", user["email"], ("to " + to_name if to_name else "") + ((": " + note) if note else ""))})
    for c in (b.get("contacts") or [])[:1]:
        lead = db.find_by_dedup(tid, "lead", c.get("contact_id") or "")
        if lead:
            E.log_activity(tenant, user, lead["id"], "email", "RM sent the outreach email%s" % ((": " + note) if note else ""))
            db.update(tid, lead["id"], {"last_engagement_at": time.time(), "engagement": "RM emailed"})
    db.audit(tid, user, "rm_email_sent", "brief", brief_id, {"to": to_name, "note": note})
    return db.get(tid, brief_id)


def rm_instruction(tenant, user, brief_id, text):
    """An instruction from the RM to the EvolvWorks team (e.g. 'hold until after Q1', 'add the CFO')."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Write the instruction")
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    if not b:
        raise ValueError("Not found")
    entry = {"at": time.time(), "by": user["email"], "text": text[:1000], "done": False}
    db.update(tid, brief_id, {"instructions": list(b.get("instructions") or []) + [entry],
                              "history": _hist(b, "RM instruction", user["email"], text[:300])})
    db.audit(tid, user, "rm_instruction", "brief", brief_id, {"text": text[:300]})
    return db.get(tid, brief_id)


def instruction_done(tenant, user, brief_id, idx):
    tid = tenant["id"]
    b = db.get(tid, brief_id, "brief")
    ins = list((b or {}).get("instructions") or [])
    if not b or not (0 <= idx < len(ins)):
        raise ValueError("Not found")
    ins[idx] = dict(ins[idx], done=True, done_by=user["email"], done_at=time.time())
    db.update(tid, brief_id, {"instructions": ins, "history": _hist(b, "instruction completed", user["email"], ins[idx]["text"][:200])})
    db.audit(tid, user, "instruction_done", "brief", brief_id, {"text": ins[idx]["text"][:200]})
    return db.get(tid, brief_id)


EVOLV_ACTIONS = {
    "verify_signal": "Verified a buying signal", "verify_contact": "Verified a decision maker", "brief_released": "Released intelligence to an RM",
    "brief_approved": "Approved intelligence (QC)", "approve_message": "Approved an outreach message", "handover_approved": "Approved a handover card",
    "handover_verified": "Verified a handover", "links_checked": "Checked source links", "brief_withheld": "Held intelligence back",
    "allocation_session": "Ran an allocation meeting", "newsletter_sent": "Emailed intelligence to an RM", "newsletter_prepared": "Prepared the RM newsletter",
    "newsletter_exported": "Prepared the RM email", "preview_shared": "Shared an email preview", "instruction_done": "Completed an RM instruction",
    "edit": "Edited a record", "scan": "Ran a signal scan", "manual_signal": "Added a researched signal",
}
RM_ACTIONS = {"rm_actioned": "Accepted", "rm_parked": "Put on hold", "rm_rejected": "Rejected", "rm_email_sent": "Sent the outreach email",
              "rm_instruction": "Gave an instruction"}


RM_EVENTS = {"opened", "accepted", "on hold", "rejected"}
EVENT_LABELS = {"opened": "RM opened the opportunity", "accepted": "RM accepted", "on hold": "RM put it on hold", "rejected": "RM rejected",
                "released": "Released to RM", "reassigned": "Reassigned to another RM", "approved for allocation": "Approved (QC) for allocation", "not pushed to RM": "Held back (not pushed)",
                "prepared": "Opportunity prepared", "emailed": "Emailed to RM", "newsletter prepared": "Added to the RM newsletter",
                "resurfaced": "Back from hold", "instruction completed": "Completed RM instruction", "links checked": "Checked source links",
                "RM sent email": "RM sent the outreach email", "emailed": "Email sent to RM", "RM instruction": "RM gave an instruction"}


def director_overview(tenant, country=None):
    """One view for a director: EvolvWorks effort, what each RM received and did, and every opportunity's journey."""
    tid = tenant["id"]
    ids = E.account_ids_for(tid, country)
    briefs = [b for b in db.find(tid, "brief", limit=5000) if E.in_market(b, ids)]
    accounts = {a["id"]: a for a in db.find(tid, "account", limit=5000)}
    members = db.query("SELECT u.id, u.email, u.name, m.role FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.tenant_id=?", (tid,))
    rm_emails = {m["email"] for m in members if m["role"] == "sales"} | {b.get("rm_email") for b in briefs if b.get("rm_email")}
    sent = [b for b in briefs if b.get("released_at")]
    resp = lambda b: b.get("response") or {}
    signals = [x for x in db.find(tid, "signal", limit=5000) if E.in_market(x, ids)]
    contacts = [x for x in db.find(tid, "contact", limit=5000) if E.in_market(x, ids)]
    evolv = {
        "signals_verified": sum(1 for x in signals if x.get("verified_by_human")),
        "contacts_verified": sum(1 for x in contacts if x.get("verified")),
        "briefs_prepared": len(briefs),
        "links_checked": sum(1 for b in briefs if b.get("links_checked_at")),
        "awaiting_review": sum(1 for b in briefs if b["status"] == "draft"),
        "awaiting_allocation": sum(1 for b in briefs if b["status"] == "approved"),
        "held_back": sum(1 for b in briefs if b["status"] == "withheld"),
        "sent_to_rms": len(sent),
        "outreach_requested": sum(1 for b in briefs if resp(b).get("outreach") == "evolvworks"),
        "instructions_open": sum(1 for b in briefs for i in (b.get("instructions") or []) if not i.get("done")),
        "instructions_done": sum(1 for b in briefs for i in (b.get("instructions") or []) if i.get("done")),
    }
    dsp = db.find(tid, "dispatch", limit=1000)
    evolv.update(emails_sent=sum(1 for d in dsp if d.get("sent_at")), emails_confirmed=sum(1 for d in dsp if d["status"] == "confirmed"),
                 emails_not_received=sum(1 for d in dsp if d["status"] == "not_received"), emails_opened=sum(1 for d in dsp if d.get("opened_at")))
    kotak = {
        "received": len(sent), "opened": sum(1 for b in sent if b.get("opened_at")),
        "accepted": sum(1 for b in sent if b["status"] == "actioned"), "on_hold": sum(1 for b in sent if b["status"] == "parked"),
        "rejected": sum(1 for b in sent if b["status"] == "rejected"),
        "waiting": sum(1 for b in sent if b["status"] in ("released", "delivered")),
        "emails_sent_by_rm": sum(len(b.get("rm_emails") or []) for b in sent),
        "doing_own_outreach": sum(1 for b in briefs if resp(b).get("outreach") == "self"),
        "instructions_given": sum(len(b.get("instructions") or []) for b in briefs),
    }
    rms = {}
    for b in sent:
        r = rms.setdefault(b.get("rm_email") or "?", {"rm": b.get("rm_name") or b.get("rm_email"), "email": b.get("rm_email"), "received": 0, "opened": 0,
                                                      "accepted": 0, "on_hold": 0, "rejected": 0, "waiting": 0, "emails_sent": 0, "instructions": 0,
                                                      "outreach_evolvworks": 0, "outreach_self": 0, "last_activity": 0})
        r["received"] += 1
        r["opened"] += 1 if b.get("opened_at") else 0
        r[{"actioned": "accepted", "parked": "on_hold", "rejected": "rejected"}.get(b["status"], "waiting")] += 1
        r["emails_sent"] += len(b.get("rm_emails") or [])
        r["instructions"] += len(b.get("instructions") or [])
        if resp(b).get("outreach"):
            r["outreach_" + resp(b)["outreach"]] += 1
        r["last_activity"] = max([r["last_activity"], resp(b).get("at") or 0, b.get("opened_at") or 0]
                                 + [e["at"] for e in (b.get("rm_emails") or [])] + [i["at"] for i in (b.get("instructions") or [])])
    for r in rms.values():
        r["response_rate"] = round(100.0 * (r["accepted"] + r["on_hold"] + r["rejected"]) / r["received"]) if r["received"] else 0
    journeys = []
    for b in sorted(briefs, key=lambda x: -((accounts.get(x.get("account_id")) or {}).get("score") or {}).get("total", 0)):
        sc = (accounts.get(b.get("account_id")) or {}).get("score") or {}
        r = resp(b)
        steps = [
            ("Found & verified", True, b.get("created_at")),
            ("Links checked", bool(b.get("links_checked_at")), b.get("links_checked_at")),
            ("Approved", b["status"] not in ("draft", "withheld"), b.get("approved_at") or b.get("released_at")),
            ("Sent to RM", bool(b.get("released_at")), b.get("released_at")),
            ("Opened", bool(b.get("opened_at")), b.get("opened_at")),
            ("RM decision", bool(r), r.get("at")),
            ("Action taken", bool(b.get("rm_emails") or b.get("outreach")), (b.get("rm_emails") or [{}])[-1].get("at") or (b.get("outreach") or {}).get("at")),
        ]
        journeys.append({"id": b["id"], "account_id": b.get("account_id"), "account_name": b.get("account_name"), "headline": b.get("headline"),
                         "score": sc.get("total", b.get("score")), "tier": sc.get("tier", b.get("tier")), "status": b["status"],
                         "rm": b.get("rm_name") or b.get("rm_email"), "rm_user_id": b.get("rm_user_id"), "released": bool(b.get("released_at")),
                         "reviewer": b.get("reviewer") or b.get("approved_by"),
                         "steps": [{"label": l, "done": d, "at": a} for l, d, a in steps],
                         "decision": ({"label": ACTIONS.get(r.get("action")), "detail": r.get("confirmation_label") or r.get("reason_label") or "",
                                       "outreach": r.get("outreach_label"), "note": r.get("note"), "by": r.get("by"), "via": r.get("via"), "at": r.get("at")} if r else None),
                         "rm_emails": b.get("rm_emails") or [], "instructions": b.get("instructions") or [],
                         "withheld_note": b.get("withheld_note"), "allocated_via": b.get("allocated_via")})
    # Activity feed: brief history (both sides) + EvolvWorks audit actions, newest first
    feed = []
    for b in briefs:
        for h in b.get("history") or []:
            ev = h["event"]
            side = "rm" if (ev.startswith("RM") or ev in RM_EVENTS) else ("system" if h.get("by") == "system" else "evolvworks")
            feed.append({"at": h["at"], "side": side, "who": h.get("by"), "what": EVENT_LABELS.get(ev, ev[:1].upper() + ev[1:]), "note": h.get("note", ""),
                         "account": b.get("account_name"), "brief_id": b["id"]})
    seen = {(round(f["at"]), f["what"]) for f in feed}
    for a in db.query("SELECT user_email, action, kind, detail, at FROM audit WHERE tenant_id=? ORDER BY at DESC LIMIT 400", (tid,)):
        if a["action"] in EVOLV_ACTIONS and a["action"] not in ("brief_released", "brief_approved") and (round(a["at"]), a["action"]) not in seen:
            feed.append({"at": a["at"], "side": "evolvworks", "who": a["user_email"], "what": EVOLV_ACTIONS[a["action"]], "note": "", "account": "", "brief_id": None})
    feed.sort(key=lambda f: -f["at"])
    return {"evolvworks": evolv, "kotak": kotak, "rms": sorted(rms.values(), key=lambda r: -r["received"]), "journeys": journeys, "feed": feed[:150],
            "client": (tenant["config"].get("company") or {}).get("name") or tenant["name"]}


# ------------------------------------------------------------------ email newsletter

EMAIL_PRESETS = {
    "gmail": {"label": "Gmail / Google Workspace (app password)", "host": "smtp.gmail.com", "port": 587},
    "outlook": {"label": "Microsoft 365 / Outlook", "host": "smtp.office365.com", "port": 587},
    "sendgrid": {"label": "SendGrid", "host": "smtp.sendgrid.net", "port": 587, "user": "apikey"},
    "brevo": {"label": "Brevo", "host": "smtp-relay.brevo.com", "port": 587},
    "custom": {"label": "Other SMTP server", "host": "", "port": 587},
}


def _env_smtp():
    if os.environ.get("SMTP_HOST") and os.environ.get("MAIL_FROM"):
        return {"source": "server", "host": os.environ["SMTP_HOST"], "port": int(os.environ.get("SMTP_PORT", "587")),
                "user": os.environ.get("SMTP_USER", ""), "password": os.environ.get("SMTP_PASS", ""), "from": os.environ["MAIL_FROM"],
                "from_name": os.environ.get("MAIL_FROM_NAME", "EvolvWorks Intelligence"), "starttls": os.environ.get("SMTP_STARTTLS", "1") == "1"}
    return None


def smtp_settings(tenant=None):
    """Server environment first; otherwise the workspace's own email settings (entered by an admin in the app)."""
    env = _env_smtp()
    if env:
        return env
    if tenant:
        r = db.find_by_dedup(tenant["id"], "email_settings", "smtp")
        if r and r.get("host") and r.get("from") and r.get("enabled", True):
            return dict(r, source="workspace")
    return None


def smtp_configured(tenant=None):
    return bool(smtp_settings(tenant))


def email_settings_public(tenant):
    r = db.find_by_dedup(tenant["id"], "email_settings", "smtp") or {}
    env = _env_smtp()
    return {"configured": smtp_configured(tenant), "source": "server" if env else ("workspace" if smtp_configured(tenant) else None),
            "provider": r.get("provider", "gmail"), "host": r.get("host", ""), "port": r.get("port", 587), "user": r.get("user", ""),
            "from": r.get("from", ""), "from_name": r.get("from_name", "EvolvWorks Intelligence"), "starttls": r.get("starttls", True),
            "has_password": bool(r.get("password")), "last_test": r.get("last_test"), "presets": EMAIL_PRESETS,
            "server_from": env["from"] if env else None}


def save_email_settings(tenant, user, p):
    tid = tenant["id"]
    cur = db.find_by_dedup(tid, "email_settings", "smtp")
    host, frm = str(p.get("host") or "").strip(), str(p.get("from") or "").strip()
    if not host or "@" not in frm:
        raise ValueError("Enter the SMTP server and a valid 'from' email address")
    try:
        port = int(p.get("port") or 587)
    except (TypeError, ValueError):
        raise ValueError("Port must be a number (usually 587 or 465)")
    data = {"provider": p.get("provider") if p.get("provider") in EMAIL_PRESETS else "custom", "host": host, "port": port,
            "user": str(p.get("user") or "").strip(), "from": frm, "from_name": str(p.get("from_name") or "EvolvWorks Intelligence").strip()[:80],
            "starttls": bool(p.get("starttls", True)), "enabled": True,
            # A blank password keeps the saved one, so the secret never has to travel back to the browser.
            "password": p.get("password") or (cur or {}).get("password", ""), "updated_by": user["email"], "updated_at": time.time()}
    if cur:
        data["last_test"] = None
        db.update(tid, cur["id"], data)
    else:
        db.put(tid, "email_settings", data, dedup_key="smtp", status="active")
    db.audit(tid, user, "email_settings_saved", "email_settings", None, {"host": host, "from": frm, "user": data["user"]})
    return email_settings_public(tenant)


def clear_email_settings(tenant, user):
    cur = db.find_by_dedup(tenant["id"], "email_settings", "smtp")
    if cur:
        db.delete(tenant["id"], cur["id"])
    db.audit(tenant["id"], user, "email_settings_removed")


def send_mail(tenant, to, subject, html_body, text=None):
    """Send one email with the active settings. Raises on failure with a readable message."""
    cfg = smtp_settings(tenant)
    if not cfg:
        raise RuntimeError("Email sending is not set up")
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["To"] = subject, to
    msg["From"] = "%s <%s>" % (cfg.get("from_name") or "EvolvWorks Intelligence", cfg["from"])
    msg.attach(MIMEText(text or "Open this email in an HTML-capable email client.", "plain"))
    msg.attach(MIMEText(html_body, "html"))
    port = int(cfg.get("port") or 587)
    cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
    try:
        with cls(cfg["host"], port, timeout=20) as s:
            if port != 465 and cfg.get("starttls", True):
                s.starttls()
            if cfg.get("user"):
                s.login(cfg["user"], cfg.get("password", ""))
            s.sendmail(cfg["from"], [to], msg.as_string())
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("The email server rejected the username or password (for Gmail, use an app password, not your normal password)")
    except (OSError, smtplib.SMTPException) as e:
        raise RuntimeError("Could not send: %s" % str(e)[:180])


def test_email(tenant, user, to):
    to = (to or user["email"]).strip()
    rec = db.find_by_dedup(tenant["id"], "email_settings", "smtp")
    body = ('<div style="font-family:Arial,sans-serif;max-width:520px"><div style="height:4px;background:linear-gradient(100deg,#a63bd8,#4b3fe6)"></div>'
            '<h2 style="color:#1a1630">Email sending works</h2><p>This test came from the %s workspace of EvolvWorks AI GTM. '
            'RM intelligence emails and handover emails will be sent this way.</p></div>') % _e(tenant["name"])
    try:
        send_mail(tenant, to, "EvolvWorks AI GTM: test email", body, "Email sending works.")
        result = {"ok": True, "to": to, "at": time.time()}
    except RuntimeError as e:
        result = {"ok": False, "to": to, "at": time.time(), "error": str(e)}
    if rec:
        db.update(tenant["id"], rec["id"], {"last_test": result})
    db.audit(tenant["id"], user, "email_test", None, None, result)
    return result


def _e(s):
    return html.escape(str(s or ""))


def _fmt_day(ts):
    return time.strftime("%d %b %Y", time.gmtime(ts)) if ts else ""


def _plain_newsletter(tenant, rm, briefs, base_url, live_buttons=True):
    """Short plain email, written like a letter: greeting, one line per opportunity, one way to respond."""
    client = (tenant["config"].get("company") or {}).get("name") or tenant["name"]
    first = ((rm.get("name") or rm.get("email") or "there").split() or ["there"])[0]
    items = []
    for i, b in enumerate(briefs, 1):
        link = ("%s/r/%s" % (base_url, b["token"])) if (live_buttons and b.get("token")) else base_url + "/#/inbox"
        contact = _primary_contact(b) or {}
        rows = [
            '<p style="margin:0 0 4px"><b>%d. %s</b></p>' % (i, _e(b.get("headline") or "")),
            '<p style="margin:0 0 4px">Company: %s</p>' % _e(b.get("account_name") or ""),
        ]
        if contact.get("name"):
            rows.append('<p style="margin:0 0 4px">Contact: %s%s</p>' % (_e(contact.get("name")), (", " + _e(contact.get("title"))) if contact.get("title") else ""))
        if b.get("why_it_matters"):
            rows.append('<p style="margin:0 0 4px">Why it matters: %s</p>' % _e(b["why_it_matters"]))
        if b.get("recommended_action"):
            rows.append('<p style="margin:0 0 4px">Suggested next step: %s</p>' % _e(b["recommended_action"]))
        if b.get("source_url"):
            rows.append('<p style="margin:0 0 4px">Source: <a href="%s">%s</a></p>' % (_e(b["source_url"]), _e(b.get("publisher") or "source")))
        rows.append('<p style="margin:0 0 16px">Respond here: <a href="%s">%s</a></p>' % (link, link))
        items.append("".join(rows))
    pixel = "".join('<img src="%s/r/%s/o.gif" width="1" height="1" alt="" style="display:none">' % (base_url, b["token"]) for b in briefs if live_buttons and b.get("token"))
    n = len(briefs)
    body = ('<p>Dear %s,</p>'
            '<p>We have %d opportunit%s for you from %s. Please review and reply with Accept, Hold or Reject for each.</p>'
            '%s'
            '<p>Kind regards,<br>%s</p>%s') % (_e(first), n, "y" if n == 1 else "ies", _e(client), "".join(items), _e(client), pixel)
    return ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Opportunities</title></head>'
            '<body style="margin:0;padding:16px;font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.5;color:#222;background:#fff">'
            '<div style="max-width:600px">%s</div></body></html>') % body


def render_newsletter(tenant, rm, briefs, base_url, style="rich", live_buttons=True, view_url=None):
    """The RM's intelligence email. style: 'rich' (visual) or 'simple' (plain business).
    live_buttons=False points the action buttons at the RM inbox (for shareable previews)."""
    if style == "simple":
        return _plain_newsletter(tenant, rm, briefs, base_url, live_buttons=live_buttons)
    rich = style != "simple"
    F = "font-family:Arial,Helvetica,sans-serif;"
    ink, muted, line, accent = "#1a1630", "#5f5a75", "#e6e2f0", "#6236e0"
    client = (tenant["config"].get("company") or {}).get("name") or tenant["name"]

    def button(href, label, fg, bg, bd):
        return ('<a href="%s" style="%sdisplay:inline-block;padding:10px 18px;margin:0 8px 8px 0;border-radius:%s;font-size:14px;font-weight:bold;'
                'text-decoration:none;color:%s;background:%s;border:1px solid %s">%s</a>' % (href, F, "8px" if rich else "4px", fg, bg, bd, label))

    cards = []
    for i, b in enumerate(briefs, 1):
        link = ("%s/r/%s" % (base_url, b["token"])) if (live_buttons and b.get("token")) else base_url + "/#/inbox"
        tpl = email_template(tenant, b)
        c = _primary_contact(b) or {}
        people = "".join(
            '<tr><td style="%spadding:4px 0;font-size:13px;color:%s"><b>%s</b>, %s%s%s</td></tr>' % (
                F, ink, _e(p["name"]), _e(p.get("title")),
                (' &nbsp;<a href="%s" style="color:%s">LinkedIn profile</a>' % (_e(p["profile_url"]), accent)) if p.get("profile_url") else "",
                (' &nbsp;<a href="mailto:%s" style="color:%s">%s</a>' % (_e(p["email"]), accent, _e(p["email"]))) if p.get("email") else "")
            for p in (b.get("contacts") or [])) or '<tr><td style="%sfont-size:13px;color:%s">No verified contact yet</td></tr>' % (F, muted)
        reading = "".join('<li style="margin:3px 0"><a href="%s" style="color:%s">%s</a> <span style="color:%s">(%s, %s)</span></li>'
                          % (_e(x["url"]), accent, _e(x["title"]), muted, _e(x.get("publisher")), _fmt_day(x.get("date"))) for x in b.get("sources") or [])
        mailto = "mailto:%s?subject=%s&body=%s" % (_e(c.get("email") or ""), urllib.parse.quote(tpl["subject"]), urllib.parse.quote(tpl["body"]))
        score = '%s%s' % (_e(b.get("tier") or ""), (" &middot; score %s/100" % b["score"]) if b.get("score") is not None else "")
        head = ('<div style="%sfont-size:12px;font-weight:bold;color:%s;text-transform:uppercase;letter-spacing:.06em">Opportunity %d &middot; %s &middot; %s</div>'
                % (F, accent, i, score, _e(b.get("country") or "Singapore")))
        title = '<div style="%sfont-size:%s;font-weight:bold;color:%s;margin:6px 0 12px;line-height:1.3">%s</div>' % (F, "19px" if rich else "17px", ink, _e(b["headline"]))
        para = lambda label, text: '<p style="%sfont-size:14px;line-height:1.55;color:%s;margin:0 0 10px"><b>%s</b> %s</p>' % (F, ink, label, _e(text))
        tpl_box = ('<div style="%sbackground:%s;border:1px solid %s;border-radius:8px;padding:12px 14px;margin:12px 0">'
                   '<div style="font-size:12px;font-weight:bold;color:%s;text-transform:uppercase;letter-spacing:.05em">Ready-to-use email to %s</div>'
                   '<div style="font-size:13px;color:%s;margin:6px 0"><b>Subject:</b> %s</div>'
                   '<div style="font-size:13px;line-height:1.5;color:%s;white-space:pre-wrap">%s</div>'
                   '<div style="margin-top:8px"><a href="%s" style="color:%s;font-size:13px;font-weight:bold">Open this email in my mail app</a></div></div>'
                   % (F, "#f7f5ff" if rich else "#fafafa", line, muted, _e(tpl.get("to_name") or "the contact"), ink, _e(tpl["subject"]), ink,
                      _e(tpl["body"]), mailto, accent))
        actions = ('<div style="margin-top:14px">%s%s%s</div><div style="%sfont-size:12px;color:%s">Accept lets you choose: EvolvWorks helps with the outreach, or you do it yourself.</div>'
                   % (button(link + "?a=actioned", "&#10003; Accept", "#17663a", "#e3f4ea", "#9fd4b4"),
                      button(link + "?a=parked", "Hold", "#a86400", "#fdf1dc", "#f3d9a6"),
                      button(link + "?a=rejected", "Reject", "#c0352b", "#fbe6e4", "#f1c4bf"), F, muted))
        body = (head + title + para("What happened.", b.get("what_happened")) + para("Why it matters.", b.get("why_it_matters"))
                + para("Suggested next step.", b.get("recommended_action"))
                + '<div style="%sfont-size:12px;font-weight:bold;color:%s;text-transform:uppercase;letter-spacing:.05em;margin-top:6px">Who to contact</div><table cellpadding="0" cellspacing="0">%s</table>' % (F, muted, people)
                + tpl_box
                + '<div style="%sfont-size:12px;font-weight:bold;color:%s;text-transform:uppercase;letter-spacing:.05em">Further reading (verified sources)</div><ul style="%sfont-size:13px;margin:4px 0 0;padding-left:18px">%s</ul>' % (F, muted, F, reading)
                + '<div style="%sfont-size:12px;color:%s;margin-top:6px">How we know this: %s</div>' % (F, muted, _e(b.get("how_we_know")))
                + actions)
        if rich:
            cards.append('<table width="100%%" cellpadding="0" cellspacing="0" style="background:#ffffff;border:1px solid %s;border-radius:12px;margin:0 0 18px"><tr>'
                         '<td style="width:5px;background:linear-gradient(180deg,#a63bd8,#4b3fe6);border-radius:12px 0 0 12px"></td>'
                         '<td style="padding:20px 22px">%s</td></tr></table>' % (line, body))
        else:
            cards.append('<div style="border-top:2px solid %s;padding:18px 0 8px;margin-top:8px">%s</div>' % (ink if i == 1 else line, body))
    pixel = "".join('<img src="%s/r/%s/o.gif" width="1" height="1" alt="" style="display:none">' % (base_url, b["token"]) for b in briefs if live_buttons and b.get("token"))
    n = len(briefs)
    greeting = rm.get("name") or rm.get("email")
    intro = ("%d validated opportunit%s for you. Each was found by the EvolvWorks AI agents and checked by the EvolvWorks team "
             "(sources opened, contacts confirmed) before release. Please choose Accept, Hold or Reject for each." % (n, "y" if n == 1 else "ies"))
    if rich:
        header = ('<div style="height:5px;border-radius:5px;background:linear-gradient(100deg,#a63bd8,#7b3fe0,#4b3fe6,#1b22cc)"></div>'
                  '<table width="100%%" cellpadding="0" cellspacing="0"><tr><td style="padding:20px 4px 6px"><img src="%s/static/evolvworks-logo.png" alt="EvolvWorks" width="170" style="display:block"></td>'
                  '<td style="padding:20px 4px 6px;text-align:right;%sfont-size:12px;color:%s">%s<br>%s market</td></tr></table>'
                  '<div style="%sfont-size:22px;font-weight:bold;color:%s;margin:12px 4px 4px">Opportunity intelligence for %s</div>'
                  '<div style="%sfont-size:14px;line-height:1.5;color:%s;margin:0 4px 18px">%s</div>'
                  % (base_url, F, muted, _e(client), _e(briefs[0].get("country") if briefs else "Singapore"), F, ink, _e(greeting), F, muted, intro))
        wrap = '<div style="background:#f7f6fb;padding:24px 12px"><div style="max-width:660px;margin:0 auto">%s%s%s</div></div>'
    else:
        header = ('<div style="%sfont-size:13px;color:%s;padding:0 0 6px">EvolvWorks &middot; %s &middot; %s</div>'
                  '<div style="%sfont-size:20px;font-weight:bold;color:%s;margin:4px 0">Opportunity intelligence for %s</div>'
                  '<div style="%sfont-size:14px;line-height:1.5;color:%s;margin:0 0 6px">%s</div>'
                  % (F, muted, _e(client), _date_now(), F, ink, _e(greeting), F, muted, intro))
        wrap = '<div style="background:#ffffff;padding:24px 16px"><div style="max-width:640px;margin:0 auto">%s%s%s</div></div>'
    footer = ('<div style="%sfont-size:12px;line-height:1.5;color:#8e89a3;padding:14px 4px">Your responses are recorded in the %s workspace and shown to management in the intelligence tracker. '
              'Confidential: prepared for %s only. Reply to this email if anything looks wrong. '
              '<a href="%s/legal/privacy" style="color:#8e89a3">Privacy</a></div>%s' % (F, _e(tenant["name"]), _e(client), _e(base_url), pixel))
    if view_url:  # tracked link: works even when the email client blocks images (open pixel)
        header = ('<div style="%sfont-size:12px;color:%s;text-align:right;padding:0 4px 8px">Trouble reading this? <a href="%s" style="color:%s">View it in your browser</a></div>'
                  % (F, muted, _e(view_url), accent)) + header
    return '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Opportunity intelligence</title></head><body style="margin:0">' + (wrap % (header, "".join(cards), footer)) + "</body></html>"


def _date_now():
    return time.strftime("%d %b %Y")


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
        body = render_newsletter(tenant, rm, items, base_url.rstrip("/"), style=settings(tenant)["email_style"])
        subject = "%d validated intelligence item%s for you: %s" % (len(items), "" if len(items) == 1 else "s", tenant["name"])
        sent, error = False, None
        if smtp_configured(tenant):
            try:
                send_mail(tenant, rm["email"], subject, body, "Open this email in an HTML-capable client, or visit %s/#/inbox" % base_url)
                sent = True
            except RuntimeError as e:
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


# ------------------------------------------------------------------ RM email log (every email to an RM is a tracked record)

DISPATCH_STATUS = {"prepared": "Prepared, not sent yet", "sent": "Sent", "confirmed": "RM confirmed receipt", "not_received": "Not received: follow up"}


def _dispatch_items(tenant, rm_user_id, country=None):
    ids = E.account_ids_for(tenant["id"], country)
    items = [b for b in db.find(tenant["id"], "brief", limit=2000) if b.get("rm_user_id") == rm_user_id and b.get("token")
             and b["status"] in ("released", "delivered", "parked") and E.in_market(b, ids)]
    live_view(tenant, items)
    accounts = {a["id"]: a for a in db.find(tenant["id"], "account", limit=5000)}
    for b in items:
        sc = (accounts.get(b.get("account_id")) or {}).get("score") or {}
        b["score"], b["tier"] = sc.get("total", b.get("score")), sc.get("tier", b.get("tier"))
    items.sort(key=lambda b: -(b.get("score") or 0))
    return items


def _dev(d, event, by, note=""):
    return list(d.get("events") or []) + [{"at": time.time(), "event": event, "by": by, "note": note}]


def prepare_dispatch(tenant, user, rm_user_id, base_url, country=None, brief_ids=None):
    """Build the RM's email (only their open items) and keep it as a record, so sending and delivery can be tracked."""
    rm = _user(rm_user_id)
    if not rm:
        raise ValueError("Choose an RM")
    items = _dispatch_items(tenant, rm_user_id, country)
    if brief_ids:
        items = [b for b in items if b["id"] in set(brief_ids)]
    if not items:
        raise ValueError("%s has no open opportunities to send" % (rm["name"] or rm["email"]))
    token = secrets.token_urlsafe(18)
    view_url = "%s/v/%s" % (base_url.rstrip("/"), token)
    html_body = render_newsletter(tenant, rm, items, base_url.rstrip("/"), style=settings(tenant)["email_style"], view_url=view_url)
    subject = "%d validated opportunit%s for you: %s" % (len(items), "y" if len(items) == 1 else "ies", (tenant["config"].get("company") or {}).get("name") or tenant["name"])
    d, _ = db.put(tenant["id"], "dispatch", {"rm_user_id": rm_user_id, "rm_email": rm["email"], "rm_name": rm["name"], "subject": subject, "html": html_body,
                                             "brief_ids": [b["id"] for b in items], "accounts": [b.get("account_name") for b in items], "token": token,
                                             "view_url": view_url, "link_issued_at": time.time(), "prepared_by": user["email"], "events": [{"at": time.time(), "event": "prepared", "by": user["email"], "note": ""}],
                                             "views": 0}, status="prepared")
    db.audit(tenant["id"], user, "dispatch_prepared", "dispatch", d["id"], {"rm": rm["email"], "items": len(items)})
    return d


def dispatch_sent(tenant, user, dispatch_id, via="gmail", note="", sent_at=None):
    """Record that the email went out (from the app, or from Gmail / Outlook by the EvolvWorks team)."""
    tid = tenant["id"]
    d = db.get(tid, dispatch_id, "dispatch")
    if not d:
        raise ValueError("Not found")
    at = float(sent_at) if sent_at else time.time()
    label = {"app": "the app", "gmail": "Gmail", "outlook": "Outlook"}.get(via, via)
    db.update(tid, d["id"], {"via": via, "sent_at": at, "sent_by": user["email"], "events": _dev(d, "sent", user["email"], "via %s%s" % (label, (": " + note) if note else ""))},
              status="sent")
    for bid in d["brief_ids"]:
        b = db.get(tid, bid, "brief")
        if b and b["status"] in ("released", "delivered"):
            db.update(tid, bid, {"delivered_at": at, "dispatch_id": d["id"], "history": _hist(b, "emailed", user["email"], "to %s via %s" % (d["rm_email"], label))},
                      status="delivered")
    db.audit(tid, user, "dispatch_sent", "dispatch", d["id"], {"via": via, "rm": d["rm_email"]})
    return db.get(tid, d["id"])


def dispatch_delivery(tenant, user, dispatch_id, outcome, note=""):
    """Delivery follow-up: the RM confirmed they got it, or it did not arrive (junk / quarantine / blocked)."""
    tid = tenant["id"]
    d = db.get(tid, dispatch_id, "dispatch")
    if not d:
        raise ValueError("Not found")
    if outcome not in ("confirmed", "not_received"):
        raise ValueError("Unknown outcome")
    patch = {"events": _dev(d, "receipt confirmed" if outcome == "confirmed" else "not received", user["email"], note)}
    if outcome == "not_received":
        patch["follow_up"] = {"note": note or "Ask the RM to check junk / quarantine, or have IT allow the sender", "open": True, "at": time.time()}
    elif d.get("follow_up"):
        patch["follow_up"] = dict(d["follow_up"], open=False, closed_at=time.time())
    db.update(tid, d["id"], patch, status=outcome)
    db.audit(tid, user, "dispatch_" + outcome, "dispatch", d["id"], {"note": note})
    return db.get(tid, d["id"])


# Shared links (email response, dispatch view, newsletter share) expire and can be withdrawn.
LINK_DAYS = 30


def link_state(rec, issued_key):
    """None if the link can be used; otherwise 'withdrawn' or 'expired'."""
    if not rec:
        return None
    if rec.get("link_revoked_at"):
        return "withdrawn"
    issued = rec.get(issued_key)
    if issued and time.time() - float(issued) > LINK_DAYS * 86400:
        return "expired"
    return None


def revoke_link(tenant, user, kind, rid):
    rec = db.get(tenant["id"], rid, kind)
    if not rec:
        raise ValueError("Not found")
    db.update(tenant["id"], rid, {"link_revoked_at": time.time()})
    db.audit(tenant["id"], user, "link_withdrawn", kind, rid, {})


def find_dispatch(token):
    if not token or len(token) < 20:
        return None, None
    rows = db.query("SELECT tenant_id, id FROM records WHERE kind='dispatch' AND data LIKE ?", ('%"token": "' + token.replace("%", "") + '"%',))
    if len(rows) != 1:
        return None, None
    tenant = db.get_tenant(rows[0]["tenant_id"])
    return tenant, db.get(tenant["id"], rows[0]["id"], "dispatch")


def dispatch_viewed(tenant, d):
    first = not d.get("opened_at")
    db.update(tenant["id"], d["id"], {"opened_at": d.get("opened_at") or time.time(), "views": (d.get("views") or 0) + 1,
                                      "events": _dev(d, "opened (view in browser)", d["rm_email"]) if first else d.get("events")})
    for bid in d["brief_ids"]:
        b = db.get(tenant["id"], bid, "brief")
        if b:
            mark_opened(tenant, b, "view in browser")


def dispatch_log(tenant, country=None):
    tid = tenant["id"]
    briefs = {b["id"]: b for b in db.find(tid, "brief", limit=5000)}
    out = []
    for d in db.find(tid, "dispatch", limit=500):
        items = [briefs[i] for i in d["brief_ids"] if i in briefs]
        if country and not any(E.country_match(b.get("country"), country) for b in items):
            continue
        answered = sum(1 for b in items if b["status"] in ("actioned", "parked", "rejected"))
        since = d.get("sent_at") or d.get("created_at") or 0  # only opens after this email went out count
        opened = d.get("opened_at") or min([b["opened_at"] for b in items if (b.get("opened_at") or 0) >= since]
                                           + [b["response"]["at"] for b in items if (b.get("response") or {}).get("at", 0) >= since] or [0]) or None
        out.append({k: d.get(k) for k in ("id", "rm_user_id", "rm_email", "rm_name", "subject", "accounts", "via", "sent_at", "sent_by", "prepared_by",
                                          "created_at", "status", "events", "follow_up", "views", "view_url")}
                   | {"status_label": DISPATCH_STATUS.get(d["status"], d["status"]), "items": len(items), "answered": answered, "opened_at": opened,
                      "decisions": [{"account": b.get("account_name"), "status": b["status"]} for b in items]})
    rms = db.query("SELECT u.id, u.email, u.name FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.tenant_id=? AND m.role='sales' ORDER BY u.name", (tid,))
    pending = [{"rm_user_id": r["id"], "rm": r["name"] or r["email"], "email": r["email"], "open_items": len(_dispatch_items(tenant, r["id"], country)),
                "not_emailed": sum(1 for b in _dispatch_items(tenant, r["id"], country) if not b.get("delivered_at"))} for r in rms]
    return {"dispatches": out, "rms": pending, "statuses": DISPATCH_STATUS, "smtp": smtp_configured(tenant),
            "open_follow_ups": sum(1 for d in out if (d.get("follow_up") or {}).get("open"))}


# ------------------------------------------------------------------ management tracking

def tracker(tenant, country=None, rm_user_id=None):
    """Management view of what happened to each opportunity. rm_user_id limits it to one RM (RM-specific access)."""
    tid = tenant["id"]
    ids = E.account_ids_for(tid, country)
    briefs = [b for b in db.find(tid, "brief", limit=5000) if E.in_market(b, ids)]
    if rm_user_id:
        briefs = [b for b in briefs if b.get("rm_user_id") == rm_user_id]
    accounts = {a["id"]: a for a in db.find(tid, "account", limit=5000)}
    stages = ["draft", "withheld", "approved", "released", "delivered", "actioned", "parked", "rejected"]
    counts = {k: sum(1 for b in briefs if b["status"] == k) for k in stages}
    counts["opened"] = sum(1 for b in briefs if b.get("opened_at"))
    counts["outreach_evolvworks"] = sum(1 for b in briefs if (b.get("outreach") or {}).get("mode") == "evolvworks")
    counts["outreach_self"] = sum(1 for b in briefs if (b.get("outreach") or {}).get("mode") == "self")
    confirmations = {}
    for b in briefs:
        r = b.get("response") or {}
        if r.get("confirmation_label"):
            confirmations[r["confirmation_label"]] = confirmations.get(r["confirmation_label"], 0) + 1
    rms = {}
    for b in briefs:
        if not b.get("rm_user_id") or b["status"] in ("draft", "withheld", "approved"):
            continue
        r = rms.setdefault(b["rm_user_id"], {"rm": b.get("rm_name") or b.get("rm_email"), "email": b.get("rm_email"), "received": 0,
                                             "opened": 0, "actioned": 0, "parked": 0, "rejected": 0, "awaiting": 0,
                                             "outreach_evolvworks": 0, "outreach_self": 0, "_times": []})
        r["received"] += 1
        r["opened"] += 1 if b.get("opened_at") else 0
        mode = (b.get("outreach") or {}).get("mode")
        if mode:
            r["outreach_" + mode] += 1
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
    items = []
    for b in sorted(briefs, key=lambda x: -(x.get("updated_at") or 0)):
        a = accounts.get(b.get("account_id")) or {}
        sc = a.get("score") or {}
        c = _primary_contact(b) or {}
        items.append({k: b.get(k) for k in ("id", "headline", "account_name", "account_id", "country", "status", "rm_email", "rm_name", "reviewer",
                                             "released_at", "delivered_at", "opened_at", "response", "history", "park_until", "outreach", "links_broken", "allocated_via")}
                     | {"score": sc.get("total", b.get("score")), "tier": sc.get("tier", b.get("tier")), "contact": c.get("name"), "contact_title": c.get("title"),
                        "score_reasons": [x["label"] + ": " + x["reason"] for x in (sc.get("breakdown") or [])[:4]]})
    return {"counts": counts, "rms": list(rms.values()), "reject_reasons": reasons, "confirmations": confirmations,
            "smtp": smtp_configured(tenant), "items": items, "rm_view": bool(rm_user_id), "allocation_mode": settings(tenant)["allocation_mode"]}
