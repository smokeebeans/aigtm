"""Engagement layer: Outreach -> Content -> Leads -> Sales handover -> 30-60-90 plan,
plus the AI setup assistant, metrics and governance reports.
"""
import json
import re
import time
import urllib.request

from . import ai, config as C, db, intelligence as I, sources

CADENCE = [  # EvolvWorks workbook sequence: email and LinkedIn run in parallel
    (1, 0, "linkedin", "Short connection note. Say you read about the company in the named publication (no numbers or statistics). Ask for their ideas and whether they would be open to connect. No pitch."),
    (2, 0, "email", "Simple first email with a subject line. Greet with the first name. One short sentence: you read about the company in the named publication (no numbers or statistics). Ask for their ideas on it. Ask whether they would be open to a short call to connect. Sign off with [Your name]. Keep it under 80 words. No product pitch."),
    (3, 3, "linkedin", "Share a relevant asset from the content library."),
    (4, 6, "email", "Case study or checklist matched to the persona's stage."),
    (5, 10, "linkedin", "Short question about the use case."),
    (6, 14, "email", "Close the loop or move to nurture. Offer to stop."),
]


def channel_rule(cfg, region):
    regions = cfg["channels"]["regions"]
    for r in regions:
        name = r.get("region", "").lower()
        if region and name and name != "default" and (name in region.lower() or region.lower() in name):
            return r
    for r in regions:
        if r.get("region", "").lower() == "default":
            return r
    if not regions:
        return {"region": "Default", "email_allowed": True, "linkedin_allowed": True}
    # No Default row and no match: use the strictest rule, so a channel is never assumed allowed.
    return {"region": "Unmatched (strictest rule)", "email_allowed": all(r.get("email_allowed", True) for r in regions),
            "linkedin_allowed": all(r.get("linkedin_allowed", True) for r in regions), "notes": "Set the contact's region"}


def _step(seq, n):
    for s in seq["steps"]:
        if s["n"] == n:
            return s
    raise ValueError("Step %d does not exist in this sequence" % n)


# ---------------------------------------------------------------- Module 8: outreach

OUTREACH_SYSTEM = """You write B2B outreach for a human seller to review. It must be specific to this person and this
company, built from the verified signal below. Rules:
- Reference the signal factually (what the source says) and do not claim anything the evidence does not show.
- No generic mass-mail phrasing, no "Dear Sir/Madam", no competitor names, nothing about private life.
- Short: LinkedIn notes under 300 characters; emails under 120 words with a subject line.
- One soft, specific call to action per message.
- First message (step 1): very simple and short. Do NOT mention any numbers, statistics, amounts, percentages or rankings.
  Only mention the company name and where the news was published (for example "I read about X in Y"). Ask for their
  view or ideas, and ask whether they would be open to a short call to connect. Use plain, correct English.
- Use short sentences. Do not use marketing words or exaggeration.
Return {"steps": [{"n": 1, "channel": "linkedin|email", "subject": "", "body": ""}], "angle": "one line: the angle used"}"""


def draft_sequence(tenant_id, contact_id, opportunity_id=None, user=None, progress=None, kind="sequence"):
    tenant = db.get_tenant(tenant_id)
    cfg = tenant["config"]
    contact = db.get(tenant_id, contact_id, "contact")
    if not contact:
        raise ValueError("Contact not found")
    acc = db.get(tenant_id, contact["account_id"], "account")
    opp = db.get(tenant_id, opportunity_id, "opportunity") if opportunity_id else None
    if not opp:
        opps = db.find(tenant_id, "opportunity", account_id=acc["id"])
        opp = opps[0] if opps else None
    sigs = db.find(tenant_id, "signal", account_id=acc["id"], limit=5)
    if not sigs:
        raise ValueError("No verified signal on this account yet. Outreach must cite a signal.")
    sig = db.get(tenant_id, opp["signal_ids"][0]) if opp and opp.get("signal_ids") else sigs[0]
    rule = channel_rule(cfg, contact.get("region"))
    persona = next((p for p in cfg["personas"] if p["role"] == contact.get("role")), {})
    steps_spec = [s for s in CADENCE if (s[2] != "email" or rule.get("email_allowed", True)) and (s[2] != "linkedin" or rule.get("linkedin_allowed", True))]
    if kind == "executive":
        steps_spec = steps_spec[:2]
    steps, angle, by = None, "", "template"
    if progress:
        progress("Drafting %d messages for %s" % (len(steps_spec), contact["name"]))
    if ai.has_ai():
        prompt = (
            "Prospect: %s, %s at %s (committee role: %s; persona rule: %s)\n"
            "Signal (fact): %s. Source: %s (%s, %s)\nEvidence quote: \"%s\"\n"
            "Opportunity (inference): %s | offer: %s | approach: %s\n"
            "Write these steps in order: %s\nSequence type: %s"
            % (contact["name"], contact.get("title"), acc["name"], persona.get("label", contact.get("role")), persona.get("outreach_rule", ""),
               sig["description"], sig["source_url"], sig["publisher"], I._fmt_date(sig.get("published_at")), sig["facts"]["evidence_quote"],
               (opp or {}).get("why_it_matters", ""), (opp or {}).get("relevant_offer", ""), (opp or {}).get("recommended_approach", ""),
               "; ".join("step %d day %d %s: %s" % s for s in steps_spec), kind)
        )
        try:
            res, by = ai.complete_json(tenant, OUTREACH_SYSTEM + "\n\n" + ai.client_context(cfg), prompt, effort="medium")
            steps, angle = res.get("steps"), res.get("angle", "")
        except (ai.AIUnavailable, ai.AILimitReached):
            steps = None
    first = (contact["name"] or "").split()[0] if contact.get("name") else "there"
    offer = (opp or {}).get("relevant_offer") or (cfg["company"]["products"][0]["name"] if cfg["company"]["products"] else "our team")
    out = []
    for i, (n, day, ch, purpose) in enumerate(steps_spec):
        gen = steps[i] if steps and i < len(steps) else None
        if gen and gen.get("body"):
            subject, body = gen.get("subject", ""), gen["body"]
        else:  # template fallback, still anchored on the real signal
            subject = "%s and %s" % (acc["name"], sig["type_label"].split("/")[0].strip().lower()) if ch == "email" else ""
            body = {
                1: "Hi %s,\n\nI read about %s in %s. I would be glad to hear your ideas on it.\n\nWould you be open to a short call to connect?\n\nBest regards,\n[Your name]" % (
                    first, acc["name"], sig["publisher"]),
                2: "Hi %s,\n\nI wanted to follow up on my note about %s. I would still value your ideas on it.\n\nWould a short call work for you?\n\nBest regards,\n[Your name]" % (
                    first, acc["name"]),
                3: "Thought this might be useful given %s's recent move: [resource from the content library]" % acc["name"],
                4: "Hi %s, following up with a short case study relevant to %s's %s. Happy to share the details if helpful." % (first, acc["name"], sig["type_label"].lower()),
                5: "Quick question, %s: who on your side is shaping the plan after %s?" % (first, sig["title"][:80]),
                6: "Hi %s, I'll stop here so I don't crowd your inbox. If it would help, I can keep sending relevant signals and resources instead." % first,
            }[n]
        cites = sig["title"][:40].lower() in body.lower() or acc["name"].lower() in body.lower()
        out.append({"n": n, "day": day, "channel": ch, "purpose": purpose, "subject": subject, "body": body,
                    "status": "draft", "approved_by": None, "approved_at": None, "sent_at": None, "reply": None,
                    "checks": {"references_account_or_signal": cites, "channel_allowed": True}})
    data = {"contact_id": contact_id, "contact_name": contact["name"], "account_name": acc["name"],
            "opportunity_id": (opp or {}).get("id"), "signal_id": sig["id"], "signal_url": sig["source_url"],
            "kind": kind, "angle": angle, "steps": out, "generated_by": by,
            "channel_rule": rule, "requires_approval": cfg["governance"]["require_approval"]}
    rec, _ = db.put(tenant_id, "sequence", data, account_id=acc["id"], parent_id=contact_id, status="pending_approval")
    db.audit(tenant_id, user, "draft_outreach", "sequence", rec["id"], {"contact": contact["name"], "steps": len(out)})
    return {"sequence_id": rec["id"], "steps": len(out)}


def _seq(tenant, seq_id):
    seq = db.get(tenant["id"], seq_id, "sequence")
    if not seq:
        raise ValueError("Sequence not found")
    return seq


def approve_step(tenant, user, seq_id, n, edited=None):
    seq = _seq(tenant, seq_id)
    s = _step(seq, n)
    if s["status"] == "sent":
        raise ValueError("Already sent")
    if edited:
        s["subject"], s["body"] = edited.get("subject") or s["subject"], edited.get("body") or s["body"]
    s["status"], s["approved_by"], s["approved_at"] = "approved", user["email"], time.time()
    status = "approved" if all(s["status"] in ("approved", "sent") for s in seq["steps"]) else "pending_approval"
    rec = db.update(tenant["id"], seq_id, {"steps": seq["steps"]}, status=status)
    db.audit(tenant["id"], user, "approve_message", "sequence", seq_id, {"step": n})
    ensure_lead(tenant, seq["contact_id"], source_seq=seq_id, user=user)
    fire_webhook(tenant, "message.approved", {"sequence_id": seq_id, "step": n, "account": seq["account_name"], "contact": seq["contact_name"]})
    return rec


def mark_sent(tenant, user, seq_id, n):
    seq = _seq(tenant, seq_id)
    s = _step(seq, n)
    if s["status"] == "sent":
        raise ValueError("Already sent")
    if seq.get("requires_approval", True) and s["status"] != "approved":
        raise ValueError("This message has not been approved. A human must approve every external message.")
    s["status"], s["sent_at"] = "sent", time.time()
    db.update(tenant["id"], seq_id, {"steps": seq["steps"]}, status="active")
    lead = ensure_lead(tenant, seq["contact_id"], source_seq=seq_id, user=user)
    log_activity(tenant, user, lead["id"], "outreach_sent", "Step %d sent (%s)" % (n, s["channel"]))
    db.update(tenant["id"], lead["id"], {"outreach_status": "In sequence", "last_engagement_at": time.time()})
    db.audit(tenant["id"], user, "mark_sent", "sequence", seq_id, {"step": n})


def log_reply(tenant, user, seq_id, n, summary):
    seq = _seq(tenant, seq_id)
    _step(seq, n)["reply"] = {"summary": summary, "at": time.time()}
    db.update(tenant["id"], seq_id, {"steps": seq["steps"]})
    lead = ensure_lead(tenant, seq["contact_id"], source_seq=seq_id, user=user)
    db.update(tenant["id"], lead["id"], {"response_status": "Replied", "engagement": "Replied: " + summary[:120], "last_engagement_at": time.time()},
              status="Engaged" if lead["status"] == "New" else None)
    log_activity(tenant, user, lead["id"], "reply", summary)


# ---------------------------------------------------------------- Module 10: leads

LEAD_STAGES = ["New", "Engaged", "Qualified", "Sales-ready", "Nurture", "Disqualified"]


def ensure_lead(tenant, contact_id, source_seq=None, user=None):
    tid = tenant["id"]
    ex = db.find_by_dedup(tid, "lead", contact_id)  # one lead per contact: prevents duplicates
    if ex:
        return ex
    c = db.get(tid, contact_id, "contact")
    acc = db.get(tid, c["account_id"], "account")
    opps = db.find(tid, "opportunity", account_id=acc["id"])
    data = {"contact_id": contact_id, "contact_name": c["name"], "contact_title": c.get("title"), "account_name": acc["name"],
            "icp_score": (acc.get("score") or {}).get("total"), "tier": (acc.get("score") or {}).get("tier"),
            "opportunity_id": opps[0]["id"] if opps else None, "opportunity_source": opps[0]["company"] + ": " + opps[0]["what_happened"][:120] if opps else "",
            "outreach_status": "Drafted" if source_seq else "Not started", "response_status": "No response", "engagement": "",
            "last_engagement_at": None, "follow_up_date": "", "owner": "", "qualification": "Not qualified", "conversion_stage": "Prospect"}
    rec, created = db.put(tid, "lead", data, account_id=acc["id"], parent_id=contact_id, status="New", dedup_key=contact_id)
    if created:
        log_activity(tenant, user, rec["id"], "created", "Lead created from %s" % ("outreach" if source_seq else "manual entry"))
    return rec


def log_activity(tenant, user, lead_id, atype, note):
    db.put(tenant["id"], "activity", {"type": atype, "note": note, "by": (user or {}).get("email", "system"), "at": time.time()},
           parent_id=lead_id, status=atype)


def set_lead_stage(tenant, user, lead_id, stage, note=""):
    if stage not in LEAD_STAGES:
        raise ValueError("Unknown stage")
    lead = db.get(tenant["id"], lead_id, "lead")
    patch = {"qualification": "Qualified" if stage in ("Qualified", "Sales-ready") else lead.get("qualification")}
    db.update(tenant["id"], lead_id, patch, status=stage)
    log_activity(tenant, user, lead_id, "stage", "%s -> %s%s" % (lead["status"], stage, (": " + note) if note else ""))
    db.audit(tenant["id"], user, "lead_stage", "lead", lead_id, {"from": lead["status"], "to": stage})
    if stage == "Qualified":
        return build_handover(tenant["id"], lead_id, user=user)
    return None


# ---------------------------------------------------------------- Module 11: handover

HANDOVER_SYSTEM = """You prepare a sales handover for a qualified B2B lead. Using only the research provided, write:
{"recommended_approach": "3-4 sentences for the seller", "discovery_questions": ["5 tailored questions"],
"risks": ["what is still unverified or could block the deal"]}. Do not add facts that are not in the research."""


def build_handover(tenant_id, lead_id, user=None, progress=None):
    tenant = db.get_tenant(tenant_id)
    cfg = tenant["config"]
    lead = db.get(tenant_id, lead_id, "lead")
    acc = db.get(tenant_id, lead["account_id"], "account")
    contacts = db.find(tenant_id, "contact", account_id=acc["id"])
    sigs = db.find(tenant_id, "signal", account_id=acc["id"], limit=10)
    opps = db.find(tenant_id, "opportunity", account_id=acc["id"])
    seqs = db.find(tenant_id, "sequence", account_id=acc["id"])
    acts = db.find(tenant_id, "activity", parent_id=lead_id, order="created_at ASC")
    outreach = [{"contact": s["contact_name"], "step": st["n"], "channel": st["channel"], "status": st["status"],
                 "sent_at": st.get("sent_at"), "reply": (st.get("reply") or {}).get("summary")} for s in seqs for st in s["steps"] if st["status"] in ("approved", "sent")]
    score = acc.get("score") or {}
    unverified = [c["name"] for c in contacts if not c.get("verified")] + [s["title"][:60] for s in sigs if s.get("confidence", {}).get("class") == "Unverified"]
    approach = {"recommended_approach": "", "discovery_questions": list(cfg["discovery_questions"]), "risks": []}
    by = "template"
    if ai.has_ai():
        research = {"account": acc["name"], "facts": acc.get("facts"), "signals": [{"title": s["title"], "url": s["source_url"], "date": I._fmt_date(s.get("published_at"))} for s in sigs],
                    "opportunity": opps[0] if opps else None, "contact": {"name": lead["contact_name"], "title": lead.get("contact_title")},
                    "engagement": [a["note"] for a in acts][-10:]}
        try:
            res, by = ai.complete_json(tenant, HANDOVER_SYSTEM + "\n\n" + ai.client_context(cfg), json.dumps(research, default=str)[:15000], effort="medium")
            approach.update({k: v for k, v in res.items() if v})
        except (ai.AIUnavailable, ai.AILimitReached):
            pass
    if not approach["recommended_approach"]:
        o = opps[0] if opps else {}
        approach["recommended_approach"] = "Open with the trigger (%s), confirm the need (%s), and position %s. Confirm timeline and committee on the first call." % (
            sigs[0]["title"][:100] if sigs else "recent change", o.get("business_problem", "to be confirmed"), o.get("relevant_offer", "the relevant offer"))
    card = {
        "lead_id": lead_id, "account_name": acc["name"], "contact_name": lead["contact_name"],
        "account_overview": {"website": acc.get("website"), "facts": acc.get("facts"), "score": score.get("total"), "tier": score.get("tier"),
                             "sla": score.get("sla"), "confidence_band": (acc.get("search_confidence") or {}).get("band")},
        "contacts": [{"name": c["name"], "title": c.get("title"), "role": c.get("role"), "verified": c.get("verified"),
                      "email": c.get("email"), "profile_url": c.get("profile_url"), "source_url": c.get("source_url")} for c in contacts],
        "signals": [{"title": s["title"], "type": s["type_label"], "url": s["source_url"], "publisher": s["publisher"],
                     "date": s.get("published_at"), "strength": s["strength"], "confidence": s.get("confidence", {}).get("class")} for s in sigs],
        "opportunity": ({k: opps[0].get(k) for k in ("what_happened", "why_it_matters", "business_problem", "relevant_offer", "status", "rationale")} if opps else None),
        "evidence": [e for o in opps for e in o.get("evidence", [])],
        "outreach_history": outreach, "engagement_history": [{"type": a["type"], "note": a["note"], "at": a["at"], "by": a["by"]} for a in acts],
        "recommended_approach": approach["recommended_approach"], "discovery_questions": approach["discovery_questions"][:7],
        "risks": approach.get("risks", []), "unverified_items": unverified[:20], "generated_by": by,
        "decision": "pending", "decision_note": "", "owner": lead.get("owner", ""),
    }
    ex = db.find_by_dedup(tenant_id, "handover", lead_id)
    if ex:
        rec = db.update(tenant_id, ex["id"], card, status="pending")
    else:
        rec, _ = db.put(tenant_id, "handover", card, account_id=acc["id"], parent_id=lead_id, status="pending", dedup_key=lead_id)
    db.audit(tenant_id, user, "handover_ready", "handover", rec["id"], {"lead": lead_id})
    fire_webhook(tenant, "handover.ready", {"handover_id": rec["id"], "account": acc["name"], "contact": lead["contact_name"], "tier": score.get("tier")})
    return {"handover_id": rec["id"]}


def decide_handover(tenant, user, hid, decision, note=""):
    if decision not in ("accepted", "rejected", "needs_qualification"):
        raise ValueError("Unknown decision")
    h = db.get(tenant["id"], hid, "handover")
    db.update(tenant["id"], hid, {"decision": decision, "decision_note": note, "decided_by": user["email"], "decided_at": time.time()}, status=decision)
    stage = {"accepted": "Sales-ready", "rejected": "Disqualified", "needs_qualification": "Engaged"}[decision]
    lead = db.get(tenant["id"], h["lead_id"])
    db.update(tenant["id"], h["lead_id"], {"conversion_stage": "Opportunity" if decision == "accepted" else lead.get("conversion_stage")}, status=stage)
    said = {"accepted": "accepted the handover", "rejected": "rejected the handover", "needs_qualification": "put the handover on hold"}[decision]
    log_activity(tenant, user, h["lead_id"], "handover", "Sales %s%s" % (said, (": " + note) if note else ""))
    db.audit(tenant["id"], user, "handover_decision", "handover", hid, {"decision": decision, "note": note})


# ---------------------------------------------------------------- Module 9: content

CONTENT_TYPES = {
    "linkedin_post": "LinkedIn post (thought leadership, 120-200 words)",
    "email": "Nurture email (subject + under 150 words)",
    "landing_page": "Industry landing page (headline, subhead, 3 sections, CTA)",
    "case_study_recommendation": "Which case study or proof asset to use and why",
    "sales_enablement": "One-page sales brief for the account team",
    "account_content": "Account-specific one-pager for the target account",
    "thought_leadership": "Thought-leadership article outline",
    "campaign_concept": "ABM campaign concept (theme, audience, channels, assets, sequence)",
}

CONTENT_SYSTEM = """You create GTM content for the client. Base every claim about the market or a target on the research
provided and list the sources you used. Never invent case studies, customer names, or numbers: where proof is needed,
write [INSERT REAL PROOF POINT]. Return {"title": "", "body": "markdown text", "sources": ["url"], "persona": "", "funnel_stage": ""}"""


def generate_content(tenant_id, ctype, account_id=None, opportunity_id=None, industry="", persona="", brief="", user=None, progress=None):
    tenant = db.get_tenant(tenant_id)
    cfg = tenant["config"]
    research, urls = [], []
    if account_id:
        acc = db.get(tenant_id, account_id, "account")
        research.append("Account: %s. Facts: %s" % (acc["name"], json.dumps(acc.get("facts", {}))[:2000]))
        for s in db.find(tenant_id, "signal", account_id=account_id, limit=5):
            research.append("Signal: %s (%s, %s) %s" % (s["title"], s["publisher"], I._fmt_date(s.get("published_at")), s["source_url"]))
            urls.append(s["source_url"])
    if opportunity_id:
        o = db.get(tenant_id, opportunity_id, "opportunity")
        research.append("Opportunity (inference): %s / %s / offer %s" % (o["what_happened"], o["why_it_matters"], o["relevant_offer"]))
    if not research:
        for s in db.find(tenant_id, "signal", limit=8):
            if not industry or industry.lower() in (s["title"] + s["facts"].get("summary", "")).lower():
                research.append("Market signal: %s (%s) %s" % (s["title"], s["publisher"], s["source_url"]))
                urls.append(s["source_url"])
    out, by = None, "template"
    if ai.has_ai():
        prompt = "Content type: %s\nIndustry: %s\nPersona: %s\nBrief: %s\n\nResearch:\n%s" % (
            CONTENT_TYPES.get(ctype, ctype), industry, persona, brief, "\n".join(research[:15]) or "(no research yet)")
        try:
            out, by = ai.complete_json(tenant, CONTENT_SYSTEM + "\n\n" + ai.client_context(cfg), prompt, effort="medium")
        except (ai.AIUnavailable, ai.AILimitReached):
            out = None
    if not out:
        out = {"title": "%s: %s" % (CONTENT_TYPES.get(ctype, ctype).split("(")[0].strip(), industry or cfg["company"]["name"]),
               "body": "## Draft outline\n\n- Hook: the market change in the research below\n- Problem: what it means for %s\n- How %s helps: %s\n- Proof: [INSERT REAL PROOF POINT]\n- Call to action\n\n### Research used\n%s" % (
                   persona or "the buyer", cfg["company"]["name"], cfg["company"]["value_prop"], "\n".join("- " + r for r in research[:8])),
               "sources": urls, "persona": persona, "funnel_stage": ""}
    data = dict(out, type=ctype, type_label=CONTENT_TYPES.get(ctype, ctype), industry=industry, generated_by=by,
                sources=list(dict.fromkeys((out.get("sources") or []) + urls))[:12])
    rec, _ = db.put(tenant_id, "content", data, account_id=account_id, parent_id=opportunity_id, status="draft")
    db.audit(tenant_id, user, "generate_content", "content", rec["id"], {"type": ctype})
    return {"content_id": rec["id"]}


# ---------------------------------------------------------------- Module 13: 30-60-90 planner

PLAN_TEMPLATE = {
    "Days 1-30": ["Client onboarding", "ICP configuration", "Market research", "Buying signal identification",
                  "Initial account discovery", "GTM scoring configuration"],
    "Days 31-60": ["Opportunity qualification", "Decision-maker mapping", "Outreach activation", "Content personalization",
                   "Lead generation", "Campaign optimization"],
    "Days 61-90": ["Pipeline evaluation", "Conversion analysis", "Account expansion", "Opportunity tracking",
                   "GTM performance reporting", "Strategy refinement"],
}

PLAN_SYSTEM = """Create a 30-60-90 day GTM execution plan for this client, tailored to its objectives and the current
pipeline numbers. Return {"phases": [{"window": "Days 1-30", "goal": "", "items": [{"activity": "", "owner": "",
"done_when": "measurable completion check", "module": "which platform module"}]}], "kpis": [{"name": "", "target": ""}]}"""


def generate_plan(tenant_id, user=None, progress=None):
    tenant = db.get_tenant(tenant_id)
    cfg = tenant["config"]
    m = metrics(tenant)
    plan, by = None, "template"
    if ai.has_ai():
        try:
            plan, by = ai.complete_json(tenant, PLAN_SYSTEM + "\n\n" + ai.client_context(cfg),
                                        "Sales targets: %s\nCurrent pipeline: %s" % (json.dumps(cfg["objectives"]["sales_targets"]), json.dumps(m["funnel"])), effort="medium")
        except (ai.AIUnavailable, ai.AILimitReached):
            plan = None
    if not plan or not plan.get("phases"):
        plan = {"phases": [{"window": w, "goal": "", "items": [{"activity": a, "owner": "GTM team", "done_when": "", "module": ""} for a in items]}
                           for w, items in PLAN_TEMPLATE.items()], "kpis": []}
    for ph in plan["phases"]:
        for it in ph.get("items", []):
            it.setdefault("status", "Not started")
    existing = db.find(tenant_id, "plan", limit=1)
    data = dict(plan, generated_by=by, generated_at=time.time())
    if existing:
        db.update(tenant_id, existing[0]["id"], data)
        pid = existing[0]["id"]
    else:
        pid = db.put(tenant_id, "plan", data, status="active")[0]["id"]
    db.audit(tenant_id, user, "generate_plan", "plan", pid)
    return {"plan_id": pid}


# ---------------------------------------------------------------- Module 1: AI setup assistant

SETUP_SYSTEM = """Convert the user's natural-language description of their business and GTM goals into a structured
configuration. Only fill what the user says or what is clearly implied; leave the rest empty. Return JSON:
{"company": {"name": "", "website": "", "value_prop": "", "products": [{"name": "", "description": ""}], "competitors": []},
 "icp": {"industries": [], "regions": [], "countries": [], "company_size": "", "revenue": "", "description": "", "exclusions": []},
 "personas": [{"role": "economic_buyer|decision_owner|influencer|approver|gatekeeper", "label": "", "titles": [], "concern": "", "outreach_rule": ""}],
 "objectives": {"business": [], "sales_targets": {"qualified_leads": 0, "meetings": 0, "period": ""}},
 "channels": {"preferred": [], "regions": [{"region": "", "email_allowed": true, "linkedin_allowed": true, "notes": ""}]},
 "signals": {"types": ["funding","leadership","expansion","hiring","technology","product","mna","regulatory","initiative","vendor_change"],
             "queries": ["6-10 precise news search queries that would surface buying signals for this ICP"], "news_regions": ["IN|US|GB|SG|AE|AU|DE|CH|GLOBAL"]},
 "research_instructions": "what the research agents should prioritise and avoid"}"""


def setup_assistant(tenant, text, website_text=""):
    if not ai.has_ai():
        raise ai.AIUnavailable("The setup assistant needs an AI key (ANTHROPIC_API_KEY or OPENAI_API_KEY). You can still fill the form by hand.")
    prompt = "User description:\n%s" % text
    if website_text:
        prompt += "\n\nText from the user's own website (use it for company/products):\n%s" % website_text[:8000]
    res, by = ai.complete_json(tenant, SETUP_SYSTEM, prompt, effort="medium")
    return res


def merge_config(current, proposal):
    """Apply an assistant proposal onto the current config without wiping fields it left empty."""
    def merge(a, b):
        if isinstance(a, dict) and isinstance(b, dict):
            out = dict(a)
            for k, v in b.items():
                out[k] = merge(a.get(k), v) if k in a else v
            return out
        if b in (None, "", [], {}):
            return a
        return b
    return C.normalise(merge(current, proposal))


# ---------------------------------------------------------------- metrics, data quality, webhooks

COUNTRIES = ["Singapore", "India", "United Kingdom", "United States", "UAE", "Ireland"]


def country_match(value, country):
    v, c = (value or "").lower(), (country or "").lower()
    if not c:
        return True
    aliases = {"united kingdom": ("united kingdom", "uk", "london"), "united states": ("united states", "usa", "us"),
               "uae": ("uae", "united arab emirates", "abu dhabi", "dubai")}
    return any(v == a or v.startswith(a + " ") or v.startswith(a + "(") or v.startswith(a + ",") for a in aliases.get(c, (c,)))


def account_ids_for(tid, country):
    """Accounts in a market. None means no filter."""
    if not country:
        return None
    return {a["id"] for a in db.find(tid, "account", limit=5000) if country_match(a.get("country"), country)}


def in_market(rec, ids):
    return ids is None or rec.get("account_id") in ids or (rec.get("kind") == "account" and rec.get("id") in ids)


def metrics(tenant, country=None):
    tid = tenant["id"]
    ids = account_ids_for(tid, country)
    pick = lambda kind, **kw: [r for r in db.find(tid, kind, limit=5000, **kw) if in_market(r, ids)]
    seqs = pick("sequence")
    sent = sum(1 for s in seqs for st in s["steps"] if st["status"] == "sent")
    approved = sum(1 for s in seqs for st in s["steps"] if st["status"] in ("approved", "sent"))
    replies = sum(1 for s in seqs for st in s["steps"] if st.get("reply"))
    accounts = pick("account")
    tiers = {"Hot": 0, "High": 0, "Medium": 0, "Nurture": 0, "Unscored": 0}
    for a in accounts:
        tiers[(a.get("score") or {}).get("tier", "Unscored")] = tiers.get((a.get("score") or {}).get("tier", "Unscored"), 0) + 1
    sigs = pick("signal")
    by_type, conf = {}, {}
    for s in sigs:
        by_type[s["type_label"]] = by_type.get(s["type_label"], 0) + 1
        k = s.get("confidence", {}).get("class", "Unscored")
        conf[k] = conf.get(k, 0) + 1
    leads = pick("lead")
    lead_stages = {st: sum(1 for l in leads if l["status"] == st) for st in LEAD_STAGES}
    briefs = pick("brief")
    rm = {k: sum(1 for b in briefs if b["status"] == k) for k in ("actioned", "parked", "rejected")}
    rm["outreach_evolvworks"] = sum(1 for b in briefs if (b.get("outreach") or {}).get("mode") == "evolvworks")
    rm["outreach_self"] = sum(1 for b in briefs if (b.get("outreach") or {}).get("mode") == "self")
    released = sum(1 for b in briefs if b["status"] != "draft")
    funnel = [
        {"stage": "Signals", "n": len(sigs)}, {"stage": "Opportunities", "n": len(pick("opportunity"))},
        {"stage": "Accounts", "n": len(accounts)}, {"stage": "Decision makers", "n": len(pick("contact"))},
        {"stage": "Messages approved", "n": approved}, {"stage": "Messages sent", "n": sent}, {"stage": "Replies", "n": replies},
        {"stage": "Leads", "n": len(leads)}, {"stage": "Qualified", "n": lead_stages["Qualified"] + lead_stages["Sales-ready"]},
        {"stage": "Released to RMs", "n": released}, {"stage": "RM accepted", "n": rm["actioned"]},
        {"stage": "Handovers accepted", "n": len(pick("handover", status="accepted"))},
    ]
    targets = tenant["config"]["objectives"]["sales_targets"]
    return {"funnel": funnel, "tiers": tiers, "signals_by_type": by_type, "confidence": conf, "lead_stages": lead_stages,
            "reply_rate": round(100.0 * replies / sent, 1) if sent else None, "targets": targets, "country": country or "All countries",
            "rm": dict(rm, released=released, awaiting=released - (rm["actioned"] + rm["parked"] + rm["rejected"]),
                       response_rate=round(100.0 * (rm["actioned"] + rm["parked"] + rm["rejected"]) / released) if released else None),
            "verified_signals": sum(1 for s in sigs if s.get("verified_by_human")),
            "verified_contacts": sum(1 for c in pick("contact") if c.get("verified")),
            "last_scan_at": tenant["config"]["signals"].get("last_scan_at"), "usage": db.get_usage(tid)}


def data_quality(tenant):
    tid = tenant["id"]
    sigs = db.find(tid, "signal", limit=2000)
    contacts = db.find(tid, "contact", limit=2000)
    accounts = db.find(tid, "account", limit=2000)
    return [
        {"check": "Signals with a source link and date", "ok": sum(1 for s in sigs if s.get("source_url") and s.get("published_at")), "total": len(sigs)},
        {"check": "Signals where the company name appears in the source", "ok": sum(1 for s in sigs if s.get("company_in_source")), "total": len(sigs)},
        {"check": "Signals verified by a person", "ok": sum(1 for s in sigs if s.get("verified_by_human")), "total": len(sigs)},
        {"check": "Contacts verified by a person", "ok": sum(1 for c in contacts if c.get("verified")), "total": len(contacts)},
        {"check": "Contacts with a source link", "ok": sum(1 for c in contacts if c.get("source_url")), "total": len(contacts)},
        {"check": "Accounts with a confirmed website", "ok": sum(1 for a in accounts if a.get("website_verified")), "total": len(accounts)},
        {"check": "Accounts with search confidence validated", "ok": sum(1 for a in accounts if (a.get("search_confidence") or {}).get("human_validated")), "total": len(accounts)},
    ]


def fire_webhook(tenant, event, payload):
    """Configurable outbound integration (CRM, Zapier, Make, Slack). Fire-and-forget, never blocks the workflow."""
    hooks = (tenant["config"].get("integrations") or {}).get("webhooks") or []
    for h in hooks:
        if not h.get("url", "").startswith("https://") or (h.get("events") and event not in h["events"]):
            continue
        try:
            body = json.dumps({"event": event, "workspace": tenant["name"], "data": payload, "at": time.time()}).encode()
            req = urllib.request.Request(h["url"], data=body, headers={"Content-Type": "application/json", "User-Agent": sources.UA})
            urllib.request.urlopen(req, timeout=8).read(1000)
            db.audit(tenant["id"], None, "webhook_sent", event, None, {"url": h["url"][:60]})
        except Exception as e:
            db.audit(tenant["id"], None, "webhook_failed", event, None, {"url": h["url"][:60], "error": str(e)[:120]})
