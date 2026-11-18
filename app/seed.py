"""Sample workspaces for demos. They are ordinary tenants made from data, not code paths:
edit or delete them like any client. Set AIGTM_SEED_SAMPLES=0 to skip.

No sample signals, accounts or people are invented. On first start each sample workspace
runs a live scan, so every record in a demo comes from a real, linked public source.
"""
import os
import secrets

from . import auth, config as C, db

SAMPLES = [
    {
        "name": "Custody Services: BFSI demo",
        "company": {"name": "Kotak Custody Services", "website": "https://www.kotak.com",
                    "value_prop": "India custody and fund services for foreign portfolio investors, with on-the-ground market and regulatory expertise.",
                    "products": [{"name": "FPI custody", "description": "Custody, clearing and settlement for foreign portfolio investors in India"},
                                 {"name": "Fund services", "description": "Fund accounting, administration and compliance set-up for new funds"},
                                 {"name": "GIFT City custody", "description": "Custody for funds and entities set up in GIFT City IFSC"}],
                    "competitors": []},
        "icp": {"industries": ["asset management", "hedge fund", "family office", "pension fund", "sovereign wealth", "private equity"],
                "regions": ["India", "Singapore", "Hong Kong", "United Kingdom", "United States", "UAE", "Mauritius"],
                "description": "Global and Asia-focused funds with a live or emerging India allocation.",
                "exclusions": []},
        "personas": [
            {"role": "economic_buyer", "label": "Economic buyer", "titles": ["CIO", "COO", "Head of Asia"], "concern": "Market access and cost", "outreach_rule": "Senior RM, short and specific"},
            {"role": "decision_owner", "label": "Decision owner", "titles": ["Head of Operations", "Head of Investment Operations"], "concern": "Settlement and onboarding", "outreach_rule": "Share an onboarding checklist"},
            {"role": "influencer", "label": "Influencer", "titles": ["Portfolio Manager", "Head of Emerging Markets"], "concern": "India exposure", "outreach_rule": "Share India market insight, no pitch"},
            {"role": "approver", "label": "Approver", "titles": ["Head of Compliance", "Head of Risk"], "concern": "Regulatory compliance", "outreach_rule": "Lead with SEBI compliance"},
            {"role": "gatekeeper", "label": "Gatekeeper", "titles": ["Vendor onboarding", "Procurement"], "concern": "Due diligence route", "outreach_rule": "Ask how custodians get onboarded"},
        ],
        "objectives": {"business": ["Win new FPI custody mandates", "Catch new India-focused funds early"],
                       "sales_targets": {"qualified_leads": 20, "meetings": 12, "period": "90 days"}},
        "channels": {"preferred": ["linkedin", "email"], "regions": [
            {"region": "Europe / Switzerland", "email_allowed": False, "linkedin_allowed": True, "notes": "GDPR: LinkedIn and lead magnets only unless consent exists"},
            {"region": "Default", "email_allowed": True, "linkedin_allowed": True, "notes": "Confirm lawful basis with client legal"}]},
        "signals": {"queries": ["foreign portfolio investor India allocation", "fund launches India strategy", "GIFT City fund launch",
                                "SEBI FPI framework", "custodian appointed India fund", "family office India investment", "appoints head of India fund"],
                    "feeds": ["https://www.sebi.gov.in/sebirss.xml", "https://www.livemint.com/rss/markets",
                              "https://www.business-standard.com/rss/markets-106.rss"],
                    "news_regions": ["IN", "SG", "GB"], "lookback_days": 30, "max_items": 60},
        "research_instructions": "A signal must be a dated event showing India interest or a custody change. AUM or licence type is context, never a trigger.",
    },
    {
        "name": "Mid-Market Compute: Tech demo",
        "company": {"name": "AMD India", "website": "https://www.amd.com",
                    "value_prop": "High-performance, efficient compute from data centre to AI PCs for growing Indian enterprises.",
                    "products": [{"name": "Data Center Compute", "description": "EPYC server refresh, virtualization, private cloud and compute economics"},
                                 {"name": "Enterprise AI & HPC", "description": "GenAI inference and training, model serving, AI platforms and HPC"},
                                 {"name": "Commercial Client & AI PCs", "description": "AI-PC transition, laptop and desktop fleet refresh, endpoint manageability"}],
                    "competitors": []},
        "icp": {"industries": ["BFSI", "manufacturing", "IT services", "healthcare", "retail", "pharma", "logistics", "education"],
                "regions": ["India"], "company_size": "250-1500 employees",
                "description": "Indian mid-market organisations; named and strategic accounts owned by sales are excluded.", "exclusions": []},
        "objectives": {"business": ["Build an always-on mid-market opportunity engine", "Hand sales-ready opportunities to AMD sellers"],
                       "sales_targets": {"qualified_leads": 90, "meetings": 40, "period": "6 months"}},
        "signals": {"queries": ["Indian company data centre expansion", "India enterprise generative AI platform launch", "appoints CIO India company",
                                "new GCC India opens centre", "India company private cloud migration", "Indian firm raises funding expansion technology"],
                    "feeds": ["https://economictimes.indiatimes.com/tech/rssfeeds/13357270.cms"],
                    "news_regions": ["IN"], "lookback_days": 30, "max_items": 60},
        "research_instructions": "Map each trigger to one AMD motion: AI investment to Enterprise AI & HPC, infrastructure modernization to Data Center Compute, workforce or endpoint change to AI PCs.",
    },
    {
        "name": "Devices & Handover: PC demo",
        "company": {"name": "Lenovo India", "website": "https://www.lenovo.com/in",
                    "value_prop": "Smarter devices, infrastructure and services for growing workforces, with fast, fully-briefed sales follow-up.",
                    "products": [{"name": "Device fleet", "description": "ThinkPad and ThinkCentre laptops and desktops for new offices and refresh programmes"},
                                 {"name": "Infrastructure", "description": "ThinkSystem servers and storage for new sites and data centres"},
                                 {"name": "Device as a Service", "description": "Managed device lifecycle, deployment and support"}],
                    "competitors": []},
        "icp": {"industries": ["IT services", "GCC", "BFSI", "education", "healthcare", "manufacturing"], "regions": ["India"],
                "company_size": "500+ employees", "description": "Organisations opening offices, hiring at scale, or refreshing endpoints.", "exclusions": []},
        "objectives": {"business": ["Speed up lead handover to sales with complete context"],
                       "sales_targets": {"qualified_leads": 30, "meetings": 15, "period": "90 days"}},
        "signals": {"queries": ["company opens new office India employees", "GCC India expansion hiring", "India enterprise laptop refresh",
                                "new campus India IT company", "India hiring drive thousands employees"],
                    "news_regions": ["IN"], "lookback_days": 30, "max_items": 50},
        "scoring": {"tiers": {"hot": 85, "high": 70, "medium": 50}},
    },
]


def ensure_seed():
    if os.environ.get("AIGTM_SEED_SAMPLES", "1") != "1":
        return
    if db.one("SELECT id FROM tenants WHERE is_sample=1"):
        return
    email = os.environ.get("DEMO_EMAIL", "demo@aigtm.local").lower()
    pw = os.environ.get("DEMO_PASSWORD")
    u = db.one("SELECT id FROM users WHERE email=?", (email,))
    if not u:
        if not pw:
            pw = secrets.token_urlsafe(10)
            path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "demo-credentials.txt")
            with open(path, "w") as f:
                f.write("Demo login for the sample workspaces\nemail: %s\npassword: %s\n(Set DEMO_PASSWORD to choose your own.)\n" % (email, pw))
            print("[aigtm] Demo user created. Credentials written to demo-credentials.txt")
        uid = auth.create_user(email, "Demo presenter", pw)
    else:
        uid = u["id"]
    created = []
    for s in SAMPLES:
        cfg = C.normalise({k: v for k, v in s.items() if k != "name"})
        slug = s["name"].lower().replace(":", "").replace("&", "and").replace(" ", "-")
        tid = db.create_tenant(s["name"], slug, cfg, is_sample=True)
        auth.add_member(uid, tid, "owner")
        created.append(tid)
    if os.environ.get("AIGTM_SEED_SCAN", "1") == "1":
        from . import intelligence, jobs
        for tid in created:
            jobs.start(tid, "scan", intelligence.run_scan, tid, None)
