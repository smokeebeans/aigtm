"""Live public sources: news search, RSS/Atom feeds, and company web pages.

Only public pages and feeds are read. Personal social media accounts are never scraped
(governance rule from the EvolvWorks workbook).
"""
import email.utils
import html
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (compatible; AIGTM-Research/1.0; public-source monitor)"
TIMEOUT = 15

# Region presets for Google News search
NEWS_REGIONS = {
    "IN": ("en-IN", "IN", "IN:en"), "US": ("en-US", "US", "US:en"), "GB": ("en-GB", "GB", "GB:en"),
    "SG": ("en-SG", "SG", "SG:en"), "IE": ("en-IE", "IE", "IE:en"), "HK": ("en-HK", "HK", "HK:en"), "AE": ("en-AE", "AE", "AE:en"), "AU": ("en-AU", "AU", "AU:en"),
    "DE": ("de", "DE", "DE:de"), "CH": ("de-CH", "CH", "CH:de"), "GLOBAL": ("en-US", "US", "US:en"),
}

# Source authority: used by the confidence engine. Unknown domains default to "standard".
AUTHORITY = {
    "regulator": ["sebi.gov.in", "rbi.org.in", "nseindia.com", "bseindia.com", "sec.gov", "fca.org.uk", "mas.gov.sg",
                  "sfc.hk", "gov.in", ".gov", "europa.eu", "mca.gov.in", "nsdl.co.in", "companieshouse.gov.uk"],
    "major": ["reuters.com", "bloomberg.com", "ft.com", "wsj.com", "economictimes.indiatimes.com", "livemint.com",
              "business-standard.com", "moneycontrol.com", "thehindubusinessline.com", "financialexpress.com",
              "cnbc.com", "forbes.com", "techcrunch.com", "nikkei.com", "theguardian.com", "bbc.co.uk", "bbc.com",
              "apnews.com", "businesswire.com", "prnewswire.com", "globenewswire.com", "zdnet.com", "theverge.com",
              "computerweekly.com", "crn.com", "datacenterdynamics.com", "hindustantimes.com", "timesofindia.indiatimes.com",
              "ndtvprofit.com", "inc42.com", "yourstory.com", "entrackr.com", "vccircle.com", "thehindu.com"],
}


def authority_of(domain):
    d = (domain or "").lower()
    for tier, lst in AUTHORITY.items():
        for x in lst:
            if d == x or d.endswith("." + x.lstrip(".")) or (x.startswith(".") and d.endswith(x)):
                return tier
    return "standard"


def domain_of(url):
    try:
        d = urllib.parse.urlparse(url).netloc.lower()
        return d[4:] if d.startswith("www.") else d
    except Exception:
        return ""


def http_get(url, timeout=TIMEOUT, max_bytes=3_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(max_bytes)
        final = r.geturl()
        ctype = r.headers.get("content-type", "")
    enc = "utf-8"
    m = re.search(r"charset=([\w-]+)", ctype)
    if m:
        enc = m.group(1)
    return raw.decode(enc, errors="replace"), final


def strip_html(s):
    s = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", s or "")
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _parse_date(s):
    if not s:
        return None
    try:
        return email.utils.parsedate_to_datetime(s).timestamp()
    except Exception:
        pass
    import datetime
    try:
        d = datetime.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=datetime.timezone.utc)
        return d.timestamp()
    except Exception:
        return None


def parse_feed(text, feed_url=""):
    items = []
    try:
        root = ET.fromstring(text.encode("utf-8", errors="replace"))
    except ET.ParseError:
        return items
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src = it.find("source")
        publisher = src.text.strip() if src is not None and src.text else ""
        publisher_url = src.get("url") if src is not None else ""
        if publisher and title.endswith(" - " + publisher):
            title = title[: -len(publisher) - 3]
        items.append({
            "title": html.unescape(title), "link": link,
            "summary": strip_html(it.findtext("description") or "")[:600],
            "published": _parse_date(it.findtext("pubDate")),
            "publisher": publisher or domain_of(feed_url),
            "publisher_domain": domain_of(publisher_url) if publisher_url else domain_of(link if "news.google" not in link else feed_url),
        })
    for e in root.findall("a:entry", ns):
        link_el = e.find("a:link", ns)
        link = link_el.get("href") if link_el is not None else ""
        items.append({
            "title": html.unescape((e.findtext("a:title", default="", namespaces=ns) or "").strip()), "link": link,
            "summary": strip_html(e.findtext("a:summary", default="", namespaces=ns) or e.findtext("a:content", default="", namespaces=ns) or "")[:600],
            "published": _parse_date(e.findtext("a:updated", default="", namespaces=ns) or e.findtext("a:published", default="", namespaces=ns)),
            "publisher": domain_of(link), "publisher_domain": domain_of(link),
        })
    return items


def news_search(query, region="IN", days=30):
    hl, gl, ceid = NEWS_REGIONS.get(region, NEWS_REGIONS["GLOBAL"])
    q = urllib.parse.quote_plus("%s when:%dd" % (query, max(1, min(days, 365))))
    url = "https://news.google.com/rss/search?q=%s&hl=%s&gl=%s&ceid=%s" % (q, hl, gl, ceid)
    text, _ = http_get(url)
    out = parse_feed(text, url)
    for i in out:
        i["query"] = query
        i["via"] = "news_search"
    return out


def read_feed(url):
    text, final = http_get(url)
    out = parse_feed(text, final)
    for i in out:
        i["via"] = "feed"
        i["feed"] = url
    return out


def gather(queries, feeds, regions, days, blocked_domains=(), max_workers=4):
    """Run all searches and feeds in parallel. Returns (items, errors)."""
    tasks = []
    for q in queries:
        for r in (regions or ["GLOBAL"]):
            tasks.append(("q", q, r))
    for f in feeds:
        tasks.append(("f", f, None))
    items, errors = [], []

    def run(t):
        try:
            return news_search(t[1], t[2], days) if t[0] == "q" else read_feed(t[1])
        except Exception as e:  # network or parse error: report, keep going
            errors.append("%s: %s" % (t[1], str(e)[:120]))
            return []

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for res in ex.map(run, tasks):
            items.extend(res)
    cutoff = time.time() - days * 86400
    seen, out = set(), []
    blocked = [b.lower() for b in blocked_domains if b]
    for i in items:
        if not i.get("link") or not i.get("title"):
            continue
        if i.get("published") and i["published"] < cutoff:
            continue
        if any(i.get("publisher_domain", "").endswith(b) for b in blocked):
            continue
        key = re.sub(r"\W+", "", i["title"].lower())[:90]
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    out.sort(key=lambda x: x.get("published") or 0, reverse=True)
    return out, errors


# ---------- company websites ----------

LEADERSHIP_HINTS = ("leadership", "management", "team", "board", "about", "people", "executive", "who-we-are", "our-story")


def fetch_page(url):
    text, final = http_get(url)
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
    desc = re.search(r'(?is)<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', text)
    links = []
    for m in re.finditer(r'(?is)<a[^>]+href=["\']([^"\'#]+)["\'][^>]*>(.*?)</a>', text):
        href = urllib.parse.urljoin(final, m.group(1).strip())
        links.append((href, strip_html(m.group(2))[:80]))
    return {
        "url": final, "title": strip_html(title.group(1)) if title else "",
        "description": html.unescape(desc.group(1)) if desc else "",
        "text": strip_html(text)[:20000], "links": links,
    }


def leadership_pages(home):
    """Find same-site pages likely to list the leadership team."""
    base = domain_of(home["url"])
    found = []
    for href, label in home["links"]:
        if domain_of(href) != base:
            continue
        h = (href + " " + label).lower()
        if any(k in h for k in LEADERSHIP_HINTS) and href not in found:
            found.append(href)
    found.sort(key=lambda u: 0 if any(k in u.lower() for k in ("leadership", "management", "team", "board")) else 1)
    return found[:3]
