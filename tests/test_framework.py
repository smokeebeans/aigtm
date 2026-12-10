"""Tests for the AIGTM_Kotak_Framework rules. No database or network needed:
   python -m pytest tests/test_framework.py -q   (or: python tests/test_framework.py)"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import framework as F  # noqa: E402


def test_module_states_match_sheet():
    assert F.MODULES[1].state == F.LIVE
    assert F.MODULES[2].state == F.LOCKED
    assert F.MODULES[3].state == F.FUTURE
    assert F.MODULES[4].state == F.LIVE
    assert F.MODULES[5].state == F.LIVE
    assert F.MODULES[6].state == F.FUTURE


def test_locked_client_nurture_blocked_until_written_policy():
    assert not F.can_run(2, "view").allowed
    assert not F.can_run(2, "collect", []).allowed
    assert F.can_run(2, "collect", [F.APPROVAL_POLICY]).allowed


def test_future_modules_blocked_until_activation():
    assert not F.can_run(3, "view").allowed
    assert not F.can_run(6, "signal", []).allowed
    assert F.can_run(6, "signal", [F.APPROVAL_ACTIVATE]).allowed


def test_outreach_needs_target_list_approval():
    assert F.can_run(4, "view").allowed  # universe building is live
    assert not F.can_run(4, "outreach", []).allowed
    assert F.can_run(4, "outreach", [F.APPROVAL_TARGET_LIST]).allowed


def test_executive_tracking_needs_list_approval():
    assert F.can_run(5, "view").allowed
    assert not F.can_run(5, "track", []).allowed
    assert F.can_run(5, "track", [F.APPROVAL_EXEC_LIST]).allowed


def test_paid_sources_need_approval():
    assert not F.can_run(1, "collect", [], paid_source=True).allowed
    assert F.can_run(1, "collect", [F.APPROVAL_PAID_SOURCE], paid_source=True).allowed


def test_source_register_rules():
    good = {"url": "https://www.sebi.gov.in/", "jurisdiction": "India", "source_type": "regulator",
            "access_method": "public_web", "free_or_paid": "free"}
    assert F.check_source(good) == []
    bad = dict(good, url="ftp://example.com/x")
    assert F.check_source(bad)
    assert F.check_source(dict(good, source_type="scraper"))
    assert F.check_source(dict(good, free_or_paid="maybe"))


def test_linkedin_is_manual_only():
    li = {"url": "https://www.linkedin.com/in/someone", "jurisdiction": "Global", "source_type": "company",
          "access_method": "public_web", "free_or_paid": "free"}
    assert any("LinkedIn" in p for p in F.check_source(li))
    assert F.check_source(dict(li, access_method="manual")) == []


def test_exchange_disclosure_required_for_deal_signals():
    ok = {"disclosure_url": "https://www.nseindia.com/companies-listing/corporate-filings-bulk-deals",
          "transaction_date": "2026-12-01", "buyer": "Fund A", "deal_type": "bulk",
          "rm_owner": "RM One", "screenshot_ref": "ss-6-001"}
    assert F.check_exchange_disclosure(ok) == []
    assert F.check_exchange_disclosure(dict(ok, disclosure_url="https://news.example.com/x"))
    assert F.check_exchange_disclosure(dict(ok, disclosure_url="https://nseindia.com.evil.example/x"))
    assert F.check_exchange_disclosure(dict(ok, transaction_date=""))
    assert F.check_exchange_disclosure(dict(ok, deal_type="other"))
    assert F.check_exchange_disclosure(dict(ok, rm_owner=""))
    assert F.check_exchange_disclosure(dict(ok, screenshot_ref=""))
    assert F.check_exchange_disclosure({"disclosure_url": ok["disclosure_url"], "transaction_date": "2026-12-01",
                                        "deal_type": "bulk", "rm_owner": "RM", "screenshot_ref": "s"})


def test_fund_record_needs_pipeline_owner_and_verification():
    ok = {"name": "Fund X", "pipeline": "india_custody", "rm_owner": "RM One", "india_exposure": "Yes"}
    assert F.check_fund_record(ok) == []
    assert F.check_fund_record(dict(ok, pipeline="unknown"))
    assert F.check_fund_record(dict(ok, rm_owner=""))
    assert F.check_fund_record(dict(ok, verification_status="verified"))  # no registration or source
    assert F.check_fund_record(dict(ok, verification_status="verified", registration_number="R1",
                                    source_url="https://www.sebi.gov.in/x")) == []


def test_priority_funds_need_linkedin_snapshot_only_on_tab_4():
    p = {"priority": "Priority 2", "tab": "4"}
    assert F.check_priority_snapshot(p)
    full = dict(p, linkedin_url="https://www.linkedin.com/in/x", screenshot_ref="s", linkedin_message="m",
                email_draft="e")
    assert F.check_priority_snapshot(full) == []
    assert F.check_priority_snapshot({"priority": "Priority 2", "tab": "1"}) == []
    assert F.check_priority_snapshot({"tab": "4"}) == []


def test_movement_alerts_must_be_verified_and_sourced():
    ok = {"name": "Jane", "movement_type": "departure", "previous_designation": "CIO",
          "announcement_date": "2026-12-02", "verification_status": "verified",
          "source_url": "https://example.com/n", "screenshot_ref": "s", "rm_owner": "RM One"}
    assert F.check_executive_movement(ok) == []
    assert F.check_executive_movement(dict(ok, movement_type="promotion"))
    assert F.check_executive_movement(dict(ok, verification_status="unverified"))
    assert F.check_executive_movement(dict(ok, source_url=""))
    assert F.check_executive_movement(dict(ok, screenshot_ref=""))
    assert F.check_executive_movement(dict(ok, rm_owner=""))


def test_india_exposure_unknown_is_not_no():
    assert F.check_fund_profile({"india_exposure": "Unknown"}) == []
    assert F.check_fund_profile({"india_exposure": None})
    assert F.check_fund_profile({"india_exposure": "No", "priority": "Priority 4"})


def test_emerging_never_launched_without_verification():
    assert F.emerging_status({}) == "Emerging"
    assert F.emerging_status({"registration_verified": True}) == "Emerging"  # no source URL
    assert F.emerging_status({"registration_verified": True,
                              "registration_source_url": "https://www.sebi.gov.in/x"}) == "Launched"


def test_summary_reports_gates():
    rows = {r["number"]: r for r in F.module_summary([])}
    assert rows[1]["view_allowed"] is True
    assert rows[2]["view_allowed"] is False
    assert rows[2]["gate_recorded"] is False


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError:
                fails += 1
                print("FAIL", name)
    sys.exit(1 if fails else 0)
