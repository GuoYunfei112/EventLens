"""Public Chinese news discovery, independent of the model and its credentials.

Dates from a search index constrain the shortlist. Only a separate read of the
article can establish the publication time for event-window calculations.
"""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from html import unescape
import json
import re
from time import monotonic

import requests

from .discovery_intent import SENSITIVE

_CN = timezone(timedelta(hours=8))
_MAX_BYTES = 700_000
_EAST = "https://search-api-web.eastmoney.com/search/jsonp"
_EAST_LINK = re.compile(
    r"https://(?:finance|forex|stock|insurance|fund|bank|bond|money|hk|global|futures)"
    r"\.eastmoney\.com/a/\d{18}\.html"
)


def _plain(value, length):
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^<>]{0,180}>", "", unescape(value[:3200]))
    return " ".join(re.sub(r"[\x00-\x1f<>]", " ", value).split())[:length]


def _request(url, params, referer, deadline):
    left = deadline - monotonic()
    if left <= 0:
        raise TimeoutError()
    raw = bytearray()
    with requests.Session() as client:
        client.trust_env = False
        with client.get(
            url,
            params=params,
            headers={"User-Agent": "EventLens/1.0", "Referer": referer},
            stream=True,
            allow_redirects=False,
            timeout=(min(left, 2.5), min(left, 3.5)),
        ) as response:
            if response.status_code != 200:
                raise ValueError()
            for block in response.iter_content(16384):
                if monotonic() > deadline or len(raw) + len(block) > _MAX_BYTES:
                    raise ValueError()
                raw.extend(block)
    return raw.decode("utf-8-sig").strip()


def _east(query, deadline):
    options = dict(
        searchScope="default", sort="default", pageIndex=1, pageSize=80, preTag="<em>", postTag="</em>"
    )
    data = dict(
        uid="",
        keyword=query,
        type=["cmsArticleWebOld"],
        client="web",
        clientType="web",
        clientVersion="curr",
        param=dict(cmsArticleWebOld=options),
    )
    params = dict(cb="searchresult", param=json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    raw = _request(_EAST, params, "https://so.eastmoney.com/", deadline).removesuffix(";").strip()
    # Decode exactly one known JSONP wrapper. Never execute the response.
    if not (raw.startswith("searchresult(") and raw.endswith(")")):
        raise ValueError()
    obj = json.loads(raw[len("searchresult(") : -1])
    if not isinstance(obj, dict) or obj.get("code") != 0 or not isinstance(obj.get("result"), dict):
        raise ValueError()
    rows = obj["result"].get("cmsArticleWebOld")
    if rows is None and obj.get("hitsTotal") == 0:
        return []
    if not isinstance(rows, list):
        raise ValueError()
    hits = []
    for item in rows[:80]:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not _EAST_LINK.fullmatch(url):
            continue
        try:
            day = datetime.strptime(item["date"], "%Y-%m-%d %H:%M:%S").date()
        except (ValueError, KeyError, TypeError):
            continue
        publisher = _plain(item.get("mediaName"), 50)
        hits.append(
            dict(
                title=_plain(item.get("title"), 150),
                url=url,
                date=day.isoformat(),
                source="东方财富" + (" · " + publisher if publisher and publisher != "东方财富" else ""),
                snippet=_plain(item.get("content"), 660),
            )
        )
    return hits


_CNS = "https://sou.chinanews.com.cn/search.do"
_CNS_LINK = re.compile(r"https://www\.chinanews\.com\.cn/[a-z]{1,12}/\d{4}/\d\d-\d\d/\d{6,12}\.shtml")
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="finance-news")


def _cns(query, start, end, deadline):
    params = dict(q=query, startDate=start, endDate=end, sortType="_score")
    raw = _request(_CNS, params, "https://sou.chinanews.com.cn/", deadline)
    # The public results page embeds a JSON array. Do not evaluate the script.
    marker = re.search(r"(?m)^[ \t]*var\s+docArr\s*=\s*", raw)
    if not marker:
        raise ValueError()
    rows, idx = json.JSONDecoder().raw_decode(raw, marker.end())
    if not isinstance(rows, list) or not raw[idx:].lstrip().startswith(";"):
        raise ValueError()
    hits = []
    for item in rows[:30]:
        if not isinstance(item, dict):
            continue
        link = item.get("url")
        if not isinstance(link, str):
            continue
        url = link.replace("http://", "https://", 1) if link.startswith("http://") else link
        if not _CNS_LINK.fullmatch(url):
            continue
        try:
            # Older archived articles have only a creation timestamp.
            day = datetime.strptime(
                item.get("pubtime") or item.get("createtime"), "%Y-%m-%d %H:%M:%S"
            ).date()
        except (ValueError, TypeError):
            continue
        title = item.get("title")
        if isinstance(title, list) and title:
            title = title[0]
        hits.append(
            dict(
                title=_plain(title, 150),
                url=url,
                date=day.isoformat(),
                source="中国新闻网",
                snippet=_plain(item.get("content_without_tag"), 660),
            )
        )
    return hits


def _score(row, terms):
    # The finance index can return matches on one character or a generic second
    # keyword alone. A company plus a topic should not return unrelated issuers.
    title = row["title"].casefold()
    text = title + " " + row["snippet"].casefold()
    matched = sum(t in text for t in terms)
    if matched > len(terms) / 2:
        return 3 * matched + sum(t in title for t in terms)
    pairs = {
        term[i : i + 2]
        for term in terms
        if re.fullmatch(r"[\u3400-\u9fff]+", term)
        for i in range(len(term) - 1)
    }
    if len(terms) == 1 and pairs and sum(p in text for p in pairs) >= len(pairs) * 0.55:
        return 1
    return 0


def search(query, start, end, limit=8):
    """Return dated links only. Search failure is distinct from no matching result."""
    if (
        not isinstance(query, str)
        or not 1 <= len(query.strip()) <= 58
        or SENSITIVE.search(query)
        or not re.fullmatch(r"[\w一-龥 \-·，、.《》()（）]+", query)
        or type(limit) is not int
        or not 1 <= limit <= 30
    ):
        raise ValueError("请使用简短的公开财经关键词和有效的条数。")
    try:
        left, right = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError):
        raise ValueError("检索日期请使用 YYYY-MM-DD。") from None
    if left > right or start != left.isoformat() or end != right.isoformat():
        raise ValueError("请检查公开检索的日期范围。")
    right = min(right, datetime.now(_CN).date())
    if right < left:
        return []
    end = right.isoformat()
    # Date bounds are sent separately. Do not split a six-digit ticker.
    topic = re.sub(r"(?<!\d)20\d{2}(?:年|(?=\s|$))", " ", query).strip()
    terms = list(dict.fromkeys(re.findall(r"[a-z]股|[a-z0-9]+|[\u3400-\u9fff]+", topic.casefold())))
    specific = [t for t in terms if t not in {"新闻", "公告", "最新", "事件", "报道", "资讯"}]
    terms = specific or terms
    if not terms:
        return []
    deadline = monotonic() + 6
    jobs = [_POOL.submit(_cns, topic, start, end, deadline)]
    # Eastmoney is a recent-news index without a custom archive range.
    if right >= datetime.now(_CN).date() - timedelta(days=190):
        jobs.append(_POOL.submit(_east, topic, deadline))
    done, pending = wait(jobs, timeout=max(0.0, deadline - monotonic()))
    for job in pending:
        job.cancel()
    success = False
    hits = {}
    for job in jobs:
        if job not in done:
            continue
        try:
            items = job.result()
        except (ValueError, TypeError, OSError, RecursionError, requests.RequestException):
            continue
        success = True
        for item in items:
            if not item["title"] or not start <= item["date"] <= end:
                continue
            score = _score(item, terms)
            if score:
                hits.setdefault(item["url"], (score, item))
    if not success:
        raise ValueError("财经资讯检索暂不可用，请稍后重试或查询官方来源。")
    results = sorted(hits.values(), key=lambda x: (x[0], x[1]["date"]), reverse=True)
    return [row for _, row in results[:limit]]
