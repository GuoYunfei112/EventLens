"""Read-only, opt-in mainland market lookup. No calls are made at import time.

Call only after a user opts in to public quotes. A symbol search sends the
short security name, never the research question or the chat transcript.
"""
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import re
from time import monotonic
import unicodedata

import requests


_SEARCH = "https://searchadapter.eastmoney.com/api/suggest/get"
_DAILY = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_SHANGHAI = timezone(timedelta(hours=8))
_INDEXES = {
    "000001": ("上证综指", "上证指数", "沪指", "上证综合指数"),
    "000300": ("沪深300", "沪深三百", "沪深300指数"),
    "000905": ("中证500", "中证五百", "中证500指数"),
    "399006": ("创业板指", "创业板指数", "创业板"),
    "000016": ("上证50", "上证50指数"),
    "000852": ("中证1000", "中证1000指数"),
    "399001": ("深证成指", "深成指", "深证成份指数"),
    "000688": ("科创50", "科创50指数"),
}
_ALLOWED_NAME = re.compile(r"[\u3400-\u9fffA-Za-z0-9*·\-]{2,16}")
_CODE = re.compile(r"[0-9]{6}")
_QUALIFIED = re.compile(r"(?:(sh|sz))?([0-9]{6})(?:\.(sh|sz))?", re.I)


def _ticker(value):
    match = _QUALIFIED.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    prefix, code, suffix = match.groups()
    if prefix and suffix:
        return None
    return code, (prefix or suffix or "").lower()


def _symbol(code, kind):
    if not isinstance(code, str) or not _CODE.fullmatch(code):
        return None
    if kind == "index":
        if code.startswith("000"):
            return "sh" + code
        if code.startswith("399"):
            return "sz" + code
    elif kind == "stock":
        if code.startswith(("600", "601", "603", "605", "688", "689")):
            return "sh" + code
        if code.startswith(("000", "001", "002", "003", "300", "301")):
            return "sz" + code
    return None


def _get(url, params, deadline):
    """Bound response size and wait; public providers never receive credentials."""
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise requests.Timeout()
    with requests.Session() as session:
        session.trust_env = False
        with session.get(url, params=params, allow_redirects=False, stream=True,
                         timeout=(min(2, remaining), min(3, remaining))) as response:
            if response.status_code != 200:
                raise requests.RequestException()
            buf = bytearray()
            for chunk in response.iter_content(16384):
                if monotonic() > deadline:
                    raise requests.Timeout()
                if len(buf) + len(chunk) > 1000000:
                    raise ValueError("超出行情响应大小限制")
                buf.extend(chunk)
            return json.loads(buf)


def _name(value):
    if isinstance(value, str):
        value = unicodedata.normalize("NFKC", value).strip().replace(" ", "")
        if _ALLOWED_NAME.fullmatch(value):
            return value
    return ""


def resolve_symbol(query: str) -> dict | None:
    """Look up a short ticker or company name. Ambiguous names require clarification."""
    if not isinstance(query, str) or len(query) > 32:
        return None
    q = unicodedata.normalize("NFKC", query).strip().replace(" ", "")
    for code, aliases in _INDEXES.items():
        if q in aliases:
            return {"code": code, "kind": "index", "name": aliases[0]}
    # e.g. 000001.SZ and SH000001 are different securities.
    coded = _ticker(q)
    market = None
    if coded:
        q, market = coded
        if q in _INDEXES and market and _symbol(q, "index").startswith(market):
            return {"code": q, "kind": "index", "name": _INDEXES[q][0]}
    elif (not _name(q) or q.isdigit() or
          re.search(r"怎样|如何|分析|股价|复盘|涨跌|成交量|异常|波动|APIKEY|TOKEN", q.upper())):
        return None
    try:
        data = _get(_SEARCH, {"type": 14, "count": 10, "input": q}, monotonic()+4)
        matches = {}
        exact = {}
        for item in (data["QuotationCodeTable"]["Data"] or [])[:10]:
            kind = {"AStock": "stock", "Index": "index"}.get(item.get("Classify"))
            code = item.get("Code")
            symbol = _symbol(code, kind)
            name = _name(item.get("Name"))
            if not symbol or not name or market and not symbol.startswith(market):
                continue
            expected_id = ("1." if symbol.startswith("sh") else "0.") + code
            if item.get("QuoteID") != expected_id:
                continue
            value = {"code": code, "name": name, "kind": kind}
            if (coded and q == code) or (not coded and q.upper() == name.upper()):
                exact[symbol] = value
            elif not coded and q.upper() in name.upper():
                matches[symbol] = value
        results = exact or matches
        if len(results) == 1:
            return next(iter(results.values()))
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _complete_day():
    # Exclude the current day until the close has had time to populate.
    now = datetime.now(_SHANGHAI)
    return now.date() - timedelta(days=int(now.time() < time(15, 15)))


def _daily_chunk(symbol, first, last, adj, deadline):
    # At most 730 calendar days per call, well under the provider's 640-bar limit.
    param = f"{symbol},day,{first},{last},640,{adj}"
    data = _get(_DAILY, {"param": param}, deadline)
    if data["code"] != 0:
        raise ValueError("行情请求未成功")
    info = data["data"][symbol]
    meta = (info.get("qt") or {}).get(symbol)
    if meta and meta[2] != symbol[2:]:
        raise ValueError("标的代码不符")
    name = _name(meta[1]) if meta else ""
    # Never splice raw and adjusted stock prices across chunks.
    rows = info[adj + "day"]
    if not isinstance(rows, list) or len(rows) > 640:
        raise ValueError("行情类型不符")
    result = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            raise ValueError("日线字段缺失")
        d = date.fromisoformat(row[0])
        if d < first or d > last:
            continue
        close, volume = float(row[2]), float(row[5])
        if not (math.isfinite(close) and math.isfinite(volume)) or close <= 0 or volume < 0:
            raise ValueError("价量无效")
        if volume == 0:
            continue
        stamp = d.isoformat()
        item = {"date": stamp, "close": close, "volume": volume}
        if stamp in result and result[stamp] != item:
            raise ValueError("同日行情冲突")
        result[stamp] = item
    return result, name, _DAILY + "?param=" + param


def fetch_series(code: str, start: str, end: str, kind: str = "stock") -> dict:
    """Use one provider and price convention throughout; no interpolation or filling."""
    code, market = _ticker(code) or ("", "")
    symbol = _symbol(code, kind)
    if symbol and not symbol.startswith(market):
        symbol = None
    index = kind == "index"
    basis = "指数原始点位" if index else "股票后复权收盘价"
    label = _INDEXES[code][0] if index and code in _INDEXES else code
    out = {"rows": [], "name": label if symbol else "", "source": "腾讯证券日 K",
           "url": "", "note": "",
           "basis": basis, "volume_unit": "手", "urls": []}
    if not symbol:
        return {**out, "note": "目前支持沪深 A 股及 000、399 开头的沪深指数，请核对六位代码和类型。"}
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first > last or (last-first).days >= 730*6:
            raise ValueError()
    except (ValueError, TypeError):
        return {**out, "note": "请提供有效日期，单次查询范围最多 4380 个自然日。"}
    cutoff = _complete_day()
    last = min(last, cutoff)
    if first > last:
        return {**out, "note": "该区间尚无已收盘行情。"}
    deadline = monotonic() + 9
    prices = {}
    try:
        while first <= last:
            stop = min(first+timedelta(days=729), last)
            part, name, url = _daily_chunk(symbol, first, stop, "" if index else "hfq", deadline)
            if name and not (index and code in _INDEXES):
                out["name"] = name
            out["urls"].append(url)
            out["url"] = url
            prices.update(part)
            first = stop + timedelta(days=1)
    except requests.Timeout:
        out["note"] = "腾讯日 K 请求超时，请稍后再试。"
    except requests.RequestException:
        out["note"] = "腾讯日 K 当前不可用，请检查网络或稍后重试。"
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError):
        out["note"] = "未取得符合口径的完整行情，请检查代码、上市时间和日期范围。"
    else:
        if prices:
            out["rows"] = [prices[day] for day in sorted(prices)]
            out["note"] = (f"{basis}，成交量按原始手数统计。"
                           f"实际覆盖 {min(prices)} 至 {max(prices)}，共 {len(prices)} 日。"
                           "停牌和缺失日未补值。")
        else:
            out["note"] = "所选日期内没有有效交易记录。"
    return out
