"""Bounded event lookup. Only search_events() goes online, on explicit opt-in.

The offline calendar is an index of dated public facts, never price outcomes.
A publication is a possible lead. No code opens URLs returned by either provider.
"""
import csv
import html
import json
import re
import threading
import time
import unicodedata
from collections import deque
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import requests

_ROOT = Path(__file__).resolve().parents[1]
_CST = timezone(timedelta(hours=8))
_NEWS = "https://www.news.cn/"
_PROJECT = {
    "2020-02-03": ("上海证券交易所", "春节复市 春节后复市 疫情复市", "春节延长休市后恢复交易，公告日期早于复市日。"),
    "2022-03-16": ("中国证监会", "金融委会议 金融委 316会议", "金融委召开专题会议，讨论经济与资本市场相关问题。"),
    "2024-09-24": ("中国证监会", "九二四 九二四政策 924政策 924新政 央行降准 央行降息 降准降息", "国新办举行金融支持经济高质量发展新闻发布会。"),
}
# (local event date, title, aliases, source, evidence, summary, optional earliest
# A-share observation date). The caller aligns non-trading dates to its calendar.
_FACTS = (
    ("2018-07-06", "中美首批加征关税措施实施", "中美贸易战 中美贸易摩擦 301关税", "商务部",
     "https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2018/art_9fc2b157d4884df7bad6580382f04e91.html",
     "首批部分商品的加征关税措施开始实施，此前已有公告。", ""),
    ("2023-08-27", "证券交易印花税减半公告", "印花税下调 印花税减半 下调印花税 降低印花税 证券印花税", "财政部",
     "https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm",
     "8 月 27 日公告，8 月 28 日开始实施。", "2023-08-28"),
    ("2024-04-12", "资本市场新国九条发布", "国九条 新国九条", "中国证监会",
     "https://www.csrc.gov.cn/csrc/c100029/c7473708/content.shtml",
     "证监会召开发布会，说明资本市场监管和风险防范相关安排。", ""),
    ("2024-09-18", "美联储宣布降息 50 个基点", "美联储降息 美联储首次降息 美国降息 FOMC降息", "美联储",
     "https://www.federalreserve.gov/newsevents/pressreleases/monetary20240918a.htm",
     "美东时间 9 月 18 日公布议息决定，北京时间已是 9 月 19 日。", "2024-09-19"),
    ("2024-12-18", "美联储宣布降息 25 个基点", "美联储降息 美国降息 FOMC降息", "美联储",
     "https://www.federalreserve.gov/newsevents/pressreleases/monetary20241218a.htm",
     "美东时间 12 月 18 日公布议息决定，北京时间已是 12 月 19 日。", "2024-12-19"),
    ("2025-01-20", "DeepSeek 发布 R1 模型", "DeepSeek DeepSeekR1 DeepSeek发布 深度求索 R1发布", "DeepSeek",
     "https://api-docs.deepseek.com/updates/",
     "官方更新日志记录推理模型发布日。该日与后续海外市场反应日需分开。", ""),
    ("2025-04-02", "美国宣布对等关税", "特朗普关税 特朗普对等关税 美国对等关税 对等关税 关税战 美国关税 关税冲击 美国加征关税", "新华社",
     _NEWS + "20250403/9022aff709384a12b980abeab9cc270f/c.html",
     "特朗普于美国当地时间 4 月 2 日签署行政令，对应北京时间 4 月 3 日。公告日与税率生效日不同。", "2025-04-03"),
    ("2025-04-04", "中国公布对美加征关税反制措施", "关税反制 对美反制 反制关税 中国反制 中美关税战", "财政部",
     "https://gss.mof.gov.cn/gzdt/zhengcejiedu/202504/t20250404_3961452.htm",
     "国务院关税税则委员会公布对原产于美国的进口商品加征关税的安排。公告当日 A 股休市。", "2025-04-07"),
    ("2025-04-07", "中央汇金公告再次增持 ETF", "汇金增持 汇金增持ETF 汇金救市 中央汇金 国家队增持", "新华社",
     _NEWS + "20250407/b92f3f170c914b83a261e7d9daf4f928/c.html",
     "公告称已增持交易型开放式指数基金。公告日无法确定具体买入时点。", ""),
    ("2025-04-25", "中共中央政治局会议研究经济工作", "政治局会议 中央政治局会议 425政治局会议", "新华社",
     _NEWS + "20250425/d94557f69af84e908fa9ee2e2af444ec/c.html",
     "会议讨论经济形势和政策安排，所引报道发表于当日下午。", ""),
    ("2025-05-07", "央行宣布降准降息等金融政策", "央行降准 央行降息 降准降息 一揽子金融政策", "中国证监会",
     "https://www.csrc.gov.cn/csrc/c106311/c7555758/content.shtml",
     "国新办发布会介绍稳市场稳预期的金融政策，措施具体生效日各异。", ""),
    ("2025-05-12", "中美日内瓦经贸会谈联合声明发布", "日内瓦会谈 日内瓦谈判 关税休战 中美关税谈判 中美关税休战", "商务部",
     "https://www.mofcom.gov.cn/syxwfb/art/2025/art_9748270381e54001bc291213ec6ee778.html",
     "当地时间 5 月 12 日上午 9 时发布声明，对应北京时间 15 时，下一交易日便于观察完整反应。", "2025-05-13"),
    ("2025-07-01", "中央财经委员会第六次会议", "反内卷 治理低价无序竞争 统一大市场 中央财经委会议 中央财委会", "新华社",
     _NEWS + "20250701/78dcdf7d9b4e47899b7e1b1bdb31d288/c.html",
     "会议讨论全国统一大市场建设和低价无序竞争。所引报道发表于当日收盘后。", "2025-07-02"),
    ("2025-07-09", "国家统计局发布 6 月居民消费价格", "CPI CPI数据 居民消费价格指数 六月CPI", "国家统计局",
     "https://www.stats.gov.cn/sj/zxfb/202507/t20250709_1960370.html",
     "统计月份为 6 月，数据在 7 月对外公布。", ""),
    ("2025-07-15", "国家统计局公布上半年经济数据", "GDP 半年报GDP 上半年GDP 二季度GDP 半年经济数据", "国家统计局",
     "https://www.stats.gov.cn/sj/zxfbhjd/202507/t20250715_1960414.html",
     "国家统计局发布上半年国内生产总值初步核算结果及主要经济指标。", ""),
    ("2025-07-19", "雅鲁藏布江下游水电工程开工", "雅下水电 雅鲁藏布江 雅下工程 雅江水电站 雅鲁藏布江水电站 雅鲁藏布江大坝 雅江水电 雅下水电站", "新华社",
     _NEWS + "20250719/88ebff56443d466998c36182e2ca2dfa/c.html",
     "西藏林芝举行开工仪式。当天为周六，首个后续交易日为 7 月 21 日。", "2025-07-21"),
    ("2025-07-24", "第二十五次中国欧盟领导人会晤", "中欧峰会 中欧领导人会晤 中欧会晤", "新华社",
     _NEWS + "20250724/bb781826f666406c82d60e7f4f37d5e6/c.html",
     "中欧领导人在北京举行会晤。所引报道发表于收盘后。", "2025-07-25"),
    ("2025-07-28", "中美斯德哥尔摩经贸会谈开始", "中美经贸会谈 中美会谈 斯德哥尔摩会谈 瑞典谈判 中美贸易谈判", "新华社",
     _NEWS + "20250728/306b593eee63414ea65373c0c66eab51/c.html",
     "两国经贸团队在瑞典会谈。所引报道发表于北京时间当晚。", "2025-07-29"),
    ("2025-07-30", "中共中央政治局会议部署下半年经济工作", "政治局会议 中央政治局会议 730政治局会议", "新华社",
     _NEWS + "20250730/fdecc6fc02094666a4c8205f4072c1e9/c.html",
     "会议分析经济形势并部署下半年工作。所引报道发表于当日下午。", ""),
    ("2025-07-31", "7 月中国采购经理指数公布", "PMI 制造业PMI 采购经理指数", "国家统计局",
     "https://www.stats.gov.cn/xxgk/sjfb/zxfb2020/202507/t20250731_1960551.html",
     "国家统计局发布 7 月制造业与非制造业采购经理指数。", ""),
    ("2025-08-09", "国家统计局发布 7 月居民消费价格", "CPI CPI数据 居民消费价格指数 七月CPI", "国家统计局",
     "https://www.stats.gov.cn/xxgk/sjfb/zxfb2020/202508/t20250809_1960635.html",
     "统计月份为 7 月，公布日为周六，顺延到 8 月 11 日。", "2025-08-11"),
    ("2025-08-31", "8 月中国采购经理指数公布", "PMI 制造业PMI 采购经理指数", "国家统计局",
     "https://www.stats.gov.cn/sj/zxfbhjd/202508/t20250831_1960937.html",
     "国家统计局于周日发布 8 月采购经理指数，顺延到 9 月 1 日。", "2025-09-01"),
)


def _key(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).lower()


@lru_cache(maxsize=1)
def _calendar():
    facts = list(_FACTS)
    try:
        with (_ROOT / "data/system_events.csv").open(encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                source, synonyms, note = _PROJECT.get(row["event"], ("项目资料", "", row["name"]))
                facts.append((row["event"], row["name"], synonyms, source, row["source"], note, ""))
    except (OSError, KeyError, UnicodeError, csv.Error):
        pass
    return tuple(((_key(title), *map(_key, aliases.split())),
                  dict(date=day, title=title, source=name, url=url, snippet=snippet,
                       date_kind="event", reaction_date=observed or day))
                 for day, title, aliases, name, url, snippet, observed in facts)


def exact_name(query):
    """Shortcut for unambiguous names without needing network access."""
    key = _key(query)
    return bool(key and any(key in names for names, _ in _calendar()))


def _score(key, labels):
    if not key:
        return 1
    if key in labels:
        return 4
    if len(key) >= 2 and any(key in s for s in labels):
        return 3
    if any(len(s) >= 3 and s in key for s in labels):
        return 2
    return 0


def _bounds(start, end, limit):
    a = date.fromisoformat(start).isoformat() if start else ""
    b = date.fromisoformat(end).isoformat() if end else ""
    if a and b and a > b:
        raise ValueError("日期顺序有误。")
    return a, b, min(30, max(1, int(limit)))


def _between(day, start, end):
    return (not start or start <= day) and (not end or day <= end)


def local_events(query, start=None, end=None, limit=6):
    """Return matching calendar evidence, never request a network resource."""
    start, end, limit = _bounds(start, end, limit)
    key = _key(query or "")
    ranked = []
    for labels, item in _calendar():
        score = _score(key, labels)
        if score and _between(item["date"], start, end):
            ranked.append((score, item))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["date"]))
    if ranked and ranked[0][0] == 4:
        ranked = [pair for pair in ranked if pair[0] == 4]
    ambiguous = len({row["date"] for _, row in ranked}) > 1
    items = [dict(row, ambiguous=ambiguous) for _, row in ranked[:limit]]
    note = "本地资料仅覆盖已核实的部分事件，日期为事件发生日或公告日。"
    if not items:
        note = "本地资料未匹配到事件。仍可核对该时段行情，缺少报道不代表没有事件。"
    return dict(items=items, note=note)


_CHANNELS = {
    "中国政府网": "https://sousuo.www.gov.cn/search-gov/data",
    "东方财富": "https://search-api-web.eastmoney.com/search/jsonp",
}
_MAX_BYTES = 700_000
_LOCK = threading.Lock()
_CALLS = deque()


def _admit():
    now = time.monotonic()
    with _LOCK:
        while _CALLS and _CALLS[0] <= now - 60:
            _CALLS.popleft()
        if len(_CALLS) >= 12:
            return False
        _CALLS.append(now)
        return True


def _download(channel, params, deadline):
    """GET only fixed hosts. No cookies, netrc, model keys or caller-supplied URLs."""
    left = deadline - time.monotonic()
    if left <= 0.1:
        raise TimeoutError()
    raw = bytearray()
    with requests.Session() as client:
        client.trust_env = False
        client.headers.update({"User-Agent": "EventLens/1.0"})
        with client.get(_CHANNELS[channel], params=params, stream=True,
                        timeout=(min(1.6, left), min(2, left)),
                        allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError("unexpected status")
            for block in response.iter_content(8192):
                if len(raw) + len(block) > _MAX_BYTES or time.monotonic() > deadline:
                    raise ValueError("response budget reached")
                raw.extend(block)
    text = raw.decode("utf-8-sig").strip()
    if channel == "东方财富":
        # Parse the single, fixed JSONP wrapper as text. Never execute code.
        text = text.removesuffix(";").strip()
        if not (text.startswith("searchresult(") and text.endswith(")")):
            raise ValueError("unexpected data")
        text = text[len("searchresult("):-1]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("unexpected data")
    return payload


def _government(query, start, end, deadline):
    params = dict(q=query, t="zhengcelibrary", type="gwyzcwjk",
                  searchfield="title", sort="score", sortType=1, p=0, n=10)
    if start and end:
        params.update(timetype="timezd", mintime=start, maxtime=end)
    payload = _download("中国政府网", params, deadline)
    if payload.get("code") not in (200, 1001):
        raise ValueError("government lookup unavailable")
    sections = (payload.get("searchVO") or {}).get("catMap", {})
    for section in sections.values():
        for item in section.get("listVO") or []:
            try:
                timestamp = datetime.fromtimestamp(int(item["pubtime"]) / 1000, tz=_CST)
            except (KeyError, TypeError, ValueError, OSError, OverflowError):
                continue
            yield item.get("title"), timestamp, item.get("url"), item.get("source")


def _finance(query, start, end, deadline):
    options = dict(searchScope="default", sort="default", pageIndex=1, pageSize=32,
                   preTag="<em>", postTag="</em>")
    data = dict(uid="", keyword=query, type=["cmsArticleWebOld"], client="web",
                clientType="web", clientVersion="curr", param=dict(cmsArticleWebOld=options))
    payload = _download("东方财富", dict(cb="searchresult", param=json.dumps(data, ensure_ascii=False)), deadline)
    if payload.get("code") != 0:
        raise ValueError("news lookup unavailable")
    for item in (payload.get("result") or {}).get("cmsArticleWebOld") or []:
        try:
            timestamp = datetime.strptime(item["date"], "%Y-%m-%d %H:%M:%S")
        except (KeyError, ValueError, TypeError):
            continue
        yield item.get("title"), timestamp, item.get("url"), item.get("mediaName")


def _plain(value, size):
    if not isinstance(value, str):
        return ""
    cleaned = re.sub(r"[<>\x00-\x1f]", " ", re.sub(r"<[^<>]{0,200}>", "", html.unescape(value[:2000])))
    return " ".join(cleaned.split())[:size]


def _candidate(channel, raw, start, end, key):
    title, stamp, url, media = raw
    if not isinstance(url, str) or len(url) > 700 or re.search(r"""[\s<>\\"'@]""", url):
        return None
    domain = "gov.cn" if channel == "中国政府网" else "eastmoney.com"
    parts = urlsplit(url)
    if parts.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)+" + re.escape(domain), parts.netloc):
        return None
    day = stamp.date().isoformat()
    title = _plain(title, 120)
    if not title or not _between(day, start, end):
        return None
    if key and key not in _key(title):
        # Reject unrelated articles returned by broad search expansion.
        return None
    media = _plain(media, 32)
    source = channel + (" · " + media if media and channel != media else "")
    after = stamp.hour >= 15
    next_day = stamp.date() + timedelta(days=int(after))
    suffix = "收盘后发布，请核对下一交易日。" if after else "须另核实事件时间。"
    return dict(title=title, date=day, url=url, source=source, date_kind="published",
                reaction_date=next_day.isoformat(), snippet=f"北京时间 {stamp:%H:%M} 发布。{suffix}")


def search_events(query, start=None, end=None, limit=6):
    """Opt-in public keyword lookup. Keep verified dates distinct from publication times."""
    start, end, limit = _bounds(start, end, limit)
    local = local_events(query, start, end, limit)
    topic = unicodedata.normalize("NFKC", query or "").strip()
    if (len(topic) > 64 or re.search(r"密钥|密码|口令|token|bearer|api.?key|sk-|https?|@|[a-z0-9_]{18,}|\d{10,}", topic, re.I)
            or re.search(r"[^\w一-龥 ·、.\-《》()“”]", topic)):
        local["note"] = "检索词可能含隐私信息或无效字符，未发送；仅使用本地资料。"
        return local
    if not _admit():
        local["note"] = "检索次数已达每分钟上限，本次只查询了本地资料。"
        return local
    deadline = time.monotonic() + 5
    rows = list(local["items"])
    seen = {_key(r["title"]) for r in rows}
    notes = []
    key = _key(topic)
    for channel, fetch, default in [("中国政府网", _government, "金融"), ("东方财富", _finance, "A股")]:
        matched = 0
        try:
            for raw in fetch(topic or default, start, end, deadline):
                item = _candidate(channel, raw, start, end, key)
                if not item or _key(item["title"]) in seen:
                    continue
                seen.add(_key(item["title"]))
                rows.append(item)
                matched += 1
            notes.append(f"{channel}匹配 {matched} 条")
        except (requests.RequestException, TimeoutError, ValueError, TypeError, AttributeError, RecursionError):
            notes.append(f"{channel}暂时不可用")
    remote = rows[len(local["items"]):]
    remote.sort(key=lambda x: x["date"], reverse=True)
    if not topic:
        notes.append("按“金融”和“A股”检索")
    notes.append("本地按事件日、在线按发布日期筛选，优先列本地记录。结果仅供核查，未穷尽消息。")
    return dict(items=(local["items"] + remote)[:limit], note="，".join(notes))
