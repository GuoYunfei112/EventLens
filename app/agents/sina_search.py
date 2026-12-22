"""Dated Sina news index results. Publication times still require the original article."""

from datetime import date, datetime, time, timedelta, timezone
from html import unescape
import json
import re
from time import monotonic

import requests

from .discovery_intent import SENSITIVE, valid_day

_ENDPOINT = "https://search.sina.com.cn/api/news"
_CN = timezone(timedelta(hours=8))
_MAX_BYTES = 512_000
_ARTICLE = re.compile(
    r"https://(?:finance|news)\.sina\.com\.cn/(?:[A-Za-z0-9_-]+/)*"
    r"(\d{4}-\d{2}-\d{2})/doc-[A-Za-z0-9]+\.shtml"
    r"|https://cj\.sina\.com\.cn/articles/view/[0-9]+/[A-Za-z0-9]+",
    re.ASCII,
)


def allowed_article(url):
    """Only direct, query-free links to public articles on known Sina hosts."""
    return isinstance(url, str) and len(url) <= 500 and _ARTICLE.fullmatch(url) is not None


def _fetch(params):
    # One public request, no inherited credentials or redirects. Do not surface request URLs on errors.
    deadline = monotonic() + 7
    try:
        with requests.Session() as http:
            http.trust_env = False
            with http.get(
                _ENDPOINT, params=params, stream=True, timeout=(3, 4), allow_redirects=False
            ) as response:
                if response.status_code != 200:
                    raise ValueError("新浪新闻检索暂不可用，请尝试其他来源。")
                raw = bytearray()
                for chunk in response.iter_content(16384):
                    if monotonic() > deadline or len(raw) + len(chunk) > _MAX_BYTES:
                        raise ValueError("新浪新闻检索超时或数据过大。")
                    raw.extend(chunk)
    except (requests.RequestException, OSError):
        raise ValueError("新浪新闻检索连接失败，请稍后重试。") from None
    try:
        data = json.loads(raw.decode("utf-8-sig"))["data"]["list"]
        if isinstance(data, list):
            return data
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    raise ValueError("新浪新闻检索没有返回可解析的结果列表。")


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    text = unescape(value[:4000])
    text = re.sub(r"<[^>]{1,300}>", "", text)
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", " ", text)
    return " ".join(text.split())[:limit]


def _item(row, start, end):
    if not isinstance(row, dict) or not isinstance(row.get("url"), str):
        return None
    url = row["url"].removesuffix("?from=pcsearch")
    if not allowed_article(url):
        return None
    stamp = row.get("time") or row.get("dataTime")
    if not isinstance(stamp, str) or len(stamp) != 19:
        return None
    try:
        day = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S").date().isoformat()
    except ValueError:
        return None
    if not start <= day <= end:
        return None
    path_date = _ARTICLE.fullmatch(url)[1]
    if path_date and path_date != day:
        return None
    title = _text(row.get("title"), 150)
    snippet = _text(row.get("intro"), 640) or _text(row.get("searchSummary"), 640)
    if not title:
        return None
    source = _text(row.get("media_show"), 70) or _text(row.get("media"), 70) or "新浪新闻"
    return dict(title=title, url=url, source=source, date=day, snippet=snippet or title)


def search(query, start, end, limit=8):
    """Use the news index's publication range in China Standard Time and recheck every result."""
    if (
        not isinstance(query, str)
        or not re.fullmatch(r"[\w一-龥 \-·，、.《》()（）]{1,58}", query)
        or not query.strip()
        or SENSITIVE.search(query)
        or not valid_day(start)
        or not valid_day(end)
        or start > end
        or type(limit) is not int
        or not 1 <= limit <= 30
    ):
        raise ValueError("请核对新浪新闻检索的公开关键词、起止日期和条数。")
    end = min(end, datetime.now(_CN).date().isoformat())
    if start > end:
        return []
    params = {
        "q": query.strip(),
        "tp": "news",
        "sort": 0,
        "page": 1,
        "size": min(30, max(10, 2 * limit)),
        "from": "search_result",
        "stime": int(datetime.combine(date.fromisoformat(start), time.min, _CN).timestamp()),
        "etime": int(datetime.combine(date.fromisoformat(end), time.max, _CN).timestamp()),
    }
    found = {}
    for row in _fetch(params)[:30]:
        item = _item(row, start, end)
        if item:
            found.setdefault(item["url"], item)
            if len(found) >= limit:
                break
    return list(found.values())
