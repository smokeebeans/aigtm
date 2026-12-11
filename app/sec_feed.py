"""SEC EDGAR Form D feed: new fund offering notices (Tab 1, point 1.1).

The SEC requires each automated request to declare a contact. The contact is read from the
SEC_CONTACT environment variable and is never written into the code or the records.
"""
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime

FEED_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=D"
            "&company=&dateb=&owner=include&start=0&count=40&output=atom")
ATOM = "{http://www.w3.org/2005/Atom}"
TIMEOUT = 20


class SecNotConfigured(Exception):
    pass


def user_agent():
    contact = (os.environ.get("SEC_CONTACT") or "").strip()
    if not contact:
        raise SecNotConfigured("Set SEC_CONTACT (a contact address) before running the SEC check.")
    return "AIGTM research " + contact


def fetch_feed(url=FEED_URL):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent(), "Accept": "application/atom+xml"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


_TITLE = re.compile(r"^(?P<form>\S+)\s*-\s*(?P<name>.*?)\s*\((?P<cik>\d{10})\)")


def parse_feed(text):
    """Return one dict per Form D notice in the Atom feed."""
    root = ET.fromstring(text)
    out = []
    for e in root.findall(ATOM + "entry"):
        title = (e.findtext(ATOM + "title") or "").strip()
        link = e.find(ATOM + "link")
        url = link.get("href") if link is not None else ""
        updated = (e.findtext(ATOM + "updated") or "").strip()
        m = _TITLE.match(title)
        if not m or not url:
            continue
        out.append({
            "name": m.group("name").strip(),
            "cik": m.group("cik"),
            "form": m.group("form"),
            "url": url,
            "filed_at": updated,
        })
    return out


def signal_from(item):
    """Shape one notice as a framework signal record."""
    when = item["filed_at"]
    try:
        when_day = datetime.fromisoformat(when.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        when_day = when[:10]
    return {
        "name": item["name"],
        "kind_label": "Form D fund offering notice",
        "source": "SEC EDGAR",
        "source_url": item["url"],
        "cik": item["cik"],
        "filed_on": when_day,
        "verification_status": "unverified",
        "tab": "1",
        "point": "1.1",
    }
