"""Opt-in BaoStock tools. The caller authorizes network access before run().

One anonymous BaoStock session per short-lived child process. Never pass the
question, files, model responses or credentials to a financial data provider.
"""

from contextlib import redirect_stdout
from datetime import date, datetime
import io
import json
from math import isfinite
from pathlib import Path
import socket
from statistics import median
import subprocess
import sys

from . import quote_source
from .market_data import STOCKS, _date


ROOT = Path(__file__).resolve().parents[1]
TITLES = {"valuation": "历史估值与换手率", "statements": "已披露的盈利指标"}
_SOURCE = {
    "valuation": "BaoStock · query_history_k_data_plus",
    "statements": "BaoStock · query_profit_data",
}
_DOC = {
    "valuation": "https://baostock.com/mainContent?file=DailyUpdates.md",
    "statements": "https://baostock.com/mainContent?file=seasonProfit.md",
}
_DAILY = ("date", "code", "tradestatus", "peTTM", "pbMRQ", "turn")
_FINANCIAL = ("roeAvg", "npMargin", "gpMargin", "netProfit", "epsTTM", "MBRevenue")


def _bounds(name, code, start, end):
    if not isinstance(name, str) or name not in TITLES:
        raise ValueError("请选择个股估值或财报。")
    if not isinstance(code, str) or len(code) != 8 or quote_source._symbol(code[2:], "stock") != code:
        raise ValueError("估值和财报工具仅支持沪深个股，例如 sh600519，不能用于指数。")
    first, last = _date(start, "开始日期"), _date(end, "截止日期")
    if first > last:
        raise ValueError("开始日期不能晚于截止日期。")
    if name == "valuation":
        latest = quote_source._complete_day()
    else:
        latest = datetime.now(quote_source._SHANGHAI).date()
        if last.year < 2007:
            raise ValueError("BaoStock 季频盈利指标从 2007 年起提供。")
    if first > latest:
        raise ValueError("指定区间尚无可用的已披露或已收盘数据。")
    return min(last, latest).isoformat()


def _read_rows(reply, required):
    if reply.error_code != "0":
        raise ValueError("BaoStock 查询未成功，请核实代码或稍后重试。")
    rows = []
    while reply.next():
        values = reply.get_row_data()
        if not set(required) <= set(reply.fields) or len(values) != len(reply.fields):
            raise ValueError("BaoStock 返回的字段不完整。")
        rows.append(dict(zip(reply.fields, values)))
    if reply.error_code != "0":
        raise ValueError("BaoStock 数据传输中断，请稍后重试。")
    return rows


def _fetch(bs, name, code, start, end):
    symbol = code[:2] + "." + code[2:]
    if bs.login().error_code != "0":
        raise ValueError("BaoStock 连接失败，请检查网络或稍后重试。")
    try:
        if name == "valuation":
            return _read_rows(
                bs.query_history_k_data_plus(
                    symbol, ",".join(_DAILY), start_date=start, end_date=end, frequency="d", adjustflag="3"
                ),
                _DAILY,
            )
        # BaoStock addresses fiscal quarters rather than dates of publication.
        # Include last year's quarters, particularly the previous annual report.
        result = []
        for year in range(max(int(start[:4]) - 1, 2007), int(end[:4]) + 1):
            for q, suffix in enumerate(("03-31", "06-30", "09-30", "12-31"), 1):
                period = f"{year}-{suffix}"
                if period > end:
                    break
                rows = _read_rows(
                    bs.query_profit_data(code=symbol, year=year, quarter=q), ("code", "statDate", "pubDate")
                )
                if any(row["statDate"] != period for row in rows):
                    raise ValueError("BaoStock 返回的财报期末与请求不符。")
                result.extend(rows)
        return result
    finally:
        bs.logout()


def _worker():
    try:
        name, code, start, end = json.load(sys.stdin)
        end = _bounds(name, code, start, end)
        with redirect_stdout(io.StringIO()):
            import baostock as bs

            socket.setdefaulttimeout(8)
            rows = _fetch(bs, name, code, start, end)
        return {"rows": rows}
    except ImportError:
        return {"error": "当前环境尚未安装 BaoStock。"}
    except ValueError as exc:
        return {"error": str(exc) if str(exc).startswith("BaoStock") else "BaoStock 参数或数据格式异常。"}
    except Exception:
        return {"error": "BaoStock 暂时无法取得数据，请稍后重试。"}


def _provider_response(name, code, start, end):
    try:
        response = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "agents.company_research"],
            input=json.dumps([name, code, start, end]),
            encoding="utf-8",
            cwd=ROOT,
            capture_output=True,
            timeout=28,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(response.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError("BaoStock 查询超时，请缩短区间或稍后重试。") from None
    except (OSError, subprocess.CalledProcessError, ValueError):
        raise ValueError("BaoStock 子进程未返回有效数据。") from None
    if isinstance(data, dict) and isinstance(data.get("error"), str):
        raise ValueError(data["error"])
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("rows"), list)
        or not all(isinstance(v, dict) for v in data["rows"])
    ):
        raise ValueError("BaoStock 响应格式异常，请稍后重试。")
    return data["rows"]


def _float(value):
    if value is None or value == "":
        return None
    try:
        x = float(value)
        if isfinite(x) and isfinite(x * 100):
            return x
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError("BaoStock 返回非有限数值或字段格式错误。")


def _fmt(x, kind=None):
    if x is None:
        return "—"
    if kind == "yuan":
        return f"{x / 1e8:,.2f}"
    if kind == "pct":
        return f"{x:.2%}"
    if kind == "turn":
        return f"{x:.4%}"
    return f"{x:.3f}"


def _put(table, stamp, item):
    if stamp in table and table[stamp] != item:
        raise ValueError("BaoStock 同一日期存在冲突记录，请先核实原始数据。")
    table[stamp] = item


def _distribution(values, positive):
    def valid(x):
        return x is not None and (not positive or x > 0)

    latest = values[-1]
    eligible = [x for x in values if valid(x)]
    recent = [x for x in values[-60:] if valid(x)]

    def rank(samples):
        if valid(latest) and len(samples) >= 2:
            return sum(x <= latest for x in samples) / len(samples)
        return None

    return dict(
        first=values[0],
        latest=latest,
        n=len(eligible),
        median=median(eligible) if eligible else None,
        low=min(eligible, default=None),
        high=max(eligible, default=None),
        percentile=rank(eligible),
        recent_n=len(recent),
        recent_percentile=rank(recent),
    )


def _valuation(raw, label, start, end):
    records = {}
    for row in raw:
        day = _date(row.get("date"), "行情日期").isoformat()
        if not start <= day <= end:
            continue
        if row.get("tradestatus") == "0":
            _put(records, day, None)
            continue
        if row.get("tradestatus") != "1":
            raise ValueError("BaoStock 未能识别交易状态。")
        turn = _float(row.get("turn"))
        if turn is not None and turn < 0:
            raise ValueError("换手率不能为负数。")
        _put(
            records,
            day,
            dict(
                peTTM=_float(row.get("peTTM")),
                pbMRQ=_float(row.get("pbMRQ")),
                turnover=turn / 100 if turn is not None else None,
            ),
        )
    days = sorted(day for day in records if records[day] is not None)
    if not days:
        raise ValueError("指定区间内没有 BaoStock 正常交易日估值，请核对上市、停牌和日期。")
    metrics, rows, issues, latest = {}, [], [], []
    for key, name in (("peTTM", "PE TTM"), ("pbMRQ", "PB MRQ"), ("turnover", "换手率")):
        values = [records[d][key] for d in days]
        stats = _distribution(values, key != "turnover")
        metrics[key] = stats
        kind = "turn" if key == "turnover" else None
        unit = "" if key == "turnover" or stats["latest"] is None else " 倍"
        shown = _fmt(stats["latest"], kind)
        latest.append(f"{name} {shown}{unit}")
        rows.append(
            [
                name,
                _fmt(stats["first"], kind),
                shown,
                _fmt(stats["median"], kind),
                _fmt(stats["percentile"], "pct"),
                _fmt(stats["recent_percentile"], "pct"),
                f"{stats['n']} / {stats['recent_n']}",
            ]
        )
        if stats["n"] < len(days):
            issues.append(f"{name} 有 {len(days) - stats['n']} 个不适于分位比较的观测。")
    if all(row is None or all(v is None for v in row.values()) for row in records.values()):
        raise ValueError("BaoStock 未提供该时段的估值和换手指标。")
    if len(days) < 20:
        issues.append("交易样本不足 20 日，短期分位可能极不稳定。")
    if max(records) != days[-1]:
        issues.append("区间末端存在停牌，最新数值仅截至最后正常交易日。")
    stale = (date.fromisoformat(end) - date.fromisoformat(days[-1])).days > 7
    if stale:
        issues.append("最后可用的估值距请求截止日已超过一周。")
    pe_rank = metrics["peTTM"]["percentile"]
    rank_text = f"PE 区间分位为 {pe_rank:.2%}。" if pe_rank is not None else "PE 缺少可比分位。"
    return dict(
        start=days[0],
        end=days[-1],
        count=len(days),
        as_of=days[-1],
        summary=f"{label}在 {days[-1]} 的 " + "，".join(latest) + "。" + rank_text,
        columns=["指标", "起点", "末值", "中位数", "区间分位", "近段分位", "有效日数（全期 / 近段）"],
        rows=rows,
        metrics=dict(**metrics, suspended=len(records) - len(days), recent_start=days[-60:][0]),
        note=(
            f"按 BaoStock 未复权日线，{days[0]} 至 {days[-1]} 共 {len(days)} 个正常交易日，"
            f"剔除 {len(records) - len(days)} 个停牌日。PE 用滚动 12 个月归母利润，PB 用最近披露的净资产口径。"
            "换手率按流通股计算。分位为有效样本中不高于末值的比例，近段用区间内最后至多 60 个交易日。"
            "空值和非正估值倍数不参与分位比较，末值无效或有效样本少于两日时不报分位。"
            "历史分位只反映自身相对位置，不能单独判断投资价值。"
        ),
        partial=any(m["recent_percentile"] is None for m in metrics.values())
        or max(records) != days[-1]
        or stale,
        risks=issues,
    )


def _statements(raw, label, start, end):
    records, unverified = {}, 0
    for row in raw:
        try:
            published = _date(row.get("pubDate"), "公告日").isoformat()
            period = _date(row.get("statDate"), "报告期末").isoformat()
        except ValueError:
            unverified += 1
            continue
        if not start <= published <= end:
            continue
        if period > published or period[5:] not in ("03-31", "06-30", "09-30", "12-31"):
            raise ValueError("BaoStock 财报期末与公告日不符。")
        item = {k: _float(row.get(k)) for k in _FINANCIAL}
        if all(v is None for v in item.values()):
            unverified += 1
            continue
        _put(records, period, dict(statDate=period, pubDate=published, **item))
    if not records:
        raise ValueError(f"{start} 至 {end} 没有可核实公告日和指标的财报。请按实际披露时间扩大区间。")
    reports = sorted(records.values(), key=lambda row: row["statDate"], reverse=True)
    latest = reports[0]
    first, last = min(r["pubDate"] for r in reports), max(r["pubDate"] for r in reports)
    rows = [
        [
            r["statDate"],
            r["pubDate"],
            _fmt(r["netProfit"], "yuan"),
            _fmt(r["MBRevenue"], "yuan"),
            _fmt(r["roeAvg"], "pct"),
            _fmt(r["epsTTM"]),
            _fmt(r["npMargin"], "pct"),
            _fmt(r["gpMargin"], "pct"),
        ]
        for r in reports
    ]
    issues = ["BaoStock 每期只保留最新修订口径，按公告日截断仍不能完整复原当时可见的财报版本。"]
    if unverified:
        issues.append(f"有 {unverified} 条记录缺少可验证日期或盈利指标，已排除。")
    if any(v["MBRevenue"] is None for v in reports):
        issues.append("部分报告没有主营业务收入，表中留空，未据利润率倒推。")
    amounts = [
        f"净利润 {_fmt(latest['netProfit'], 'yuan')} 亿元" if latest["netProfit"] is not None else "",
        f"平均 ROE {_fmt(latest['roeAvg'], 'pct')}" if latest["roeAvg"] is not None else "",
        f"EPS TTM {_fmt(latest['epsTTM'])} 元/股" if latest["epsTTM"] is not None else "",
        f"主营业务收入 {_fmt(latest['MBRevenue'], 'yuan')} 亿元" if latest["MBRevenue"] is not None else "",
    ]
    text = "，".join(v for v in amounts if v) or "仅有部分利润率指标"
    return dict(
        start=first,
        end=last,
        count=len(reports),
        as_of=end,
        summary=(
            f"{label}在所选公告期内有 {len(reports)} 份报告。"
            f"最新报告期末为 {latest['statDate']}，披露于 {latest['pubDate']}，{text}。"
        ),
        columns=[
            "报告期末",
            "公告日",
            "净利润（亿元）",
            "主营收入（亿元）",
            "平均 ROE",
            "EPS TTM（元）",
            "销售净利率",
            "销售毛利率",
        ],
        rows=rows,
        metrics=dict(reports=reports),
        note=(
            f"按 BaoStock 公告日筛选 {start} 至 {end}，报告期从上年起回查，过迟披露可能遗漏。"
            "净利润与主营业务收入为年初至报告期末累计金额，原始指标单位为元。"
            "净利润含少数股东损益，不能当作归母净利润。主营收入不代表营业总收入。"
            "平均 ROE 用归母利润除以期初期末归母权益均值，未年化。EPS TTM 用滚动归母净利润除以最新总股本。"
            "空缺以“—”表示。公告日无盘中时点，不能据此假定收盘前已知。"
        ),
        partial=bool(unverified) or any(latest[k] is None for k in ("roeAvg", "netProfit", "epsTTM")),
        risks=issues,
    )


def run(name, code, start, end):
    """Read BaoStock for one normalized stock. Dates filter trading or public disclosure days."""
    limit = _bounds(name, code, start, end)
    raw = _provider_response(name, code, start, limit)
    if any(row.get("code") != code[:2] + "." + code[2:] for row in raw):
        raise ValueError("BaoStock 返回的证券代码与请求不符。")
    handler = _valuation if name == "valuation" else _statements
    label = f"{STOCKS[code]}（{code}）" if code in STOCKS else code
    card = handler(raw, label, start, limit)
    card.update(
        title=TITLES[name],
        source=_SOURCE[name],
        claim="descriptive",
        params=dict(code=code, start=start, end=end, cutoff=limit, documentation=_DOC[name]),
    )
    if limit < end:
        card["partial"] = True
        card["risks"].append(f"请求覆盖尚未结束的区间，仅查询到 {limit}。")
    card["note"] += "".join(card["risks"])
    json.dumps(card, allow_nan=False)
    return card


if __name__ == "__main__":
    print(json.dumps(_worker(), ensure_ascii=False, allow_nan=False))
