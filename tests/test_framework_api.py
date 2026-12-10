"""End-to-end tests for the framework API against a throwaway database:
   DEMO_PASSWORD=TestPass-123456 python -m pytest tests/test_framework_api.py -q"""
import os, sys, tempfile

os.environ.setdefault("AIGTM_DB", os.path.join(tempfile.mkdtemp(), "framework_api_test.db"))
os.environ.setdefault("DEMO_PASSWORD", "TestPass-123456")
os.environ.setdefault("AIGTM_SEED_SAMPLES", "1")
if not os.environ.get("AIGTM_JOURNAL_KEY"):
    from cryptography.fernet import Fernet
    os.environ["AIGTM_JOURNAL_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

EMAIL = "demo@aigtm.local"
PW = os.environ["DEMO_PASSWORD"]
H = {"x-aigtm": "1"}


def client():
    c = TestClient(app)
    c.__enter__()
    r = c.post("/api/auth/login", json={"email": EMAIL, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


C = client()

GOOD_SOURCE = {"name": "SEBI", "url": "https://www.sebi.gov.in/", "jurisdiction": "India",
               "source_type": "regulator", "access_method": "public_web", "free_or_paid": "free"}
GOOD_DEAL = {"security": "ABC Ltd", "exchange": "NSE", "deal_type": "bulk", "buyer": "Fund A",
             "transaction_date": "2026-12-01", "disclosure_url": "https://www.nseindia.com/disclosure/1",
             "screenshot_ref": "ss-6-001", "rm_owner": "RM One"}
GOOD_FUND = {"name": "Fund X", "jurisdiction": "UK", "pipeline": "global_fund", "rm_owner": "RM One",
             "india_exposure": "Unknown"}
GOOD_MOVE = {"name": "Jane Doe", "designation": "CIO", "fund": "Fund X", "movement_type": "appointment",
             "new_designation": "CIO", "announcement_date": "2026-12-02", "verification_status": "verified",
             "source_url": "https://example.com/news", "screenshot_ref": "ss-5-001", "rm_owner": "RM One"}


def approve(gate):
    return C.post("/api/framework/approvals", json={"gate": gate, "evidence": "letter-" + gate}, headers=H)


def test_modules_endpoint_reports_locked_and_future():
    rows = {m["number"]: m for m in C.get("/api/framework/modules", headers=H).json()["modules"]}
    assert rows[2]["view_allowed"] is False
    assert rows[3]["view_allowed"] is False
    assert rows[1]["view_allowed"] is True


def test_client_nurture_blocked_until_approval_recorded():
    r = C.post("/api/framework/check", json={"module": 2, "action": "collect"}, headers=H).json()
    assert r["allowed"] is False
    assert approve("kotak_written_policy").status_code == 200
    r = C.post("/api/framework/check", json={"module": 2, "action": "collect"}, headers=H).json()
    assert r["allowed"] is True


def test_approval_needs_evidence_and_known_gate():
    r = C.post("/api/framework/approvals", json={"gate": "kotak_written_policy", "evidence": ""}, headers=H)
    assert r.status_code == 400
    r = C.post("/api/framework/approvals", json={"gate": "made_up", "evidence": "x"}, headers=H)
    assert r.status_code == 400


def test_source_rules_enforced_on_write():
    bad = dict(GOOD_SOURCE, url="https://www.linkedin.com/in/x", access_method="public_web")
    assert C.post("/api/framework/sources", json=bad, headers=H).status_code == 400
    r = C.post("/api/framework/sources", json=GOOD_SOURCE, headers=H)
    assert r.status_code == 200 and r.json()["created"] is True
    again = C.post("/api/framework/sources", json=GOOD_SOURCE, headers=H).json()
    assert again["created"] is False  # same URL is not stored twice


def test_fund_india_exposure_must_be_explicit():
    r = C.post("/api/framework/funds", json=dict(GOOD_FUND, india_exposure="Maybe"), headers=H)
    assert r.status_code == 400
    r = C.post("/api/framework/funds", json=GOOD_FUND, headers=H)
    assert r.status_code == 200


def test_fund_needs_pipeline_and_rm_owner():
    assert C.post("/api/framework/funds", json=dict(GOOD_FUND, pipeline="other"), headers=H).status_code == 400
    assert C.post("/api/framework/funds", json=dict(GOOD_FUND, rm_owner=""), headers=H).status_code == 400


def test_verified_fund_needs_registration_and_source():
    body = dict(GOOD_FUND, name="Fund V", verification_status="verified")
    assert C.post("/api/framework/funds", json=body, headers=H).status_code == 400
    body2 = dict(body, registration_number="LU-123", source_url="https://edesk.apps.cssf.lu/x")
    assert C.post("/api/framework/funds", json=body2, headers=H).status_code == 200


def test_priority_fund_needs_linkedin_snapshot():
    base = dict(GOOD_FUND, name="Fund P", tab="4", priority="Priority 1")
    assert C.post("/api/framework/funds", json=base, headers=H).status_code == 400
    full = dict(base, linkedin_url="https://www.linkedin.com/in/someone", screenshot_ref="ss-4-001",
                linkedin_message="Hello", email_draft="Dear")
    assert C.post("/api/framework/funds", json=full, headers=H).status_code == 200


def test_executives_need_list_approval():
    assert C.post("/api/framework/executives", json=GOOD_MOVE, headers=H).status_code == 403
    assert approve("kotak_exec_list").status_code == 200
    assert C.post("/api/framework/executives", json=GOOD_MOVE, headers=H).status_code == 200


def test_unverified_movement_is_not_an_alert():
    r = C.post("/api/framework/executives", json=dict(GOOD_MOVE, name="Joe Bloggs", verification_status="unverified"),
               headers=H)
    assert r.status_code == 400


def test_deals_need_activation_and_exchange_disclosure():
    assert C.post("/api/framework/deals", json=GOOD_DEAL, headers=H).status_code == 403
    assert approve("kotak_activation").status_code == 200
    assert C.post("/api/framework/deals", json=dict(GOOD_DEAL, disclosure_url="https://news.example.com/x"),
                  headers=H).status_code == 400
    assert C.post("/api/framework/deals", json=GOOD_DEAL, headers=H).status_code == 200


def test_emerging_never_launched_without_verified_source():
    assert approve("kotak_activation").status_code == 200  # idempotent for this test
    body = {"name": "Fund Y", "jurisdiction": "India", "source_url": "https://news.example.com/y",
            "registration_verified": True}
    r = C.post("/api/framework/emerging", json=body, headers=H).json()
    assert r["status"] == "Emerging"
    body2 = dict(body, source_url="https://news.example.com/z", registration_source_url="https://www.sebi.gov.in/z")
    r2 = C.post("/api/framework/emerging", json=body2, headers=H).json()
    assert r2["status"] == "Launched"


def test_framework_records_listed():
    items = C.get("/api/framework/records/fw_source", headers=H).json()["items"]
    assert any(i.get("url") == GOOD_SOURCE["url"] for i in items)
    assert C.get("/api/framework/records/signal", headers=H).status_code == 404


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    sys.exit(1 if fails else 0)
