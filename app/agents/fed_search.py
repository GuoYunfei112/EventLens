"""Find actual FOMC statement links in Federal Reserve calendars and check the releases."""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta
import re
from time import monotonic
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import requests

from . import live_search


_ROOT = "https://www.federalreserve.gov"
_CALENDAR = _ROOT + "/monetarypolicy/fomccalendars.htm"
_LINK = re.compile(r"https://www\.federalreserve\.gov/newsevents/pressreleases/monetary(\d{8})[a-z]\.htm")
_TOPIC = re.compile(
    r"美联储|联邦公开市场|联邦基金利率|美国.{0,6}(?:加息|降息|议息|政策利率)|"
    r"(?<![a-z])(?:fed|fomc|federal reserve|federal funds rate)(?![a-z])",
    re.I,
)
_DECISION = re.compile(
    r"(?:the )?committee (?:has )?decided to (lower|raise|maintain) the target range"
    r" for the federal funds rate\b",
    re.I,
)
_ACTIONS = {
    "lower": ("下调", re.compile(r"降息|下调|调降|降低利率|\bcuts?\b|\blower(?:ing|ed)?\b", re.I)),
    "raise": ("上调", re.compile(r"加息|上调|调升|提高利率|\bhikes?\b|\brais(?:e|ing|ed)\b", re.I)),
    "maintain": ("维持", re.compile(r"维持|不变|按兵不动|\b(?:hold|pause|unchanged)\b", re.I)),
}
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fed-releases")


def supports(query):
    return isinstance(query, str) and bool(_TOPIC.search(query))


def _links(url):
    _, raw = live_search._get(url, internal=True)
    soup = BeautifulSoup(raw, "html.parser")
    found = {}
    for anchor in soup.select("a[href]"):
        if anchor.get_text(" ", strip=True).lower() not in ("html", "statement"):
            continue
        try:
            link = urljoin(url, anchor["href"])
            match = _LINK.fullmatch(link)
            if match and live_search.allowed_article(link):
                found[link] = datetime.strptime(match[1], "%Y%m%d").date()
        except ValueError:
            continue
    if not found:
        raise ValueError("美联储会议目录暂时没有可核实的声明链接。")
    return found


def _collect(request, urls, deadline):
    jobs = {_POOL.submit(request, u): u for u in urls}
    done, pending = wait(jobs, timeout=max(0, deadline - monotonic()))
    for future in pending:
        future.cancel()
    for future in done:
        try:
            yield jobs[future], future.result()
        except (ValueError, TypeError, KeyError, OSError, requests.RequestException):
            continue


def search(query, start, end, limit=8):
    """Use US calendar dates only for discovery. Filter and report by Beijing publication date."""
    if not supports(query):
        return []
    try:
        left, right = date.fromisoformat(start), date.fromisoformat(end)
        today = datetime.now(live_search._CN).date()
        if (
            left > right
            or left.year < 1990
            or type(limit) is not int
            or limit <= 0
            or start != left.isoformat()
            or end != right.isoformat()
        ):
            return []
    except (TypeError, ValueError):
        return []
    if left > today:
        return []
    right = min(right, today)
    earliest = left - timedelta(days=1)
    deadline = monotonic() + 12
    # Older records are published by year. Limit multi-year searches to the most recent
    # archive pages and release links so that a model cannot schedule unbounded requests.
    indexes = []
    if right.year >= today.year - 5:
        indexes.append(_CALENDAR)
    older = min(today.year - 6, right.year)
    for year in range(older, max(earliest.year - 1, older - 3), -1):
        indexes.append(_ROOT + f"/monetarypolicy/fomchistorical{year}.htm")
    links = {}
    for _, page in _collect(_links, indexes, min(deadline, monotonic() + 6)):
        links.update(page)
    if not links:
        raise ValueError("未能读取美联储会议目录，请稍后重试。")
    ordered = sorted((d, url) for url, d in links.items() if earliest <= d <= right)
    if not ordered:
        return []
    actions = {action for action, (_, pattern) in _ACTIONS.items() if pattern.search(query)}
    rows = []
    checked = 0
    for url, page in _collect(live_search.read, [u for _, u in reversed(ordered[-24:])], deadline):
        if not page.get("verified") or page.get("url") != url:
            continue
        day = page["date"]
        if day not in {links[url].isoformat(), (links[url] + timedelta(days=1)).isoformat()}:
            continue
        checked += 1
        if not start <= day <= end:
            continue
        snippet = page["snippet"]
        decision = _DECISION.search(snippet)
        if not decision or actions and decision[1].lower() not in actions:
            continue
        action = _ACTIONS[decision[1].lower()][0]
        rows.append(
            dict(
                title=f"美联储 FOMC 声明 · {action}联邦基金利率目标区间",
                url=url,
                source=page["source"],
                date=day,
                snippet=snippet[decision.start() :][:660],
            )
        )
    if not checked:
        raise ValueError("未取得可核实的美联储声明正文或发布时间。")
    return sorted(rows, key=lambda s: (s["date"], s["url"]), reverse=True)[:limit]
