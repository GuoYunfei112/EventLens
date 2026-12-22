"""Point-in-time scans for arbitrary periods and five-session historical checks."""

import csv
import math
from datetime import date as calendar_date

import pandas as pd

from .data_agent import ROOT
from .radar_agent import HORIZON, RANK_WINDOW

VOLUME_DAYS = 20
RULE = (
    "每个交易日收盘后，分别在含当日的 121 个交易日内给绝对日涨跌幅、量比降序排名。"
    "量比为当日成交量除以前 20 个交易日的算术均量，区别于异动雷达的原始成交量排名。"
    "并列取末位。"
)
LABEL = {"both": "任一项", "price": "绝对涨跌幅", "volume": "量比"}


def _iso(value):
    try:
        if isinstance(value, str) and calendar_date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError("日期请使用 YYYY-MM-DD。")


def _ordered(rows, end):
    # Future revisions and incomplete later bars must not affect today's result.
    records = {}
    for row in rows:
        day = _iso(row.get("date"))
        if day > end:
            continue
        try:
            close, volume = float(row["close"]), float(row["volume"])
        except (KeyError, ValueError, TypeError, OverflowError):
            raise ValueError(f"{day} 缺少有效的收盘或成交量数据。") from None
        if not math.isfinite(close) or close <= 0 or not math.isfinite(volume) or volume < 0:
            raise ValueError(f"{day} 收盘价或成交量无效。")
        if day in records and records[day] != (close, volume):
            raise ValueError(f"{day} 存在互相冲突的行情。")
        records[day] = (close, volume)
    return [{"date": d, "close": records[d][0], "volume": records[d][1]} for d in sorted(records)]


def load_series(code):
    """Read one local index, with no synthetic data fallback."""
    path = ROOT / "data" / "index_daily.csv"
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = _ordered((r for r in csv.DictReader(source) if r["code"] == code), "9999-12-31")
    if not rows:
        raise ValueError("本地行情中没有这个代码。")
    return rows


def _indicators(rows, start, end, cutoff, metric):
    if _iso(start) > _iso(end):
        raise ValueError("起始日期不得晚于截止日期。")
    if type(cutoff) is not int or not 1 <= cutoff <= RANK_WINDOW:
        raise ValueError("排名门槛应为 1 到 121 的整数。")
    if metric not in LABEL:
        raise ValueError("指标应为 both、price 或 volume。")
    data = _ordered(rows, end)
    f = pd.DataFrame(data, columns=["date", "close", "volume"])
    f["close"] = f.close.astype(float)
    f["volume"] = f.volume.astype(float)
    f["ret"] = f.close.pct_change(fill_method=None) * 100
    mean = f.volume.shift(1).rolling(VOLUME_DAYS).mean()
    f["volume_ratio"] = f.volume / mean.where(mean > 0)
    for key, values in (("price", f.ret.abs()), ("volume", f.volume_ratio), ("raw_volume", f.volume)):
        f[key + "_rank"] = values.rolling(RANK_WINDOW).rank(method="max", ascending=False)
    f["price_hit"] = f.price_rank <= cutoff
    f["volume_hit"] = f.volume_rank <= cutoff
    if metric == "both":
        f["eligible"] = f.price_rank.notna() & f.volume_rank.notna()
        f["hit"] = f.eligible & (f.price_hit | f.volume_hit)
        f["rank"] = f[["price_rank", "volume_rank"]].min(axis=1)
    else:
        f["eligible"] = f[metric + "_rank"].notna()
        f["hit"] = f[metric + "_hit"]
        f["rank"] = f[metric + "_rank"]
    return f


def _point(row, metric, cutoff):
    def rank(value):
        return int(value) if pd.notna(value) else None

    why = []
    if not row.eligible:
        why.append("历史窗口不完整，无法评估")
    else:
        if metric != "volume" and row.price_hit:
            why.append(f"绝对涨跌幅第 {int(row.price_rank)} 名")
        if metric != "price" and row.volume_hit:
            why.append(f"量比第 {int(row.volume_rank)} 名")
        if not why:
            why.append(f"{'两项均' if metric == 'both' else LABEL[metric]}未进前 {cutoff} 名")
    return {
        "date": row.date, "close": float(row.close), "volume": float(row.volume),
        "ret": float(row.ret) if math.isfinite(row.ret) else None,
        "volume_ratio": float(row.volume_ratio) if math.isfinite(row.volume_ratio) else None,
        "price_rank": rank(row.price_rank), "volume_rank": rank(row.volume_rank),
        "raw_volume_rank": rank(row.raw_volume_rank), "rank": rank(row.rank) if row.eligible else None,
        "price_hit": bool(row.price_hit), "volume_hit": bool(row.volume_hit),
        "eligible": bool(row.eligible), "hit": bool(row.hit), "reason": "，".join(why),
    }


def screen(rows, start, end, cutoff=6, metric="both"):
    """Scan every available trading day in the inclusive range. A peak need not be a hit."""
    f = _indicators(rows, start, end, cutoff, metric)
    days = [_point(r, metric, cutoff) for r in f.loc[f.date >= start].itertuples()]
    eligible = [r for r in days if r["eligible"]]
    return {
        "start": start, "end": end, "metric": metric, "cutoff": cutoff,
        "method": RULE + f"{LABEL[metric]}进入前 {cutoff} 名触发。",
        "total": len(days), "eligible": len(eligible), "days": days,
        "hits": [r for r in eligible if r["hit"]],
        "peak": min(eligible, key=lambda r: r["rank"], default=None),
    }


def describe_day(rows, date, cutoff=6, metric="both"):
    """Require an exact observation. The caller chooses how to align a non-trading event."""
    days = screen(rows, date, date, cutoff, metric)["days"]
    if not days:
        raise ValueError(f"{date} 没有对应的交易记录。")
    return days[0]


def backtest(rows, start, end, cutoff=6, metric="both"):
    """Compare prior non-overlapping signals with all eligible historical start dates.

    Signal outcomes run from the signal close to the fifth later close. Results for
    the requested period are kept separate and never included in the historical set.
    """
    f = _indicators(rows, start, end, cutoff, metric)
    dates, closes = f.date.tolist(), f.close.tolist()
    base, sampled, actual, results = [], [], [], []
    last_end = -1
    pending = 0
    first = last = None
    for i in f.index[f.eligible]:
        day = dates[i]
        j = i + HORIZON
        hit = bool(f.at[i, "hit"])
        if j >= len(dates):
            if day >= start and hit:
                pending += 1
            continue
        if day < start and dates[j] >= start:
            continue
        forward = 100 * (closes[j] / closes[i] - 1)
        if not math.isfinite(forward):
            raise ValueError("计算区间收益时遇到异常价格。")
        if day < start:
            base.append(forward)
            first = first or day
            last = dates[j]
        if not hit:
            continue
        kept = i > last_end
        if day >= start:
            results.append({"date": day, "end_date": dates[j], "forward_5d_pct": forward, "included": kept})
        if kept:
            (sampled if day < start else actual).append(forward)
            last_end = j

    def mean(values):
        return math.fsum(values) / len(values) if values else None

    def win(values):
        return 100 * sum(v > 0 for v in values) / len(values) if values else None

    summary = f"{start} 之前"
    if sampled:
        summary += (
            f"（{first} 至 {last}），同一规则下有 {len(sampled)} 个已到期且不重叠的信号。"
            f"从信号日收盘到第 5 个交易日收盘，平均收益 {mean(sampled):+.2f}%，"
            f"上涨占比 {win(sampled):.1f}%。"
        )
    else:
        summary += "无符合条件且已到期的历史信号，无法估计信号后 5 日表现。"
    if base:
        summary += f"同期全部 {len(base)} 个可比起点的 5 日平均收益 {mean(base):+.2f}%（基线窗口可重叠）。"
    return {
        "n": len(sampled), "mean": mean(sampled), "win": win(sampled),
        "baseline": mean(base), "baseline_n": len(base), "baseline_win": win(base),
        "history_start": first, "history_end": last, "horizon": HORIZON, "summary": summary,
        "actual": len(results), "pending": pending, "results": results,
        "actual_n": len(actual), "actual_mean": mean(actual), "actual_win": win(actual),
    }
