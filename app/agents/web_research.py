"""Model-independent, dated search results. Only the separate read tool verifies timing."""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from email.utils import parsedate_to_datetime
import json
import os
import re
import threading
from time import monotonic
from urllib.parse import urlsplit
from itertools import zip_longest

import requests

from . import discovery_intent as di, fed_search, finance_search, live_search, sina_search

_CHANNELS = ThreadPoolExecutor(max_workers=6, thread_name_prefix="finance-web")
_SLOTS = threading.BoundedSemaphore(3)
_KEY = "EVENTLENS_TAVILY_API_KEY"
_API = "https://api.tavily.com/search"


def channels():
    """Expose only capabilities, never configuration values or credentials."""
    names = ["中新网", "东方财富", "新浪财经", "美联储公告"]
    if os.getenv(_KEY, "").strip():
        names.append("Tavily")
    return names


def _date(value):
    if not isinstance(value, str) or len(value) > 90:
        return ""
    if di.valid_day(value):
        return value
    try:
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            stamp = parsedate_to_datetime(value)
        if not stamp or stamp.tzinfo is None:
            return ""
        return stamp.astimezone(live_search._CN).date().isoformat()
    except (ValueError, TypeError, OverflowError, IndexError):
        return ""


def _link(url):
    # Not a fetch permission. Only live_search.read may contact article hosts.
    if not isinstance(url, str) or len(url) > 1100 or not url.startswith("https://"):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = parts.netloc.lower()
    if (
        not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host)
        or host.endswith((".local", ".internal", ".localhost", ".lan", ".home", ".onion"))
        or re.search(r'[\s\x00-\x1F<>"\\]', url)
        or re.search(r"(?:token|password|api_?key|signature|secret|authorization)=", parts.query, re.I)
    ):
        return None
    return parts._replace(netloc=host, fragment="").geturl()


def _tavily(query, start, end, limit):
    # Explicit opt-in with its own key, never the LLM key or a CLI's account.
    key = os.environ.get(_KEY, "").strip()
    if not key or not re.fullmatch(r"[!-~]{6,256}", key):
        raise ValueError("搜索凭据不可用。")
    request = dict(
        query=query,
        topic="general",
        search_depth="basic",
        max_results=limit,
        start_date=start,
        end_date=end,
        include_published_date=True,
        filter_by_published_date=True,
        include_answer=False,
        include_raw_content=False,
    )
    deadline = monotonic() + 9
    with requests.Session() as client:
        client.trust_env = False
        with client.post(
            _API,
            json=request,
            headers={"Authorization": "Bearer " + key},
            allow_redirects=False,
            stream=True,
            timeout=(3, 5),
        ) as r:
            if r.status_code != 200:
                raise ValueError("通用搜索接口暂时不可用。")
            data = bytearray()
            for chunk in r.iter_content(16384):
                if monotonic() > deadline or len(data) + len(chunk) > 1_000_000:
                    raise ValueError("通用搜索超时或响应过大。")
                data.extend(chunk)
    if key.encode() in data:
        raise ValueError("搜索结果中包含敏感信息。")
    rows = json.loads(data).get("results")
    if not isinstance(rows, list):
        raise ValueError("通用搜索响应格式异常。")
    return [
        dict(
            title=row.get("title"),
            snippet=row.get("content"),
            url=row.get("url"),
            date=_date(row.get("published_date")),
        )
        for row in rows[:limit]
        if isinstance(row, dict)
    ]


def _normalize(row, channel, start, end):
    if not isinstance(row, dict):
        return None
    link = _link(row.get("url"))
    day = row.get("date")
    if not link or not di.valid_day(day) or not start <= day <= end:
        return None

    def clean(key, size):
        value = row.get(key)
        return live_search._clean(value)[:size] if isinstance(value, str) else ""

    title = clean("title", 150)
    if not title:
        return None
    publisher = clean("source", 70) or urlsplit(link).netloc
    if channel == "财经资讯":
        host = urlsplit(link).netloc
        if host.endswith(".eastmoney.com"):
            channel = "东方财富"
        elif host in ("www.chinanews.com.cn", "www.chinanews.com"):
            channel = "中新网"
    readable = live_search.allowed_article(link)
    return dict(
        title=title,
        url=link,
        date=day,
        source=publisher,
        snippet=clean("snippet", 660),
        verified=False,
        session="",
        channel=channel,
        readable=readable,
        timing="网页检索线索，需核对原文及发布时间。"
        if readable
        else "仅有检索摘要，暂不支持自动核对原文。",
    )


def _collect(query, start, end, limit):
    sources = {}
    if fed_search.supports(query):
        sources["美联储公告"] = fed_search.search
    sources["财经资讯"] = finance_search.search
    sources["新浪财经"] = sina_search.search
    if os.environ.get(_KEY, "").strip():
        sources["Tavily"] = _tavily
    futures = {
        name: _CHANNELS.submit(search, query, start, end, limit) for name, search in sources.items()
    }
    done, pending = wait(futures.values(), timeout=15)
    for task in pending:
        task.cancel()
    batches = []
    notes = []
    for name, task in futures.items():
        try:
            if task not in done:
                raise TimeoutError()
            raw = task.result()
            if not isinstance(raw, list):
                raise ValueError()
            batch = [item for row in raw[: limit * 2] if (item := _normalize(row, name, start, end))]
        except Exception:
            # External errors may contain request details. Never pass them to the model.
            notes.append(name + "暂不可用。")
            continue
        batches.append(batch)
    items = {}
    for group in zip_longest(*batches):
        for row in group:
            if row and row["url"] not in items and len(items) < limit:
                items[row["url"]] = row
    if not batches:
        raise ValueError("扩展检索服务暂不可用，请稍后重试或改查官方目录。")
    notes.append(
        "检索日期按北京时间筛选。优先 read 可核对的编号，未经原文核实的索引日期不能用于事件估计。"
    )
    return dict(
        items=list(items.values()),
        notes=notes,
        channels=list(dict.fromkeys(row["channel"] for row in items.values())),
    )


def search(query, start, end, limit=8):
    """A bounded search with no model, account context, filesystem access or chat history."""
    if (
        not isinstance(query, str)
        or not 1 <= len(query.strip()) <= 58
        or di.SENSITIVE.search(query)
        or not re.fullmatch(r"[\w一-龥 \-·，、.《》()（）]+", query)
        or re.search(
            r"\.(?:csv|xlsx?|docx?|pdf|json|env|py)\b|私钥|口令|credential|secret|tvly-", query, re.I
        )
    ):
        raise ValueError("请使用公开财经关键词，不要提供地址、文件或私密信息。")
    if not di.valid_day(start) or not di.valid_day(end) or type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("请核对检索时段和条数。")
    end = min(end, datetime.now(live_search._CN).date().isoformat())
    if start > end:
        raise ValueError("检索日期范围无效。")
    if not _SLOTS.acquire(blocking=False):
        raise ValueError("检索任务较多，请稍后再试。")
    try:
        return _collect(query.strip(), start, end, limit)
    finally:
        _SLOTS.release()
