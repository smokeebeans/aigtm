"""AIGTM_Kotak_Framework rules: the six intelligence modules, their approval gates and source rules.

Pure logic with no database or cloud dependency, so the rules can be tested on their own and
called from the API before any record is written. Source of truth: the "AIGTM_Kotak_Framework"
sheet (Executive Summary and each module tab).
"""
from dataclasses import dataclass, field
from urllib.parse import urlparse

LIVE, LOCKED, FUTURE = "live", "locked", "future"

# Approvals that must be recorded (by Kotak, in writing) before a module's gated work may start.
APPROVAL_POLICY = "kotak_written_policy"          # Tab 2 #9
APPROVAL_PAID_SOURCE = "kotak_paid_source"        # Tab 3 #8
APPROVAL_TARGET_LIST = "kotak_target_list"        # Tab 4 #9
APPROVAL_EXEC_LIST = "kotak_exec_list"            # Tab 5 #7
APPROVAL_ACTIVATE = "kotak_activation"            # Tabs 3 and 6 are "Future - not activated"

INDIA_EXPOSURE_VALUES = ("Yes", "No", "Unknown")  # Tab 4 #3: unavailable info is Unknown, never No
PRIORITY_VALUES = ("Priority 1", "Priority 2", "Priority 3")  # Tab 4 #6
SOURCE_TYPES = ("regulator", "aggregator", "exchange", "company", "news", "reference")
ACCESS_METHODS = ("public_web", "official_api", "download", "manual")  # no scraping of LinkedIn
EXCHANGE_DOMAINS = ("nseindia.com", "bseindia.com")  # Tab 6 #8: official disclosures only


@dataclass(frozen=True)
class Module:
    number: int
    key: str
    name: str
    state: str                       # live | locked | future
    gate: str = ""                   # approval required before gated work starts
    gated_actions: tuple = ()        # actions that need the gate


MODULES = {
    m.number: m for m in [
        Module(1, "global_custody", "New Global Fund & India Custody Intelligence", LIVE),
        Module(2, "client_nurture", "Client Nurture & Persona-Based Relationship Building", LOCKED,
               APPROVAL_POLICY, ("collect", "brief", "engagement")),
        Module(3, "india_formation", "India Trust & Fund Formation Intelligence", FUTURE,
               APPROVAL_ACTIVATE, ("collect", "emerging_flag")),
        Module(4, "broad_reach", "Broad Reach: 500–1,000 Funds", LIVE,
               APPROVAL_TARGET_LIST, ("outreach",)),
        Module(5, "senior_movement", "Senior Movement Intelligence", LIVE,
               APPROVAL_EXEC_LIST, ("track",)),
        Module(6, "bulk_block_deals", "Bulk & Block Deal Intelligence", FUTURE,
               APPROVAL_ACTIVATE, ("signal",)),
    ]
}


@dataclass
class Decision:
    allowed: bool
    reason: str


def can_run(module_number, action, approvals=(), paid_source=False):
    """Decide whether `action` may run for a module, given the approvals recorded so far."""
    m = MODULES.get(module_number)
    if m is None:
        return Decision(False, "unknown module")
    approvals = set(approvals)
    if m.state == FUTURE and APPROVAL_ACTIVATE not in approvals:
        return Decision(False, f"Tab {m.number} is future and not activated")
    if m.state == LOCKED and m.gate not in approvals:
        return Decision(False, f"Tab {m.number} is locked until written Kotak approval ({m.gate})")
    if action in m.gated_actions and m.gate and m.gate not in approvals:
        return Decision(False, f"{action} needs approval {m.gate}")
    if paid_source and APPROVAL_PAID_SOURCE not in approvals:
        return Decision(False, "paid sources need Kotak approval")
    return Decision(True, "ok")


def check_source(source):
    """Validate a source-register row. Returns a list of problems (empty if valid)."""
    problems = []
    url = (source.get("url") or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        problems.append("url must be an absolute http(s) URL")
    if not source.get("jurisdiction"):
        problems.append("jurisdiction is required")
    if source.get("source_type") not in SOURCE_TYPES:
        problems.append("source_type must be one of " + ", ".join(SOURCE_TYPES))
    if source.get("access_method") not in ACCESS_METHODS:
        problems.append("access_method must be one of " + ", ".join(ACCESS_METHODS))
    if source.get("free_or_paid") not in ("free", "paid"):
        problems.append("free_or_paid must be free or paid")
    if "linkedin.com" in parsed.netloc.lower() and source.get("access_method") != "manual":
        problems.append("LinkedIn may only be used by manual access, not automated collection")
    return problems


def check_exchange_disclosure(signal):
    """Tab 6: a deal signal needs an official NSE/BSE disclosure URL and a transaction date."""
    problems = []
    host = urlparse(signal.get("disclosure_url") or "").netloc.lower()
    if not any(host == d or host.endswith("." + d) for d in EXCHANGE_DOMAINS):
        problems.append("disclosure_url must be an NSE or BSE disclosure")
    if not signal.get("transaction_date"):
        problems.append("transaction_date is required")
    if not signal.get("buyer") and not signal.get("seller"):
        problems.append("buyer or seller must be disclosed")
    return problems


def check_fund_profile(profile):
    """Tab 4: validate the India exposure and priority values before a fund can be ranked."""
    problems = []
    if profile.get("india_exposure") not in INDIA_EXPOSURE_VALUES:
        problems.append("india_exposure must be Yes, No or Unknown")
    if profile.get("priority") and profile.get("priority") not in PRIORITY_VALUES:
        problems.append("priority must be Priority 1, 2 or 3")
    return problems


def emerging_status(fund):
    """Tab 3 #6: unconfirmed opportunities are Emerging. Only a verified registration can be Launched."""
    if fund.get("registration_verified") and fund.get("registration_source_url"):
        return "Launched"
    return "Emerging"


def module_summary(approvals=()):
    """Status of every module for the dashboard header."""
    out = []
    for m in MODULES.values():
        d = can_run(m.number, "view", approvals)
        out.append({"number": m.number, "key": m.key, "name": m.name, "state": m.state,
                    "gate": m.gate, "gate_recorded": m.gate in set(approvals), "view_allowed": d.allowed,
                    "note": d.reason})
    return out
