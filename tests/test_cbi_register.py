"""Parser and snapshot tests for the Central Bank of Ireland registers. No network access."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import cbi_register as C  # noqa: E402

PAGE = """<html><body>
<a href="javascript:__doPostBack('ctl00$cphRegistersMasterPage$ctl53','')" id="x">Register of Authorised and Registered Alternative Investment Fund Managers as at  13 Nov 2026</a>
<a href="javascript:__doPostBack('ctl00$cphRegistersMasterPage$ctl59','')">Authorised UCITS Management Companies as at 13 Nov 2026</a>
<a href="javascript:__doPostBack('ctl00$cphRegistersMasterPage$ctl01','')">Register of Credit Institutions as at 07 Dec 2026</a>
</body></html>"""


def test_parse_reads_label_and_as_at_date():
    regs = C.parse_registers(PAGE)
    assert regs["ctl53"]["as_at"] == "2026-11-13"
    assert regs["ctl59"]["label"].startswith("Authorised UCITS Management Companies")
    assert regs["ctl01"]["as_at"] == "2026-12-07"


def test_snapshot_marks_missing_register_as_error_and_builds_records():
    fake = {"ctl53": b"%PDF-1.7 fake", "ctl59": b"%PDF-1.7 other"}

    def fetch_file(ctl):
        return fake[ctl]

    recs = C.snapshot_records(lambda: PAGE, fetch_file, "2026-12-11")
    ok = [r for r in recs if not r.get("error")]
    errs = [r for r in recs if r.get("error")]
    assert {r["ctl"] for r in ok} == {"ctl53", "ctl59"}
    # registers not present on the page are reported, not stored
    assert len(errs) == len(C.FUND_REGISTERS) - 2
    r53 = next(r for r in ok if r["ctl"] == "ctl53")
    assert r53["as_at"] == "2026-11-13" and r53["point"] == "1.3"
    assert r53["file_bytes"] == len(fake["ctl53"]) and len(r53["file_sha256"]) == 64
    assert r53["verification_status"] == "unverified"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok  ", name)
