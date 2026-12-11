"""Parser and contact tests for the SEC Form D feed. No network access."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import sec_feed  # noqa: E402

SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>D - Example Growth Partners Fund LP (0001234567) (Filer)</title>
    <link href="https://www.sec.gov/Archives/edgar/data/1234567/000000000001/0000000000-01-000001-index.htm"/>
    <updated>2026-12-10T16:05:00-05:00</updated>
  </entry>
  <entry>
    <title>not a notice</title>
    <updated>2026-12-10T16:06:00-05:00</updated>
  </entry>
</feed>"""


def test_parse_keeps_only_form_d_entries():
    items = sec_feed.parse_feed(SAMPLE)
    assert len(items) == 1
    assert items[0]["name"] == "Example Growth Partners Fund LP"
    assert items[0]["cik"] == "0001234567"
    assert items[0]["form"] == "D"


def test_signal_shape():
    sig = sec_feed.signal_from(sec_feed.parse_feed(SAMPLE)[0])
    assert sig["filed_on"] == "2026-12-10"
    assert sig["verification_status"] == "unverified"
    assert sig["source"] == "SEC EDGAR" and sig["tab"] == "1" and sig["point"] == "1.1"


def test_contact_comes_from_environment_only():
    old = os.environ.pop("SEC_CONTACT", None)
    try:
        try:
            sec_feed.user_agent()
            raise AssertionError("expected SecNotConfigured")
        except sec_feed.SecNotConfigured:
            pass
        os.environ["SEC_CONTACT"] = "test-contact@example.com"
        assert sec_feed.user_agent() == "AIGTM research test-contact@example.com"
    finally:
        os.environ.pop("SEC_CONTACT", None)
        if old is not None:
            os.environ["SEC_CONTACT"] = old


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok  ", name)
