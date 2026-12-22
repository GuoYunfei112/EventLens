"""Bounded local tools for arbitrary trading intervals, independent of chat phrasing."""

from bisect import bisect_left, bisect_right
import csv
from datetime import date
from functools import lru_cache
from itertools import combinations
import math
from statistics import correlation, stdev

from .data_agent import NAMES, ROOT

_TITLES = {
    "prices": "区间行情",
    "risk": "收益与风险",
    "correlation": "收益相关性",
    "extreme": "极值交易日",
    "chart": "累计涨跌幅",
}
_METRICS = {
    "down": "跌幅最大",
    "up": "涨幅最大",
    "abs": "绝对涨跌幅最大",
    "volume": "成交量最大",
    "multiple": "放量倍数最大",
}
_MAX_POINTS = 200


@lru_cache(maxsize=1)
def _volumes():
    # Cache raw observations, never statistics computed over the whole sample.
    data = {}
    with (ROOT / "data/index_daily.csv").open(encoding="utf-8-sig") as source:
        for row in csv.DictReader(source):
            data[row["code"], row["date"]] = float(row["volume"])
    return data


def _volume(code, day):
    value = _volumes().get((code, day))
    if value is None or not math.isfinite(value) or value < 0:
        raise ValueError(f"{NAMES[code]} 在 {day} 缺少有效成交量。")
    return value


def _iso(value):
    if isinstance(value, str) and len(value) == 10:
        try:
            if date.fromisoformat(value).isoformat() == value:
                return value
        except ValueError:
            pass
    raise ValueError("日期无效，请用 YYYY-MM-DD。")


def _window(name, args, calendar):
    if "days" in args and "start" in args:
        raise ValueError("请指定起始日期或最近交易日数，两种口径选一种。")
    requested_end = _iso(args.get("end", calendar[-1]))
    end = bisect_right(calendar, requested_end)
    limited = requested_end > calendar[-1]
    if "start" in args:
        requested_start = _iso(args["start"])
        if requested_start > requested_end:
            raise ValueError("起始日期不得晚于截止日期。")
        start = bisect_left(calendar, requested_start)
        limited |= requested_start < calendar[0]
    else:
        days = args.get("days", 250 if name == "extreme" else 20)
        if type(days) is not int or not 1 <= days <= len(calendar):
            raise ValueError(f"最近交易日数应为 1 至 {len(calendar)} 的整数。")
        limited |= end < days
        start = max(0, end - days)
    if start >= end:
        raise ValueError(
            f"指定范围没有可用交易日。缓存为 {calendar[0]} 至 {calendar[-1]}。"
        )
    return start, end, limited


def _pct(value):
    return f"{value * 100:+.2f}%" if value is not None else "—"


def _extreme(code, metric, dates, start, returns, result, notes):
    """Score one day at a time. A multiple uses its own preceding 60–21 day window."""
    if not isinstance(metric, str) or metric not in _METRICS:
        raise ValueError("极值指标可选 down、up、abs、volume 或 multiple。")
    eligible = []
    for i in range(start, len(dates)):
        day = dates[i]
        if metric == "volume":
            value = _volume(code, day)
        elif metric == "multiple":
            if i < 60:
                continue
            history = [_volume(code, d) for d in dates[i - 60 : i - 20]]
            if min(history) <= 0:
                continue
            base = math.exp(math.fsum(map(math.log, history)) / len(history))
            value = _volume(code, day) / base
        else:
            if not i:
                continue
            value = returns[day]
        score = -value if metric == "down" else abs(value) if metric == "abs" else value
        eligible.append((score, day, value))
    if not eligible:
        raise ValueError(
            "缺少此前 60 个交易日的量能基准。"
            if metric == "multiple"
            else "缺少前收盘价，无法比较涨跌。"
        )
    score, event, value = max(eligible, key=lambda item: item[0])
    if metric in ("up", "down") and score <= 0:
        raise ValueError(
            f"所选范围内没有{'上涨' if metric == 'up' else '下跌'}交易日。"
        )
    if metric == "multiple":
        pretty = f"{value:.2f} 倍"
        notes.append(
            "放量倍数为当日成交量除以往前第 60 至第 21 个交易日成交量的几何均值。"
        )
    elif metric == "volume":
        pretty = f"{value:,.0f}"
        notes.append("按缓存中的原始成交量排序。")
    else:
        pretty = _pct(value)
        notes.append("按相对前收盘的日涨跌幅筛选。")
    if len(eligible) != result["count"]:
        result["partial"] = True
        notes.append(f"剔除前期数据不足的日期后，共有 {len(eligible)} 个可比交易日。")
    label = _METRICS[metric]
    notes.append("并列时取最早日期。")
    result.update(
        event=event,
        summary=f"{NAMES[code]} 在 {event} {label}，{'当日涨跌幅' if metric == 'abs' else ''}为 {pretty}。",
        columns=["指数", "日期", "筛选条件", "数值"],
        rows=[[NAMES[code], event, label, pretty]],
    )


def _risk(codes, closes, returns, base_dates, result, notes):
    rows = []
    for code in codes:
        values = closes[code]
        peak, high, low = 0, 0, 0
        drawdown = 0.0
        for i, value in enumerate(values):
            if value > values[peak]:
                peak = i
            drop = value / values[peak] - 1
            if drop < drawdown:
                high, low, drawdown = peak, i, drop
        daily = returns[code].values()
        vol = f"{stdev(daily) * math.sqrt(252) * 100:.2f}%" if len(daily) >= 2 else "—"
        rows.append(
            [
                NAMES[code],
                _pct(values[-1] / values[0] - 1),
                vol,
                f"{drawdown * 100:.2f}%",
                base_dates[high] if drawdown else "—",
                base_dates[low] if drawdown else "—",
            ]
        )
    if len(base_dates) < 3:
        notes.append("收益样本不足两日，无法估计波动率。")
        result["partial"] = True
    notes.append(
        "年化波动率为日简单收益的样本标准差乘 √252。最大回撤按收盘路径从峰值算至其后谷值。"
    )
    result.update(
        summary="。".join(
            f"{name} 最大回撤 {drop}" + (f"，年化波动率 {vol}" if vol != "—" else "")
            for name, _, vol, drop, *_ in rows
        )
        + "。",
        columns=["指数", "累计涨跌", "年化波动率", "最大回撤", "峰值日", "谷值日"],
        rows=rows,
    )


def _correlations(codes, returns, result, notes):
    n = len(returns[codes[0]])
    if n < 2:
        raise ValueError("相关系数至少需要两个共同的日收益样本。")
    rows, valid = [], []
    for first, second in combinations(codes, 2):
        a, b = returns[first].values(), returns[second].values()
        if min(a) == max(a) or min(b) == max(b):
            pretty = "无波动，无法估计"
            result["partial"] = True
        else:
            coefficient = correlation(a, b)
            pretty = f"{coefficient:+.4f}"
            valid.append(
                (
                    abs(coefficient),
                    f"{NAMES[first]}与{NAMES[second]}的日收益相关系数为 {pretty}",
                )
            )
        rows.append([NAMES[first], NAMES[second], pretty, str(n)])
    if not valid:
        raise ValueError("区间内收益没有变化，无法估计相关系数。")
    prefix = "各组合中，按绝对值排序居首的" if len(valid) > 1 else ""
    result.update(
        summary=prefix + max(valid, key=lambda x: x[0])[1] + "。",
        columns=["指数 A", "指数 B", "相关系数", "共同交易日"],
        rows=rows,
    )
    notes.append("按同一交易日的简单收益计算 Pearson 相关系数。相关性不能证明因果。")


def _prices_or_chart(name, codes, closes, returns, dates, result, notes):
    rows = []
    last = dates[-1]
    for code in codes:
        paths = closes[code]
        change = _pct(paths[-1] / paths[0] - 1) if len(paths) >= 2 else "—"
        rows.append(
            [
                NAMES[code],
                f"{paths[-1]:,.2f}",
                _pct(returns[code].get(last)),
                f"{_volume(code, last):,.0f}",
                change,
            ]
        )
    if len(dates) == 1:
        summary = (
            last
            + "，"
            + "，".join(
                f"{label} 收于 {close} 点" + (f"（{daily}）" if daily != "—" else "")
                for label, close, daily, *_ in rows
            )
        )
    else:
        summary = "区间内，" + "，".join(f"{row[0]} 累计 {row[-1]}" for row in rows)
    result.update(
        summary=summary + "。",
        columns=["指数", "期末收盘", "当日涨跌", "当日成交量", "累计涨跌"],
        rows=rows,
    )
    notes.append("收盘价和成交量取最后一个交易日的原始记录。")
    if name != "chart":
        return
    if len(closes[codes[0]]) < 2:
        raise ValueError("该日缺少前收盘价，无法绘制累计涨跌幅。")
    indices = range(len(dates))
    if len(dates) > _MAX_POINTS:
        indices = [
            round(i * (len(dates) - 1) / (_MAX_POINTS - 1)) for i in range(_MAX_POINTS)
        ]
        notes.append(
            f"图中等距抽取 {_MAX_POINTS} 个交易日，含首尾，表格按完整区间计算。"
        )
    result["series"] = {
        "dates": [dates[i] for i in indices],
        "lines": [
            {
                "name": NAMES[code],
                "values": [
                    round((values[i - len(dates)] / values[0] - 1) * 100, 6)
                    for i in indices
                ],
            }
            for code, values in closes.items()
        ],
    }


def run(name: str, args: dict) -> dict:
    """Run one registered tool on a bounded date slice. No model-generated code."""
    from studio_api import CODES, calendar, quotes

    if not isinstance(name, str) or name not in _TITLES:
        raise ValueError("未知量化工具。")
    keys = {"codes", "days", "start", "end"}
    if name == "extreme":
        keys.add("metric")
    if not isinstance(args, dict) or args.keys() - keys:
        raise ValueError("量化工具参数不匹配，请检查指数、日期范围和指标。")
    codes = args.get("codes")
    if (
        not isinstance(codes, list)
        or not 1 <= len(codes) <= len(CODES)
        or not all(isinstance(k, str) and k in CODES for k in codes)
        or len(set(codes)) < len(codes)
    ):
        raise ValueError(
            "请选择一至四个不同指数。支持沪深300、创业板指、中证500、上证综指。"
        )
    if name == "correlation" and len(codes) < 2:
        raise ValueError("计算相关系数需要至少两个不同指数。")
    if name == "extreme" and len(codes) != 1:
        raise ValueError("请为极值筛选指定一个指数。")

    sessions = calendar()
    start, end, partial = _window(name, args, sessions)
    dates = sessions[start:end]
    base_dates = sessions[max(0, start - 1) : end]
    # No post-end observation enters price transforms, rankings or chart samples.
    snapshot = quotes()
    closes, returns = {}, {}
    for code in codes:
        prices = [snapshot[code].get(d) for d in base_dates]
        if any(p is None or not math.isfinite(p) or p <= 0 for p in prices):
            raise ValueError(f"{NAMES[code]} 缺少有效收盘价。")
        closes[code] = prices
        returns[code] = {
            day: b / a - 1 for day, a, b in zip(base_dates[1:], prices, prices[1:])
        }

    result = dict(
        title=_TITLES[name],
        start=dates[0],
        end=dates[-1],
        count=len(dates),
        partial=partial,
    )
    notes = [f"{dates[0]} 至 {dates[-1]}，共 {len(dates)} 个交易日。"]
    if partial:
        notes.append("缓存未覆盖全部请求，以上为实际可用区间。")
    elif "end" in args and dates[-1] != args["end"]:
        notes.append("截止日休市，取此前最近收盘。")
    if name == "extreme":
        _extreme(
            codes[0],
            args.get("metric", "down"),
            sessions[:end],
            start,
            returns[codes[0]],
            result,
            notes,
        )
    else:
        if not start:
            result["partial"] = True
            notes.append("首日缺少前收盘价，从首日收盘起算。")
        elif name != "correlation":
            notes.append(f"累计涨跌以 {base_dates[0]} 收盘为基准。")
        if name in ("risk", "correlation") and len(base_dates) <= 20:
            notes.append("样本较短，估计可能不稳定。")
        if name == "risk":
            if len(base_dates) < 2:
                raise ValueError("缺少前收盘价，无法计算收益与回撤。")
            _risk(codes, closes, returns, base_dates, result, notes)
        elif name == "correlation":
            _correlations(codes, returns, result, notes)
        else:
            _prices_or_chart(name, codes, closes, returns, dates, result, notes)
    result["note"] = "".join(notes)
    return result
