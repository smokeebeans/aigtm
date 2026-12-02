"""Tests for Activity & undo. Runs against a throwaway database:
   AIGTM_DB=/tmp/aigtm_undo_test.db DEMO_PASSWORD=... python -m pytest tests/test_undo.py -q"""
import os, sys, tempfile, time

os.environ.setdefault("AIGTM_DB", os.path.join(tempfile.mkdtemp(), "undo_test.db"))
os.environ.setdefault("DEMO_PASSWORD", "TestPass-123456")
os.environ.setdefault("AIGTM_SEED_SAMPLES", "1")
if not os.environ.get("AIGTM_JOURNAL_KEY"):
    from cryptography.fernet import Fernet
    os.environ["AIGTM_JOURNAL_KEY"] = Fernet.generate_key().decode()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app import db  # noqa: E402

EMAIL = "demo@aigtm.local"
PW = os.environ["DEMO_PASSWORD"]


def client():
    c = TestClient(app)
    c.__enter__()
    r = c.post("/api/auth/login", json={"email": EMAIL, "password": PW}, headers={"x-aigtm": "1"})
    assert r.status_code == 200, r.text
    return c


C = client()
H = {"x-aigtm": "1"}
TID = C.get("/api/me", headers=H).json()["tenant"]["id"]


def undo(bid):
    return C.post("/api/undo/%s" % bid, headers=H)


def make_account():
    r = C.post("/api/accounts", json={"name": "Test Account %d" % time.time_ns()}, headers=H)
    assert r.status_code == 200, r.text
    return db.get(TID, r.json()["id"])


def batch_of(r):
    assert r.status_code == 200, r.text
    bid = r.headers.get("x-undo-batch")
    assert bid, "write %s did not create an undo entry" % r.request.url
    return bid


def test_create_and_undo_account():
    r = C.post("/api/accounts", json={"name": "Undo Test Bank %d" % time.time_ns()}, headers=H)
    bid = batch_of(r)
    acc = r.json()
    assert db.get(TID, acc["id"]) is not None
    u = undo(bid)
    assert u.status_code == 200, u.text
    assert db.get(TID, acc["id"]) is None, "account should be gone after undo"
    assert undo(bid).status_code == 400  # cannot undo twice


def test_edit_and_undo_restores_previous_value():
    acc = make_account()
    before = acc.get("name")
    r = C.patch("/api/records/account/%s" % acc["id"], json={"name": "Renamed for test"}, headers=H)
    bid = batch_of(r)
    assert db.get(TID, acc["id"])["name"] == "Renamed for test"
    assert undo(bid).status_code == 200
    assert db.get(TID, acc["id"])["name"] == before


def test_later_change_blocks_undo_until_undone():
    acc = make_account()
    first = batch_of(C.patch("/api/records/account/%s" % acc["id"], json={"name": "First"}, headers=H))
    second = batch_of(C.patch("/api/records/account/%s" % acc["id"], json={"name": "Second"}, headers=H))
    r = undo(first)
    assert r.status_code == 400 and "later action" in r.json()["detail"], r.text
    assert undo(second).status_code == 200
    assert undo(first).status_code == 200
    assert db.get(TID, acc["id"])["name"] != "First"


def test_settings_change_is_undone():
    cfg_before = db.get_tenant(TID)["config"]
    r = C.put("/api/config", json={"config": {"company": {"name": "Undo Settings Test"}}}, headers=H)
    bid = batch_of(r)
    assert undo(bid).status_code == 200
    assert db.get_tenant(TID)["config"] == cfg_before


def test_brief_release_respond_and_undo_chain():
    user = db.one("SELECT id FROM users WHERE email=?", (EMAIL,))
    acc = make_account()
    now_ = time.time()
    data = {"company": acc["name"], "company_in_source": True, "type": "initiative", "type_label": "Initiative",
            "title": "Test signal", "facts": {"headline": "Test signal", "summary": "Test summary", "evidence_quote": "Test signal",
                                              "publisher": "example.com", "published_at": now_ - 3 * 86400},
            "description": "Test signal", "source_url": "https://example.com/news", "publisher": "example.com",
            "publisher_domain": "example.com", "authority": "Medium", "published_at": now_ - 3 * 86400, "detected_at": now_,
            "inference": {"relevance": 80, "relevance_note": "test", "recommended_action": "Qualify", "by": "human"},
            "strength": "Medium", "conflict": False, "extracted_by": "human", "verified_by_human": False, "pinned": False}
    sig = db.put(TID, "signal", data, account_id=acc["id"], status="reviewed")[0]
    opp = db.put(TID, "opportunity", {"headline": "Test opportunity", "account_id": acc["id"], "signal_id": sig["id"]}, parent_id=sig["id"], account_id=acc["id"])[0]
    brief = db.put(TID, "brief", {"headline": "Test brief", "account_name": acc["name"], "opportunity_id": opp["id"],
                                  "rm_user_id": user["id"], "history": [], "sources": [{"url": "https://example.com/news", "title": "Test", "verified": True}]}, parent_id=opp["id"], account_id=acc["id"], status="draft")[0]
    C.post("/api/signals/%s/verify" % sig["id"], json={"verified": True, "note": "checked"}, headers=H)
    rel = C.post("/api/briefs/%s/release" % brief["id"], json={"rm_user_id": user["id"]}, headers=H)
    rel_bid = batch_of(rel)
    assert db.get(TID, brief["id"])["status"] == "released", rel.text

    resp = C.post("/api/briefs/%s/respond" % brief["id"], json={"action": "parked", "park_until": "2026-12-20", "note": "test"}, headers=H)
    resp_bid = batch_of(resp)
    assert db.get(TID, brief["id"])["status"] == "draft", "parked brief should return to review"

    assert undo(resp_bid).status_code == 200
    assert db.get(TID, brief["id"])["status"] == "released"
    assert undo(rel_bid).status_code == 200
    assert db.get(TID, brief["id"])["status"] == "draft"


def test_activity_lists_actions_with_labels():
    r = C.get("/api/activity?limit=50", headers=H)
    assert r.status_code == 200
    items = r.json()["items"]
    assert items and all(i["label"] for i in items)
    assert any(i["label"].startswith("Undid") for i in items)


def test_external_send_is_marked_not_recallable():
    from app import undo_policy as UP
    label, policy, note = UP.describe("POST", "/api/newsletters/send")
    assert policy == UP.EXTERNAL and "cannot be recalled" in note


def test_deletion_marked_blocked():
    from app import undo_policy as UP
    assert UP.describe("DELETE", "/api/workspaces/t_x")[1] == UP.BLOCKED


def test_add_member_then_undo_removes_membership():
    email = "undo-member-%d@example.com" % time.time_ns()
    r = C.post("/api/members", json={"email": email, "role": "viewer", "password": "Initial-pass-123", "name": "Undo Member"}, headers=H)
    bid = batch_of(r)
    uid = db.one("SELECT id FROM users WHERE email=?", (email,))["id"]
    assert db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (uid, TID)) is not None
    assert undo(bid).status_code == 200
    assert db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (uid, TID)) is None


def test_remove_member_then_undo_restores_membership():
    email = "undo-remove-%d@example.com" % time.time_ns()
    C.post("/api/members", json={"email": email, "role": "analyst", "password": "Initial-pass-123"}, headers=H)
    uid = db.one("SELECT id FROM users WHERE email=?", (email,))["id"]
    bid = batch_of(C.delete("/api/members/%s" % uid, headers=H))
    assert db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (uid, TID)) is None
    assert undo(bid).status_code == 200
    assert db.one("SELECT role FROM memberships WHERE user_id=? AND tenant_id=?", (uid, TID))["role"] == "analyst"


def test_rename_member_then_undo():
    email = "undo-rename-%d@example.com" % time.time_ns()
    C.post("/api/members", json={"email": email, "role": "viewer", "password": "Initial-pass-123", "name": "Before Name"}, headers=H)
    uid = db.one("SELECT id FROM users WHERE email=?", (email,))["id"]
    bid = batch_of(C.patch("/api/members/%s" % uid, json={"name": "After Name"}, headers=H))
    assert db.one("SELECT name FROM users WHERE id=?", (uid,))["name"] == "After Name"
    assert undo(bid).status_code == 200
    assert db.one("SELECT name FROM users WHERE id=?", (uid,))["name"] == "Before Name"


def test_password_hash_never_in_journal():
    rows = db.query("SELECT before, after FROM undo_changes WHERE tbl='users'")
    assert rows and all("pw_hash" not in (r["before"] or "") and "pw_hash" not in (r["after"] or "") for r in rows)


def test_workspace_reset_then_undo_restores_records():
    acc = make_account()
    before_ids = {r["id"] for r in db.query("SELECT id FROM records WHERE tenant_id=?", (TID,))}
    r = C.post("/api/workspaces/reset", json={"confirm_name": db.get_tenant(TID)["name"]}, headers=H)
    bid = batch_of(r)
    assert db.get(TID, acc["id"]) is None
    assert undo(bid).status_code == 200
    after_ids = {r["id"] for r in db.query("SELECT id FROM records WHERE tenant_id=?", (TID,))}
    assert before_ids <= after_ids


def _member_with_password(prefix):
    email = "%s-%d@example.com" % (prefix, time.time_ns())
    C.post("/api/members", json={"email": email, "role": "viewer", "password": "Initial-pass-123"}, headers=H)
    return db.one("SELECT id, pw_hash FROM users WHERE email=?", (email,))


def test_password_change_is_undone_with_key():
    u = _member_with_password("undo-pw")
    old_hash = u["pw_hash"]
    bid = batch_of(C.post("/api/members/%s/password" % u["id"], json={"password": "Another-pass-456"}, headers=H))
    assert db.one("SELECT pw_hash FROM users WHERE id=?", (u["id"],))["pw_hash"] != old_hash
    assert undo(bid).status_code == 200
    assert db.one("SELECT pw_hash FROM users WHERE id=?", (u["id"],))["pw_hash"] == old_hash


def test_password_undo_refused_after_later_password_change():
    u = _member_with_password("undo-pw2")
    first = batch_of(C.post("/api/members/%s/password" % u["id"], json={"password": "First-pass-456"}, headers=H))
    batch_of(C.post("/api/members/%s/password" % u["id"], json={"password": "Second-pass-456"}, headers=H))
    r = undo(first)
    assert r.status_code == 400 and "later action" in r.json()["detail"], r.text


def test_password_hash_stored_only_encrypted():
    rows = db.query("SELECT before, after FROM undo_changes WHERE tbl='password'")
    assert rows
    for r in rows:
        for v in (r["before"], r["after"]):
            if v:
                assert "$" not in v or "pw_hash" not in v, "plain hash found in journal"


def test_password_change_without_key_is_marked_not_undoable(monkeypatch):
    u = _member_with_password("undo-pw3")
    monkeypatch.delenv("AIGTM_JOURNAL_KEY", raising=False)
    r = C.post("/api/members/%s/password" % u["id"], json={"password": "Nokey-pass-789"}, headers=H)
    assert r.status_code == 200
    assert r.headers.get("x-undo-reversible") == "0"
    assert "AIGTM_JOURNAL_KEY" in r.headers.get("x-undo-note", "") or "journal" in r.headers.get("x-undo-note", "").lower()
