"""Shared intelligence layer: Signals -> Search confidence -> Accounts -> Opportunities
-> Decision makers -> Scoring. One connected chain; every record links back to its evidence.

Rule used throughout: `facts` hold only what a fetched source says (with its URL).
Anything the AI concludes goes in `inference` fields and is labelled as such in the UI.
"""
import re
import time
import urllib.parse

from . import ai, config as C, db, sources

DAY = 86400


# ---------------------------------------------------------------- helpers

def norm_company(name):
    n = (name or "").lower()
    n = re.sub(r"\b(ltd|limited|inc|incorporated|llc|llp|plc|pvt|private|corp|corporation|co|company|group|holdings|sa|ag|gmbh|bv|nv)\b\.?", " ", n)
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def tokens(s):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower())} - {"the", "and", "for", "with", "from", "that", "this", "into", "new"}


def days_ago(ts):
    return (time.time() - ts) / DAY if ts else None


def _type_label(key):
    for t in C.SIGNAL_TYPES:
        if t["key"] == key:
            return t["label"]
    return key or "Other"


def _in_text(fragment, text):
    f = re.sub(r"\s+", " ", (fragment or "").strip().lower())
    return bool(f) and f in re.sub(r"\s+", " ", (text or "").lower())


# ---------------------------------------------------------------- Stage 1: signals

NOT_COMPANY = {"upcoming", "us", "india", "indian", "why", "how", "what", "where", "when", "top", "stock", "stocks", "shares",
               "share", "ipo", "price", "market", "markets", "news", "breaking", "exclusive", "report", "new", "global", "the", "a",
               "november", "december", "january", "october", "today", "sensex", "nifty", "check", "explained", "watch", "live"}
GENERIC_TERMS = {"india", "indian", "company", "companies", "market", "services", "service", "business", "global", "new", "fund", "funds"}
NOISE_PHRASES = ("stocks to buy", "stock recommendations", "share price", "target price", "recommends three stocks", "stock market today",
                 "sensex", "nifty 50", "yield", "horoscope", "gold rate", "petrol price", "ipo gmp", "allotment status")


def rules_classify(item, cfg):
    """Fallback classifier used when no AI key is configured. Conservative by design."""
    text = (item["title"] + " " + item.get("summary", "")).lower()
    best, hits = None, 0
    for t in C.SIGNAL_TYPES:
        if t["key"] not in cfg["signals"]["types"]:
            continue
        n = sum(1 for k in t["keywords"] if k in text)
        if n > hits:
            best, hits = t, n
    if not best:
        return None
    # Company guess: the words before the first signal keyword in the headline.
    title = item["title"]
    cut = len(title)
    for k in best["keywords"]:
        i = title.lower().find(k)
        if 0 < i < cut:
            cut = i
    head = re.sub(r"[:\-–|,?].*$", "", title[:cut]).strip()
    words = [w for w in head.split() if (w[:1].isupper() or w.isupper()) and w.strip("'’s").lower() not in NOT_COMPANY]
    company = " ".join(words[-4:]) if words else ""
    if len(company) < 3 or any(title.lower().startswith(q) for q in ("why ", "how ", "what ", "where ", "when ", "top ", "stock ", "upcoming ")):
        company = ""
    client_terms = tokens(" ".join(cfg["icp"]["industries"] + [p["name"] + " " + p["description"] for p in cfg["company"]["products"]]
                                   + cfg["signals"]["queries"])) - GENERIC_TERMS
    overlap = len(tokens(text) & client_terms)
    noise = any(n in text for n in NOISE_PHRASES)
    relevance = min(85, 20 + overlap * 10 + hits * 8)
    places = [p.lower() for p in cfg["icp"]["regions"] + cfg["icp"]["countries"]]
    in_region = not places or any(p in text for p in places) or bool(item.get("feed"))
    relevant = in_region and not noise and ((overlap >= 2 and hits >= 1) or (hits >= 2 and overlap >= 1))
    return {
        "relevant": relevant, "company": company, "signal_type": best["key"],
        "description": item["title"], "evidence_quote": item["title"], "relevance": relevance,
        "relevance_note": "Keyword match with the client's ICP and offer (%d shared terms). Rule-based, not AI." % overlap,
        "strength": best["default_strength"] if hits > 1 else ("Medium" if best["default_strength"] == "Strong" else "Weak"),
        "recommended_action": "Verify the company and the event, then qualify as an opportunity.",
        "conflict": False,
    }


CLASSIFY_SYSTEM = """You are the signal analyst in an AI go-to-market platform. You read public news items and decide
which ones are buying signals for the client described below. Be strict: a signal must be a dated, specific event at a
named organisation. Context such as company size is never a signal by itself.

Signal types (use the key): %s

For each item return an object with:
 i (the item index), relevant (true/false), company (the organisation the event is about, exactly as written in the item;
 empty if unclear), signal_type (a key above), description (one factual sentence restating ONLY what the item says),
 evidence_quote (a short phrase copied word-for-word from the title or summary), relevance (0-100: how directly this could
 create a need for the client's products), relevance_note (one sentence; this is your inference, say why),
 strength (Strong = named amount/date/location; Medium = specific but unquantified; Weak = vague or a single job post),
 recommended_action (one short sentence), conflict (true if the item contradicts itself or is speculation/rumour).
Return {"items": [...]} covering every item."""


def ai_classify(tenant, items, progress=None):
    cfg = tenant["config"]
    types = "; ".join("%s = %s" % (t["key"], t["label"]) for t in C.SIGNAL_TYPES if t["key"] in cfg["signals"]["types"])
    system = CLASSIFY_SYSTEM % types + "\n\n" + ai.client_context(cfg)
    out = {}
    for start in range(0, len(items), 20):
        chunk = items[start:start + 20]
        lines = []
        for j, it in enumerate(chunk):
            d = time.strftime("%Y-%m-%d", time.gmtime(it["published"])) if it.get("published") else "unknown"
            lines.append("[%d] %s | publisher: %s | date: %s\n    %s" % (start + j, it["title"], it.get("publisher", ""), d, it.get("summary", "")[:300]))
        if progress:
            progress("Classifying items %d-%d of %d with AI" % (start + 1, start + len(chunk), len(items)))
        res, provider = ai.complete_json(tenant, system, "Items:\n" + "\n".join(lines), effort="low")
        for r in res.get("items", []) if isinstance(res, dict) else []:
            try:
                out[int(r.get("i"))] = dict(r, _provider=provider)
            except (TypeError, ValueError):
                continue
    return out


LAST_AI_ERROR = {}  # tenant_id -> why the last AI call fell back to rules (reported in the scan result)


CONF_CLASSES = ["Verified", "Strongly supported", "Partially verified", "Unverified", "Conflicting evidence"]


def scan_filter(cfg):
    """The saved scan configuration: which signals a scan should look for and keep. Empty list = no restriction."""
    f = (cfg.get("signals") or {}).get("scan_filter") or {}
    keys = [t["key"] for t in C.SIGNAL_TYPES]
    return {"types": [t for t in (f.get("types") or []) if t in keys],
            "strengths": [x for x in (f.get("strengths") or []) if x in C.STRENGTH_POINTS],
            "confidence": [x for x in (f.get("confidence") or []) if x in CONF_CLASSES],
            "saved_at": f.get("saved_at"), "saved_by": f.get("saved_by")}


def filter_label(flt):
    parts = []
    if flt["strengths"]:
        parts.append("strength: " + ", ".join(flt["strengths"]))
    if flt["types"]:
        parts.append("type: " + ", ".join(_type_label(t) for t in flt["types"]))
    if flt["confidence"]:
        parts.append("confidence: " + ", ".join(flt["confidence"]))
    return "; ".join(parts) or "no restriction (all signals)"


def _conf_allowed(flt, cls):
    if not flt["confidence"]:
        return True
    # "Verified" needs a person: in a scan, accept the strongest automatic class and queue it for human verification.
    allowed = set(flt["confidence"]) | ({"Strongly supported"} if "Verified" in flt["confidence"] else set())
    return cls in allowed


def signal_dedup_key(item):
    return re.sub(r"\W+", "", item["title"].lower())[:120]


_STORY_STOP = {"the", "and", "for", "with", "from", "that", "this", "its", "are", "was", "has", "have", "into", "over",
               "after", "about", "new", "more", "than", "will", "their", "your", "his", "her"}


def _story_tokens(title):
    out = set()
    for w in re.findall(r"[a-z]+|\d+", (title or "").lower()):
        if w.isdigit():
            out.add(w)
        elif len(w) >= 3 and w not in _STORY_STOP:
            out.add(w)
    return out


def is_same_story(a, b):
    """Two headlines about the same event (different publishers) share most of their key words and figures."""
    ta, tb = _story_tokens(a), _story_tokens(b)
    if not ta or not tb:
        return False
    shared = ta & tb
    return len(shared) >= 3 and len(shared) / len(ta | tb) >= 0.4


def ingest_items(tenant, items, user=None, progress=None, flt=None, stats=None, scan_id=None):
    """Classify fetched items and store the relevant ones as signals. Returns stored signals.
    flt (scan configuration) drops items whose type or strength was not selected; stats collects the counts per step."""
    cfg, tid = tenant["config"], tenant["id"]
    stats = stats if stats is not None else {}
    fresh = [i for i in items if not db.find_by_dedup(tid, "signal", signal_dedup_key(i))]
    # Same story from another publisher (different headline) is one signal, not two.
    known = [s.get("title", "") for s in db.find(tid, "signal", limit=2000)]
    unique = []
    for i in fresh:
        if any(is_same_story(i["title"], t) for t in known):
            continue
        known.append(i["title"])
        unique.append(i)
    fresh = unique
    stats.update(duplicates=len(items) - len(fresh), not_relevant=0, type_filtered=0, strength_filtered=0, stored=0)
    if not fresh:
        return [], 0
    classified, mode = {}, "rules"
    if ai.has_ai():
        try:
            classified = ai_classify(tenant, fresh, progress)
            mode = "ai"
        except (ai.AIUnavailable, ai.AILimitReached) as e:
            LAST_AI_ERROR[tid] = str(e)[:300]
            if progress:
                progress("AI unavailable (%s); using rule-based classification" % str(e)[:120])
    stored = []
    for idx, it in enumerate(fresh):
        c = classified.get(idx) if mode == "ai" else rules_classify(it, cfg)
        if not c or not c.get("relevant"):
            stats["not_relevant"] += 1
            continue
        text = it["title"] + " " + it.get("summary", "")
        company = (c.get("company") or "").strip()
        # A rule-based guess is never "confirmed", even though it comes from the headline.
        company_verified = mode == "ai" and bool(company) and _in_text(company, text)
        quote = c.get("evidence_quote") or ""
        if not _in_text(quote, text):
            quote = it["title"]  # never store a quote the source does not contain
        stype = c.get("signal_type") if c.get("signal_type") in [t["key"] for t in C.SIGNAL_TYPES] else "initiative"
        strength = c.get("strength") if c.get("strength") in C.STRENGTH_POINTS else "Medium"
        if flt and flt["types"] and stype not in flt["types"]:
            stats["type_filtered"] += 1
            continue
        if flt and flt["strengths"] and strength not in flt["strengths"]:
            stats["strength_filtered"] += 1
            continue
        by = "AI (%s)" % c.get("_provider") if mode == "ai" else "rule-based classifier"
        pipeline = [
            {"step": "Discovery", "detail": "Found by %s at %s, published %s" % (
                ("query “%s”" % it["query"]) if it.get("query") else ("feed " + it["feed"]) if it.get("feed") else "manual URL",
                it.get("publisher") or it.get("publisher_domain") or "source", _fmt_date(it.get("published")))},
            {"step": "Validation", "detail": "Judged relevant to the client's ICP and offer by the %s%s; company %s" % (
                by, ("; passed the scan configuration (%s)" % filter_label(flt)) if flt else "",
                "confirmed in the source text" if company_verified else "not confirmed in the source (needs verification)")},
            {"step": "Scoring & strength", "detail": "Type %s; strength %s; relevance %s/100. %s" % (
                _type_label(stype), strength, int(c.get("relevance") or 0), (c.get("relevance_note") or "")[:200])},
        ]
        data = {
            "company": company or "Unidentified", "company_in_source": company_verified,
            "type": stype, "type_label": _type_label(stype),
            "title": it["title"],
            "facts": {"headline": it["title"], "summary": it.get("summary", ""), "evidence_quote": quote,
                      "publisher": it.get("publisher", ""), "published_at": it.get("published")},
            "description": c.get("description") or it["title"],
            "source_url": it["link"], "publisher": it.get("publisher", ""),
            "publisher_domain": it.get("publisher_domain", ""),
            "authority": sources.authority_of(it.get("publisher_domain", "")),
            "published_at": it.get("published"), "detected_at": time.time(),
            "inference": {"relevance": int(c.get("relevance") or 0), "relevance_note": c.get("relevance_note", ""),
                          "recommended_action": c.get("recommended_action", ""), "by": c.get("_provider", "rules")},
            "strength": strength, "pipeline": pipeline, "scan_id": scan_id,
            "conflict": bool(c.get("conflict")),
            "extracted_by": "ai:" + c.get("_provider", "") if mode == "ai" else "rules",
            "verified_by_human": False, "pinned": False, "query": it.get("query") or it.get("feed", ""),
        }
        rec, created = db.put(tid, "signal", data, status="new", dedup_key=signal_dedup_key(it))
        if created:
            stored.append(rec)
            stats["stored"] += 1
    return stored, len(fresh)


def _step(steps, name, count, detail):
    steps.append({"step": name, "count": count, "detail": detail, "at": time.time()})


def _add_pipeline(tid, sig_id, step, detail):
    sig = db.get(tid, sig_id)
    if sig:
        db.update(tid, sig_id, {"pipeline": list(sig.get("pipeline") or []) + [{"step": step, "detail": detail}]})


def run_scan(tenant_id, user=None, progress=None, query_override=None):
    """Full live workflow, driven by the saved scan configuration:
    discovery -> validation -> scoring & strength -> account mapping -> confidence -> opportunities -> evidence -> outputs."""
    tenant = db.get_tenant(tenant_id)
    cfg = tenant["config"]
    s = cfg["signals"]
    flt = {"types": [], "strengths": [], "confidence": []}  # scans look for all signals; the page filters are view filters only
    steps, started = [], time.time()
    run, _ = db.put(tenant_id, "scan_run", {"started_at": started, "filter": flt, "filter_label": filter_label(flt),
                                            "query_override": query_override, "by": (user or {}).get("email", "scheduler"), "steps": []}, status="running")
    scan_id = run["id"]
    # 1. Discovery: queries focus on the selected signal types
    base = [query_override] if query_override else C.derived_queries(cfg)
    queries = list(base)
    if flt["types"]:
        kws = []
        for t in C.SIGNAL_TYPES:
            if t["key"] in flt["types"]:
                kws += t["keywords"][:3]
        queries = ["%s (%s)" % (q, " OR ".join(kws[:8])) for q in base]
    feeds = [] if query_override else s["feeds"]
    if progress:
        progress("Step 1/7 Discovery: searching %d queries and %d feeds" % (len(queries), len(feeds)))
    items, errors = sources.gather(queries, feeds, s["news_regions"], s["lookback_days"], cfg["governance"]["blocked_domains"])
    db.bump_usage(tenant_id, "fetches", len(queries) + len(feeds))
    items = items[: s["max_items"]]
    _step(steps, "Discovery", len(items), "%d queries%s and %d feeds searched (last %d days); %d unique items fetched%s" % (
        len(queries), " focused on " + ", ".join(_type_label(t) for t in flt["types"]) if flt["types"] else "", len(feeds), s["lookback_days"], len(items),
        "; %d source errors" % len(errors) if errors else ""))
    # 2-3. Validation + scoring/strength (classification limited to the selected types)
    scoped = dict(tenant, config=dict(cfg, signals=dict(s, types=[t for t in s["types"] if not flt["types"] or t in flt["types"]] or flt["types"])))
    if progress:
        progress("Step 2/7 Validation: classifying %d items" % len(items))
    stats = {}
    stored, considered = ingest_items(scoped, items, user, progress, flt=flt, stats=stats, scan_id=scan_id)
    _step(steps, "Validation", considered - stats.get("not_relevant", 0), "%d new items checked (%d already known); %d not relevant to the client's ICP/offer%s" % (
        considered, stats.get("duplicates", 0), stats.get("not_relevant", 0), "" if not (flt["types"] or flt["strengths"]) else
        "; %d removed by type filter, %d by strength filter" % (stats.get("type_filtered", 0), stats.get("strength_filtered", 0))))
    by_strength = {}
    for x in stored:
        by_strength[x["strength"]] = by_strength.get(x["strength"], 0) + 1
    _step(steps, "Scoring & strength", len(stored), "%d signals classified and scored: %s" % (
        len(stored), ", ".join("%d %s" % (n, k) for k, n in sorted(by_strength.items())) or "none"))
    # 4. Account mapping
    if progress:
        progress("Step 4/7 Account mapping")
    accounts_touched, unmapped = set(), 0
    for sig in stored:
        acc = link_signal_to_account(tenant, sig)
        if acc:
            accounts_touched.add(acc["id"])
            _add_pipeline(tenant_id, sig["id"], "Account mapping", "Linked to account %s" % acc["name"])
        else:
            unmapped += 1
            _add_pipeline(tenant_id, sig["id"], "Account mapping", "Company could not be identified with confidence; left unlinked for an analyst")
    _step(steps, "Account mapping", len(accounts_touched), "%d accounts matched or created; %d signals without a confirmed company" % (len(accounts_touched), unmapped))
    # 5. Confidence (evidence quality) + confidence filter
    for aid in accounts_touched:
        refresh_confidence_for_account(tenant, aid)
    refresh_confidence_unlinked(tenant)
    kept, conf_filtered = [], 0
    for sig in stored:
        sig = db.get(tenant_id, sig["id"])
        cls = (sig.get("confidence") or {}).get("class", "Unverified")
        if _conf_allowed(flt, cls):
            kept.append(sig)
            _add_pipeline(tenant_id, sig["id"], "Evidence & confidence", "%s (evidence score %s). %s" % (
                cls, (sig.get("confidence") or {}).get("score"), "; ".join((sig.get("confidence") or {}).get("reasons", [])[:3])))
        else:
            conf_filtered += 1
            db.update(tenant_id, sig["id"], {"filtered_reason": "Confidence %s is outside the saved scan configuration" % cls}, status="filtered")
            _add_pipeline(tenant_id, sig["id"], "Evidence & confidence", "%s: outside the saved configuration (%s), set aside" % (cls, ", ".join(flt["confidence"])))
    _step(steps, "Evidence & confidence", len(kept), "%d signals with a source quote and evidence score kept%s" % (
        len(kept), "; %d set aside by the confidence filter" % conf_filtered if flt["confidence"] else ""))
    # 6. Opportunities
    if progress:
        progress("Step 6/7 Opportunity identification")
    opps, new_opp_ids = 0, []
    ranked = sorted(kept, key=lambda x: x["inference"]["relevance"], reverse=True)
    for sig in ranked:
        sig = db.get(tenant_id, sig["id"])
        if opps < 15 and sig["inference"]["relevance"] >= 40 and sig.get("account_id"):
            o = build_opportunity(tenant, sig, progress=progress)
            if o:
                opps += 1
                new_opp_ids.append(o["id"])
                _add_pipeline(tenant_id, sig["id"], "Opportunity", "Opportunity created with status “%s”: %s" % (o["status"], (o.get("rationale") or "")[:160]))
                continue
        _add_pipeline(tenant_id, sig["id"], "Opportunity", "No opportunity yet: %s" % (
            "company not linked to an account" if not sig.get("account_id") else "relevance below 40" if sig["inference"]["relevance"] < 40 else "already has one"))
    for aid in accounts_touched:
        score_account(tenant, aid)
    _step(steps, "Opportunity identification", opps, "%d opportunities created from %d kept signals; %d accounts rescored" % (opps, len(kept), len(accounts_touched)))
    # 7. Final outputs: intelligence briefs for human approval
    briefs = 0
    try:
        from . import delivery as D
        briefs = D.prepare_all(tenant, user)
        for oid in new_opp_ids:
            b = db.find_by_dedup(tenant_id, "brief", oid)
            o = db.get(tenant_id, oid)
            if b and o:
                for sid in o.get("signal_ids") or []:
                    _add_pipeline(tenant_id, sid, "Output", "Intelligence brief prepared and waiting in Human approval")
    except Exception as e:  # outputs must never break the scan
        errors.append("brief preparation: %s" % str(e)[:120])
    _step(steps, "Final output", briefs, "%d intelligence briefs prepared for Human approval" % briefs)
    db.audit(tenant_id, user, "scan", "signal", None, {"queries": len(queries), "fetched": len(items), "new_signals": len(stored), "kept": len(kept),
                                                       "filter": filter_label(flt), "errors": errors[:5]})
    cfg_now = db.get_tenant(tenant_id)["config"]
    cfg_now["signals"]["last_scan_at"] = time.time()
    db.save_tenant_config(tenant_id, cfg_now)
    ai_error = LAST_AI_ERROR.pop(tenant_id, None)
    mode = "rules" if (ai_error or not ai.has_ai()) else "ai"
    db.update(tenant_id, scan_id, {"steps": steps, "finished_at": time.time(), "signal_ids": [x["id"] for x in kept], "mode": mode,
                                   "set_aside_ids": [x["id"] for x in stored if x["id"] not in {k["id"] for k in kept}], "errors": errors[:10],
                                   "ai_fallback": ai_error}, status="done")
    return {"scan_id": scan_id, "fetched": len(items), "considered": considered, "new_signals": len(kept), "accounts": len(accounts_touched),
            "opportunities": opps, "briefs": briefs, "errors": errors[:10], "ai_fallback": ai_error, "mode": mode, "filter": filter_label(flt)}


# ---------------------------------------------------------------- Module 4: search confidence

def signal_confidence(signal, siblings):
    """Score one signal's evidence quality. Siblings = other signals on the same account."""
    auth = signal.get("authority", "standard")
    factors = {}
    factors["source_authority"] = {"regulator": 100, "major": 80, "first_party": 75}.get(auth, 45)
    age = days_ago(signal.get("published_at"))
    factors["freshness"] = 30 if age is None else (100 if age <= 7 else 80 if age <= 30 else 50 if age <= 90 else 20)
    others = [x for x in siblings if x["id"] != signal["id"] and x.get("publisher_domain") != signal.get("publisher_domain")]
    same_type = [x for x in others if x.get("type") == signal.get("type")]
    factors["cross_source"] = 100 if len(same_type) >= 2 else 75 if same_type else 50 if others else 25
    factors["relevance"] = int(signal.get("inference", {}).get("relevance", 0))
    complete = sum([bool(signal.get("company_in_source")), bool(signal.get("published_at")), bool(signal.get("source_url")),
                    bool(signal.get("facts", {}).get("evidence_quote"))])
    factors["completeness"] = complete * 25
    factors["extraction_reliability"] = 100 if signal.get("verified_by_human") else 70 if str(signal.get("extracted_by", "")).startswith("ai") else 40
    weights = {"source_authority": 25, "freshness": 15, "cross_source": 20, "relevance": 15, "completeness": 15, "extraction_reliability": 10}
    score = round(sum(factors[k] * w for k, w in weights.items()) / 100)
    if signal.get("human_conflict") or signal.get("conflict"):
        cls = "Conflicting evidence"
    elif signal.get("verified_by_human"):
        cls = "Verified"
    elif same_type and auth in ("regulator", "major") and signal.get("company_in_source"):
        cls = "Strongly supported"
    elif (others or auth in ("regulator", "major")) and signal.get("company_in_source"):
        cls = "Partially verified"
    else:
        cls = "Unverified"
    reasons = [
        "Source: %s (%s authority)" % (signal.get("publisher") or signal.get("publisher_domain"), auth),
        "Published %s" % ("date unknown" if age is None else "%d days ago" % age),
        "%d other independent source(s) on this account, %d of the same signal type" % (len(others), len(same_type)),
        "Company name %s" % ("confirmed in the source text" if signal.get("company_in_source") else "not confirmed (guessed or missing): needs verification"),
        "Extracted by %s" % ("a person" if signal.get("verified_by_human") else signal.get("extracted_by")),
    ]
    return {"score": score, "class": cls, "factors": factors, "reasons": reasons}


BAND_NEXT = {
    "Low": "Continue monitoring only. No outreach.",
    "Medium": "Enter signal-based nurture. Do not escalate to sales yet.",
    "High": "Escalate: identify decision makers and get human validation before any outreach.",
}


def account_band(signals):
    """Workbook 2b: directional confidence band from corroborating categories, recency and specificity."""
    recent = [s for s in signals if days_ago(s.get("published_at")) is not None and days_ago(s["published_at"]) <= 45]
    cats = {s["type"] for s in signals}
    specific = any(s.get("strength") == "Strong" for s in signals)
    if len(cats) >= 2 and recent and specific:
        band = "High"
    elif len(signals) >= 2 and recent:
        band = "Medium"
    else:
        band = "Low"
    latest = max([s.get("published_at") or 0 for s in signals] or [0])
    return {"band": band, "categories": len(cats), "recent_signals": len(recent), "specific": specific,
            "latest_signal_at": latest or None, "next_step": BAND_NEXT[band]}


def refresh_confidence_for_account(tenant, account_id):
    tid = tenant["id"]
    sigs = db.find(tid, "signal", account_id=account_id)
    for s in sigs:
        db.update(tid, s["id"], {"confidence": signal_confidence(s, sigs)})
    sigs = db.find(tid, "signal", account_id=account_id)
    band = account_band(sigs)
    acc = db.get(tid, account_id)
    if acc:
        validated = acc.get("search_confidence", {}).get("human_validated", False)
        band["human_validated"] = validated
        db.update(tid, account_id, {"search_confidence": band})


def refresh_confidence_unlinked(tenant):
    tid = tenant["id"]
    for s in db.find(tid, "signal", limit=1000):
        if not s.get("account_id"):
            db.update(tid, s["id"], {"confidence": signal_confidence(s, [s])})


# ---------------------------------------------------------------- Module 5: accounts

ECOSYSTEM_ROLES = ["End company", "Facility / site", "Operator / service provider", "Procurement path", "Incumbent vendor"]


# Client rule: never add brokers, service providers, stock management or fund management companies.
EXCLUDED_COMPANY_TERMS = ("broker", "brokerage", "stock management", "stock manager", "fund management", "fund manager", "service provider")


def is_excluded_company(name):
    n = (name or "").lower()
    return any(t in n for t in EXCLUDED_COMPANY_TERMS)


def get_or_create_account(tenant, name, origin="signal", website=""):
    key = norm_company(name)
    if not key or key in ("unidentified",):
        return None
    if is_excluded_company(name):
        return None
    data = {
        "name": name.strip(), "website": website, "origin": origin,
        "facts": {}, "field_sources": {}, "inference": {},
        "ecosystem": [{"role": r, "value": "To be verified", "source_url": "", "verified": False} for r in ECOSYSTEM_ROLES],
        "lists": [], "verification": "Unverified", "excluded": False,
    }
    acc, created = db.put(tenant["id"], "account", data, status="active", dedup_key=key)
    return acc


def link_signal_to_account(tenant, sig):
    if not sig.get("company") or sig["company"] == "Unidentified":
        return None
    acc = get_or_create_account(tenant, sig["company"])
    if not acc:
        return None
    db.update(tenant["id"], sig["id"], account_id=acc["id"])
    excl = [e.lower() for e in tenant["config"]["icp"]["exclusions"]]
    if any(e and e in acc["name"].lower() for e in excl):
        db.update(tenant["id"], acc["id"], {"excluded": True, "excluded_reason": "Matches an exclusion rule"})
    return acc


ENRICH_SYSTEM = """You extract company facts from the text of a company's own website for a B2B research platform.
Only report what the page text states. If the text does not state a field, return an empty string or empty list.
Return {"description": "", "industry": "", "headquarters": "", "employee_range": "", "revenue_range": "",
"business_model": "", "products_services": [], "technologies": [], "recent_developments": [],
"likely_challenges": [], "challenges_are_inference": true}.
likely_challenges is the only field where you may infer: base it on the page and the client's offer."""


def enrich_account(tenant_id, account_id, user=None, progress=None):
    tenant = db.get_tenant(tenant_id)
    acc = db.get(tenant_id, account_id, "account")
    if not acc:
        raise ValueError("Account not found")
    if not acc.get("website"):
        raise ValueError("Add the account's official website first (Accounts > Edit). The platform does not guess websites.")
    url = acc["website"] if acc["website"].startswith("http") else "https://" + acc["website"]
    if progress:
        progress("Fetching %s" % url)
    home = sources.fetch_page(url)
    db.bump_usage(tenant_id, "fetches")
    name_ok = any(t in (home["title"] + " " + home["text"][:3000]).lower() for t in norm_company(acc["name"]).split()[:2] if len(t) > 2)
    facts = {"site_title": home["title"], "meta_description": home["description"]}
    field_sources = {"site_title": home["url"], "meta_description": home["url"]}
    inference = dict(acc.get("inference") or {})
    if ai.has_ai():
        if progress:
            progress("Extracting company facts with AI")
        try:
            res, provider = ai.complete_json(tenant, ENRICH_SYSTEM + "\n\n" + ai.client_context(tenant["config"]),
                                             "Company: %s\nURL: %s\nPage text:\n%s" % (acc["name"], home["url"], home["text"][:12000]))
        except (ai.AIUnavailable, ai.AILimitReached) as e:
            res, provider = {}, None  # keep the facts read straight from the page
            if progress:
                progress("AI extraction unavailable (%s); saved page title and description only" % str(e)[:100])
        for k in ("description", "industry", "headquarters", "employee_range", "revenue_range", "business_model",
                  "products_services", "technologies", "recent_developments"):
            v = res.get(k)
            if v:
                facts[k] = v
                field_sources[k] = home["url"]
        if res.get("likely_challenges"):
            inference["challenges"] = res["likely_challenges"]
            inference["challenges_by"] = provider
    contacts_found = find_leaders_on_site(tenant, acc, home, progress)
    verification = "Website confirmed" if name_ok else "Website fetched, company name not confirmed on page"
    db.update(tenant_id, account_id, {"facts": dict(acc.get("facts") or {}, **facts), "field_sources": dict(acc.get("field_sources") or {}, **field_sources),
                                      "inference": inference, "website_verified": name_ok, "verification": verification,
                                      "enriched_at": time.time()})
    ecosystem = acc.get("ecosystem") or []
    if ecosystem and ecosystem[0]["role"] == "End company":
        ecosystem[0].update(value=acc["name"], source_url=home["url"], verified=name_ok)
        db.update(tenant_id, account_id, {"ecosystem": ecosystem})
    score_account(tenant, account_id)
    db.audit(tenant_id, user, "enrich", "account", account_id, {"url": home["url"], "contacts_found": contacts_found})
    return {"url": home["url"], "fields": len(facts), "contacts_found": contacts_found}


# ---------------------------------------------------------------- Module 6: decision makers

ROLE_PATTERNS = [
    ("economic_buyer", r"\b(ceo|chief executive|managing director|president|founder|coo|chief operating|cfo|chief financial|cio|chief information|chairman)\b"),
    ("decision_owner", r"\b(head of|vp|vice president|director)\b.*\b(operations|procurement|it|technology|infrastructure|finance|investment|engineering)\b"),
    ("influencer", r"\b(cto|chief technology|cdo|chief data|chief digital|architect|lead|principal|portfolio manager|head of engineering)\b"),
    ("approver", r"\b(risk|compliance|legal|ciso|security|audit)\b"),
    ("gatekeeper", r"\b(procurement|purchasing|vendor|sourcing)\b"),
]


def role_for_title(title):
    t = (title or "").lower()
    for role, pat in ROLE_PATTERNS:
        if re.search(pat, t):
            return role
    return "influencer"


LEADER_SYSTEM = """Extract the people named on this company web page with their job titles.
Only include a person if BOTH the name and the title appear in the text. Copy them exactly.
Return {"people": [{"name": "", "title": ""}]}. Return an empty list if none are listed."""


def find_leaders_on_site(tenant, acc, home, progress=None):
    """Allowed source per governance: the company's own leadership/team pages. Every name is checked against the page."""
    if not ai.has_ai():
        return 0
    found = 0
    for url in sources.leadership_pages(home)[:2]:
        try:
            page = sources.fetch_page(url)
        except Exception:
            continue
        if progress:
            progress("Reading leadership page %s" % url)
        try:
            res, provider = ai.complete_json(tenant, LEADER_SYSTEM, "URL: %s\n\n%s" % (url, page["text"][:12000]))
        except ai.AIUnavailable:
            break
        for p in (res.get("people") or [])[:25]:
            name, title = (p.get("name") or "").strip(), (p.get("title") or "").strip()
            if not name or not _in_text(name, page["text"]):
                continue  # drop anything the page does not contain
            from . import compliance
            if compliance.is_suppressed(tenant["id"], name, acc.get("name", "")):
                continue  # opted out / erased: never re-add
            data = {"name": name, "title": title, "department": "", "seniority": "", "role": role_for_title(title),
                    "profile_url": "", "email": "", "phone": "", "source_url": url, "source_type": "company_website",
                    "verified": False, "verification_note": "Name and title found on the company's own website; confirm current role before outreach.",
                    "region": "", "lawful_basis": ""}
            rec, created = db.put(tenant["id"], "contact", data, account_id=acc["id"], status="found",
                                  dedup_key=acc["id"] + ":" + norm_company(name))
            if created:
                found += 1
        if found:
            break
    return found


def committee_coverage(tenant, account_id):
    personas = tenant["config"]["personas"]
    contacts = db.find(tenant["id"], "contact", account_id=account_id)
    cov = []
    for p in personas:
        named = [c for c in contacts if c.get("role") == p["role"]]
        cov.append({"role": p["role"], "label": p.get("label", p["role"]), "titles": p.get("titles", []),
                    "named": len(named), "verified": sum(1 for c in named if c.get("verified")),
                    "status": "Verified contact" if any(c.get("verified") for c in named) else "Named, unverified" if named else "Role only"})
    return cov


# ---------------------------------------------------------------- Module 3: opportunities

OPP_SYSTEM = """You are the opportunity analyst. Given a verified buying signal about a target organisation, explain the
possible business opportunity for the client. Separate what the source says from what you infer.
Return {"what_happened": "facts only, from the signal", "why_it_matters": "", "business_problem": "",
"relevant_offer": "name one of the client's products/services", "why_buyer": "", "business_impact": "",
"recommended_approach": "", "status": "Strong opportunity|Possible|Watch|Not relevant",
"rationale": "plain-language reason for the status; say what is still unconfirmed", "open_questions": ["..."]}
Rules: Strong opportunity only when the event, scale and a likely need are all established by the evidence.
Do not use numeric scores. Do not invent facts about the organisation."""

OPP_STATUSES = ["Strong opportunity", "Possible", "Watch", "Not relevant"]


def _best_product(cfg, text):
    prods = cfg["company"]["products"]
    if not prods:
        return ""
    tt = tokens(text)
    return max(prods, key=lambda p: len(tokens(p["name"] + " " + p["description"]) & tt))["name"]


def build_opportunity(tenant, sig, progress=None, user=None):
    tid, cfg = tenant["id"], tenant["config"]
    if db.find_by_dedup(tid, "opportunity", sig["id"]):
        return None
    acc = db.get(tid, sig["account_id"]) if sig.get("account_id") else None
    brief, by = None, "rules"
    if ai.has_ai():
        try:
            prompt = ("Target organisation: %s\nSignal type: %s\nHeadline: %s\nSummary: %s\nPublisher: %s, date: %s\nSource: %s\n"
                      "Analyst note (inference): %s" % (sig["company"], sig["type_label"], sig["title"], sig["facts"].get("summary", ""),
                                                        sig["publisher"], _fmt_date(sig.get("published_at")), sig["source_url"],
                                                        sig["inference"].get("relevance_note", "")))
            brief, by = ai.complete_json(tenant, OPP_SYSTEM + "\n\n" + ai.client_context(cfg), prompt, effort="low")
        except (ai.AIUnavailable, ai.AILimitReached):
            brief = None
    if not brief:
        rel = sig["inference"]["relevance"]
        status = "Strong opportunity" if sig["strength"] == "Strong" and rel >= 70 else "Possible" if rel >= 45 else "Watch"
        brief = {
            "what_happened": sig["description"], "why_it_matters": "A %s event can create new requirements in the next 1-3 quarters." % sig["type_label"].lower(),
            "business_problem": "To be confirmed in discovery.", "relevant_offer": _best_product(cfg, sig["title"] + " " + sig["facts"].get("summary", "")),
            "why_buyer": "Matches the client's ICP signals (rule-based).", "business_impact": "To be confirmed.",
            "recommended_approach": "Verify the event and scale, then map the buying committee.",
            "status": status, "rationale": "Rule-based: signal strength %s, relevance %d. Scale and vendor involvement are not yet confirmed." % (sig["strength"], rel),
            "open_questions": ["Is the event confirmed by a second source?", "What is the scale and timeline?", "Who owns the decision?"],
        }
    if brief.get("status") not in OPP_STATUSES:
        brief["status"] = "Possible"
    data = dict(brief, company=sig["company"], signal_ids=[sig["id"]],
                evidence=[{"signal_id": sig["id"], "url": sig["source_url"], "quote": sig["facts"]["evidence_quote"],
                           "publisher": sig["publisher"], "date": sig.get("published_at")}],
                generated_by=by, owner="")
    rec, created = db.put(tid, "opportunity", data, account_id=sig.get("account_id"), parent_id=sig["id"],
                          status=brief["status"], dedup_key=sig["id"])
    db.update(tid, sig["id"], status="promoted")
    return rec if created else None


def _fmt_date(ts):
    return time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else "unknown"


# ---------------------------------------------------------------- Module 7: scoring

def _match_any(values, text):
    t = (text or "").lower()
    return [v for v in values if v and v.lower() in t]


def score_account(tenant, account_id):
    tid, cfg = tenant["id"], tenant["config"]
    acc = db.get(tid, account_id, "account")
    if not acc:
        return None
    sigs = db.find(tid, "signal", account_id=account_id)
    opps = db.find(tid, "opportunity", account_id=account_id)
    cov = committee_coverage(tenant, account_id)
    facts = acc.get("facts") or {}
    factors = {}

    # ICP fit
    if acc.get("excluded"):
        factors["icp_fit"] = (0, "Excluded: %s" % acc.get("excluded_reason", "exclusion rule"))
    else:
        profile = " ".join(str(facts.get(k, "")) for k in ("industry", "description", "headquarters", "business_model"))
        profile += " " + " ".join(s["title"] + " " + s["facts"].get("summary", "") for s in sigs[:5])
        ind = _match_any(cfg["icp"]["industries"], profile)
        reg = _match_any(cfg["icp"]["regions"] + cfg["icp"]["countries"], profile)
        pts = 30 + (40 if ind else 0) + (30 if reg else 0)
        if not cfg["icp"]["industries"]:
            pts = max(pts, 60)
        why = "Industry %s; region %s" % (("matches " + ", ".join(ind)) if ind else "not confirmed",
                                          ("matches " + ", ".join(reg)) if reg else "not confirmed")
        factors["icp_fit"] = (min(pts, 100), why + ("" if acc.get("enriched_at") else " (account not yet enriched)"))

    rels = [s["inference"]["relevance"] for s in sigs]
    factors["account_relevance"] = (round(sum(rels) / len(rels)) if rels else 0,
                                    "Average relevance of %d signal(s) to the client's offer (AI or rule inference)" % len(rels))
    if sigs:
        top = max(C.STRENGTH_POINTS.get(s["strength"], 25) for s in sigs)
        bonus = min(20, 10 * (len({s['type'] for s in sigs}) - 1))
        factors["signal_strength"] = (min(100, top + bonus), "Strongest signal: %s; %d signal type(s)" % (
            max(sigs, key=lambda s: C.STRENGTH_POINTS.get(s["strength"], 0))["strength"], len({s['type'] for s in sigs})))
    else:
        factors["signal_strength"] = (0, "No signals yet")
    opp_pts = {"Strong opportunity": 100, "Possible": 60, "Watch": 30, "Not relevant": 0}
    if opps:
        best = max(opps, key=lambda o: opp_pts.get(o["status"], 0))
        factors["opportunity_relevance"] = (opp_pts.get(best["status"], 0), "Best opportunity status: %s" % best["status"])
    else:
        factors["opportunity_relevance"] = (0, "No qualified opportunity yet")
    verified_roles = sum(1 for c in cov if c["verified"])
    named_roles = sum(1 for c in cov if c["named"])
    n = max(1, len(cov))
    factors["decision_maker_relevance"] = (round(100 * (verified_roles + 0.5 * (named_roles - verified_roles)) / n),
                                           "%d of %d committee roles named, %d verified" % (named_roles, len(cov), verified_roles))
    conf = [s.get("confidence", {}).get("score", 0) for s in sigs]
    factors["source_confidence"] = (max(conf) if conf else 0, "Best evidence-quality score across signals (see Search Confidence)")
    latest = max([s.get("published_at") or 0 for s in sigs] or [0])
    age = days_ago(latest) if latest else None
    factors["timing"] = (0 if age is None else 100 if age <= 14 else 80 if age <= 30 else 55 if age <= 60 else 30 if age <= 120 else 10,
                         "Latest signal %s" % ("none" if age is None else "%d days ago" % age))

    weights = cfg["scoring"]["weights"]
    breakdown, total = [], 0.0
    for k, w in weights.items():
        pts, why = factors.get(k, (0, ""))
        contrib = pts * w / 100.0
        total += contrib
        breakdown.append({"key": k, "label": C.WEIGHT_LABELS[k], "weight": w, "factor": pts, "points": round(contrib, 1), "reason": why})
    total = round(total)
    tiers = cfg["scoring"]["tiers"]
    tier = "Hot" if total >= tiers["hot"] else "High" if total >= tiers["high"] else "Medium" if total >= tiers["medium"] else "Nurture"
    sla = cfg["scoring"]["sla"].get(tier.lower(), "")
    # Governance gate: Hot requires corroborated evidence, not just a high number.
    gate = ""
    if tier == "Hot" and acc.get("search_confidence", {}).get("band") != "High":
        tier, gate = "High", "Capped at High: search confidence band is not High yet."
    score = {"total": total, "tier": tier, "sla": sla, "breakdown": breakdown, "gate": gate, "scored_at": time.time()}
    db.update(tid, account_id, {"score": score})
    for lead in db.find(tid, "lead", account_id=account_id):  # keep lead cards and exports in step with the account
        if lead.get("icp_score") != total or lead.get("tier") != tier:
            db.update(tid, lead["id"], {"icp_score": total, "tier": tier})
    return score


def rescore_all(tenant):
    for a in db.find(tenant["id"], "account", limit=2000):
        score_account(tenant, a["id"])
