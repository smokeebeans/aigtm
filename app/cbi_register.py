"""Central Bank of Ireland fund registers (Tab 1, points 1.2 and 1.3).

The Central Bank publishes each register as a PDF through its Downloads page. Each download is a
form postback on that page. This module reads the page's list of registers, downloads the fund
registers, and keeps a dated snapshot of each one: the register name, the 'as at' date printed by
the Central Bank, the link to the Downloads page, and a hash of the file. Names inside the PDF are
not extracted yet, so no fund records are created from these files.
"""
import hashlib
import html as htmllib
import re
import subprocess
from datetime import datetime, timezone

DOWNLOADS_URL = "https://registers.centralbank.ie/DownloadsPage.aspx"
UA = "Mozilla/5.0 (compatible; AIGTM-Research/1.0; public-source monitor)"
TIMEOUT = 90

# control id on the Downloads page -> label fragment that must match, so a reordered page is caught
FUND_REGISTERS = {
    "ctl43": "Authorised Irish Collective Asset-management Vehicles",
    "ctl45": "Authorised Designated Investment Companies",
    "ctl47": "Authorised Unit Trust Schemes",
    "ctl49": "Authorised Common Contractual Funds",
    "ctl51": "Authorised Investment Limited Partnerships",
    "ctl53": "Register of Authorised and Registered Alternative Investment Fund Managers",
    "ctl57": "Authorised UCITS",
    "ctl59": "Authorised UCITS Management Companies",
    "ctl95": "Register of Registered Irish Collective Asset-management Vehicles",
}
_AS_AT = re.compile(r"as\s+at\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", re.I)


class RegisterError(Exception):
    pass


def _curl(args):
    """Fetch with curl, which uses the macOS and system trust stores (Python's bundled store lacks the chain)."""
    r = subprocess.run(["curl", "-s", "-m", str(TIMEOUT), "-A", UA] + args,
                       capture_output=True, check=False)
    if r.returncode != 0:
        raise RegisterError("Central Bank of Ireland could not be reached (curl exit %d)" % r.returncode)
    return r.stdout


def _hidden(page, name):
    m = re.search(r'id="%s" value="([^"]*)"' % name, page)
    return m.group(1) if m else ""


def parse_registers(page):
    """Return {control_id: {'label': text, 'as_at': 'YYYY-MM-DD' or ''}} for every register on the page."""
    out = {}
    for m in re.finditer(r"__doPostBack\('ctl00\$cphRegistersMasterPage\$(ctl\d+)'[^)]*\)\"[^>]*>(.*?)</a>",
                         page, re.S):
        label = " ".join(htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group(2))).split())
        if not label:
            continue
        as_at = ""
        d = _AS_AT.search(label)
        if d:
            try:
                as_at = datetime.strptime(" ".join(d.group(1).split()), "%d %b %Y").date().isoformat()
            except ValueError:
                try:
                    as_at = datetime.strptime(" ".join(d.group(1).split()), "%d %B %Y").date().isoformat()
                except ValueError:
                    as_at = ""
        out[m.group(1)] = {"label": label, "as_at": as_at}
    return out


def download_register(ctl, page, cookie_file):
    """Trigger the page's download for one register and return the file bytes."""
    data = {
        "__EVENTTARGET": "ctl00$cphRegistersMasterPage$" + ctl,
        "__EVENTARGUMENT": "",
        "__VIEWSTATE": _hidden(page, "__VIEWSTATE"),
        "__VIEWSTATEGENERATOR": _hidden(page, "__VIEWSTATEGENERATOR"),
        "__EVENTVALIDATION": _hidden(page, "__EVENTVALIDATION"),
    }
    args = ["-b", cookie_file, "-c", cookie_file, "-X", "POST", DOWNLOADS_URL]
    for k, v in data.items():
        args += ["--data-urlencode", "%s=%s" % (k, v)]
    body = _curl(args)
    if not body.startswith(b"%PDF"):
        raise RegisterError("Download for %s did not return a PDF" % ctl)
    return body


def snapshot_records(fetch_page, fetch_file, fetched_at):
    """Build one snapshot record per fund register. fetch_page/fetch_file are injected for tests."""
    page = fetch_page()
    registers = parse_registers(page)
    records = []
    for ctl, frag in FUND_REGISTERS.items():
        info = registers.get(ctl)
        if not info or frag.lower() not in info["label"].lower():
            records.append({"error": "Register %s not found on the page as expected" % ctl, "ctl": ctl})
            continue
        blob = fetch_file(ctl)
        records.append({
            "name": info["label"],
            "kind_label": "Central Bank of Ireland register snapshot",
            "source": "Central Bank of Ireland",
            "source_url": DOWNLOADS_URL,
            "as_at": info["as_at"],
            "fetched_on": fetched_at,
            "file_sha256": hashlib.sha256(blob).hexdigest(),
            "file_bytes": len(blob),
            "verification_status": "unverified",
            "tab": "1",
            "point": "1.3",
            "ctl": ctl,
        })
    return records


def run_snapshot():
    """Fetch the Downloads page, then each fund register. Used by the sync route."""
    import os
    import tempfile
    fd, cookie_file = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    try:
        page = _curl(["-c", cookie_file, "-b", cookie_file, DOWNLOADS_URL]).decode("utf-8", "replace")
        if "cphRegistersMasterPage" not in page:
            raise RegisterError("The Central Bank of Ireland Downloads page did not load as expected")
        fetched = datetime.now(timezone.utc).date().isoformat()
        return snapshot_records(lambda: page,
                                lambda ctl: download_register(ctl, page, cookie_file),
                                fetched)
    finally:
        os.remove(cookie_file)
