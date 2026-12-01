"""Per-client GTM configuration: defaults, normalisation, and validation.

Nothing here is specific to one client. Defaults follow the EvolvWorks AI GTM workbook.
"""
import copy
import re

SIGNAL_TYPES = [
    {"key": "funding", "label": "Funding & investment", "default_strength": "Strong",
     "keywords": ["raises", "funding", "series a", "series b", "series c", "investment", "capex", "invests", "ipo", "fundraise"]},
    {"key": "leadership", "label": "Executive appointment / leadership change", "default_strength": "Medium",
     "keywords": ["appoints", "appointed", "names", "new ceo", "new cio", "new cto", "joins as", "steps down", "elevated", "chief"]},
    {"key": "expansion", "label": "Expansion / new market entry", "default_strength": "Strong",
     "keywords": ["expands", "expansion", "new office", "new plant", "new facility", "opens", "enters", "launches operations", "gcc", "data centre", "data center", "warehouse"]},
    {"key": "hiring", "label": "Hiring activity", "default_strength": "Medium",
     "keywords": ["hiring", "to hire", "jobs", "recruit", "headcount", "workforce"]},
    {"key": "technology", "label": "Technology adoption / digital transformation", "default_strength": "Medium",
     "keywords": ["digital transformation", "adopts", "migrates", "cloud", "ai platform", "generative ai", "genai", "erp", "modernis", "moderniz", "automation"]},
    {"key": "product", "label": "Product launch", "default_strength": "Medium",
     "keywords": ["launches", "unveils", "introduces", "rolls out", "new product"]},
    {"key": "mna", "label": "Merger / acquisition", "default_strength": "Strong",
     "keywords": ["acquire", "acquisition", "merger", "merges", "buyout", "stake", "takeover", "consortium"]},
    {"key": "regulatory", "label": "Regulatory change / registration", "default_strength": "Strong",
     "keywords": ["sebi", "rbi", "regulator", "regulation", "licence", "license", "approval", "registered", "compliance", "circular", "framework"]},
    {"key": "initiative", "label": "New strategic initiative", "default_strength": "Medium",
     "keywords": ["strategy", "strategic", "partnership", "partners with", "initiative", "programme", "program", "mou"]},
    {"key": "vendor_change", "label": "Vendor replacement opportunity", "default_strength": "Strong",
     "keywords": ["switch", "replaces", "replacement", "terminates contract", "rfp", "tender", "rfq", "custodian change", "new vendor"]},
]

STRENGTH_POINTS = {"Strong": 100, "Medium": 60, "Weak": 25}

DEFAULT_WEIGHTS = {
    "icp_fit": 20, "account_relevance": 10, "signal_strength": 20, "opportunity_relevance": 15,
    "decision_maker_relevance": 10, "source_confidence": 10, "timing": 15,
}
WEIGHT_LABELS = {
    "icp_fit": "ICP fit", "account_relevance": "Account relevance", "signal_strength": "Buying signal strength",
    "opportunity_relevance": "Opportunity relevance", "decision_maker_relevance": "Decision-maker relevance",
    "source_confidence": "Source confidence", "timing": "Timing and intent",
}

DEFAULT_PERSONAS = [
    {"role": "economic_buyer", "label": "Economic buyer", "titles": ["CEO", "COO", "CFO", "CIO"], "concern": "Gives the final decision",
     "outreach_rule": "Senior seller, short and specific"},
    {"role": "decision_owner", "label": "Decision owner", "titles": ["Head of Operations", "Head of Procurement"], "concern": "Runs the selection",
     "outreach_rule": "Share evidence and a use case"},
    {"role": "influencer", "label": "Influencer", "titles": ["Technical lead", "Programme lead"], "concern": "Shapes the requirement",
     "outreach_rule": "Share a useful resource, no pitch"},
    {"role": "approver", "label": "Approver", "titles": ["Head of Risk", "Head of Compliance"], "concern": "Signs off compliance and data rules",
     "outreach_rule": "Lead with the compliance angle"},
    {"role": "gatekeeper", "label": "Gatekeeper", "titles": ["Vendor onboarding lead", "Procurement manager"], "concern": "Controls the onboarding route",
     "outreach_rule": "Ask how vendors get onboarded"},
]

DISCOVERY_QUESTIONS = [
    "What has changed for your team this year?",
    "Who else is involved in this decision?",
    "What is your timeline?",
    "How do you handle this today, and with which provider?",
    "What would make this a priority for you?",
]


def default_config(name="", website=""):
    return {
        "company": {"name": name, "website": website, "value_prop": "", "products": [], "competitors": []},
        "icp": {"industries": [], "regions": [], "countries": [], "company_size": "", "revenue": "",
                "description": "", "exclusions": []},
        "personas": copy.deepcopy(DEFAULT_PERSONAS),
        "objectives": {"business": [], "sales_targets": {"qualified_leads": 0, "meetings": 0, "period": "90 days"}},
        "channels": {"preferred": ["linkedin", "email"],
                     "regions": [{"region": "Default", "email_allowed": True, "linkedin_allowed": True, "notes": "Confirm the lawful basis with client legal"}]},
        "signals": {"types": [t["key"] for t in SIGNAL_TYPES], "queries": [], "feeds": [], "news_regions": ["GLOBAL"],
                    "lookback_days": 30, "max_items": 60},
        "scoring": {"weights": dict(DEFAULT_WEIGHTS), "tiers": {"hot": 85, "high": 70, "medium": 50},
                    "sla": {"hot": "Senior seller contacts within 24 hours", "high": "Personalised sequence within 48 hours",
                            "medium": "Targeted nurture with lead magnets", "nurture": "Keep on signal watch"}},
        "governance": {"require_approval": True, "ai_provider": "auto", "claude_model": "", "openai_model": "",
                       "monthly_ai_limit": 500, "retention_days": 365, "blocked_domains": [],
                       "no_personal_social_scraping": True},
        "research_instructions": "",
        "discovery_questions": list(DISCOVERY_QUESTIONS),
    }


def _list(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[\n,;]", v) if x.strip()]
    return []


def normalise(cfg):
    """Merge onto defaults and coerce types, so partial or AI-generated configs are safe to store."""
    base = default_config()
    cfg = cfg or {}
    for k, v in cfg.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k].update(v)
        else:
            base[k] = v
    c, icp = base["company"], base["icp"]
    c["competitors"] = _list(c.get("competitors"))
    prods = []
    for p in c.get("products") or []:
        if isinstance(p, str):
            p = {"name": p, "description": ""}
        if p.get("name"):
            prods.append({"name": str(p["name"]), "description": str(p.get("description", ""))})
    c["products"] = prods
    for k in ("industries", "regions", "countries", "exclusions"):
        icp[k] = _list(icp.get(k))
    base["objectives"]["business"] = _list(base["objectives"].get("business"))
    s = base["signals"]
    s["queries"] = _list(s.get("queries"))
    s["feeds"] = [f for f in _list(s.get("feeds")) if f.startswith("http")]
    s["news_regions"] = _list(s.get("news_regions")) or ["GLOBAL"]
    s["lookback_days"] = max(1, min(int(s.get("lookback_days") or 30), 365))
    s["max_items"] = max(5, min(int(s.get("max_items") or 60), 200))
    w = base["scoring"]["weights"]
    for k in DEFAULT_WEIGHTS:
        w[k] = max(0, int(w.get(k) or 0))
    base["scoring"]["weights"] = {k: w[k] for k in DEFAULT_WEIGHTS}
    g = base["governance"]
    g["blocked_domains"] = _list(g.get("blocked_domains"))
    g["no_personal_social_scraping"] = True  # not optional
    base["discovery_questions"] = _list(base.get("discovery_questions")) or list(DISCOVERY_QUESTIONS)
    return base


def validate(cfg):
    issues = []
    total = sum(cfg["scoring"]["weights"].values())
    if total != 100:
        issues.append("Scoring weights add up to %d; they must total 100." % total)
    t = cfg["scoring"]["tiers"]
    if not (t["hot"] > t["high"] > t["medium"] > 0):
        issues.append("Tier thresholds must be Hot > High > Medium > 0.")
    if not cfg["company"].get("name"):
        issues.append("Company name is required.")
    return issues


def setup_completeness(cfg):
    checks = [
        ("Company and website", bool(cfg["company"].get("name") and cfg["company"].get("website"))),
        ("Value proposition", bool(cfg["company"].get("value_prop"))),
        ("Products or services", bool(cfg["company"].get("products"))),
        ("Target industries", bool(cfg["icp"].get("industries"))),
        ("Target regions", bool(cfg["icp"].get("regions"))),
        ("Buyer personas", bool(cfg.get("personas"))),
        ("Signal search queries or feeds", bool(cfg["signals"].get("queries") or cfg["signals"].get("feeds"))),
        ("Outreach channel rules", bool(cfg["channels"].get("regions"))),
        ("Scoring weights total 100", sum(cfg["scoring"]["weights"].values()) == 100),
    ]
    return [{"item": a, "done": b} for a, b in checks]


def derived_queries(cfg):
    """If the client gave no explicit queries, build them from industries x signal keywords."""
    if cfg["signals"]["queries"]:
        return cfg["signals"]["queries"]
    inds = cfg["icp"]["industries"][:4] or ["company"]
    regions = cfg["icp"]["regions"][:2]
    out = []
    for ind in inds:
        r = (" " + regions[0]) if regions else ""
        out += ['"%s"%s expansion OR funding OR acquisition' % (ind, r), '"%s"%s appoints chief' % (ind, r)]
    return out[:8]


# Large funds and sovereign / global investors. Their deals are kept as "Market moves"
# (what they invest in across Indian entities) and never become Opportunities.
LARGE_FUND_NAMES = [
    "temasek", "gic", "tpg", "newquest", "blackstone", "kkr", "brookfield", "apollo", "carlyle",
    "bain capital", "general atlantic", "warburg pincus", "eqt", "cvc", "everstone", "ivanhoe cambridge",
    "capitaland", "blackrock", "pimco", "softbank vision", "abu dhabi investment authority", "adia",
    "mubadala", "pif", "cpp investments", "cppib", "norges", "canada pension", "tiger global",
]


def is_large_fund(name):
    """True when the organisation name matches a large fund or global investor (whole words, case-insensitive)."""
    text = " " + re.sub(r"[^a-z0-9]+", " ", (name or "").lower()) + " "
    return any(" %s " % n in text for n in LARGE_FUND_NAMES)
