"""Close-of-day anomaly screening and historical five-session analogs."""

from datetime import date as calendar_date

import numpy as np
import pandas as pd

from .data_agent import NAMES, ROOT, normalize


EQUITIES = ("000300", "399006", "000905", "000001")
RANK_WINDOW = 121
WORKLOAD_DAYS = 250
HORIZON = 5
MAX_ANALOGS = 10


def _daily(code, date):
    """Slice before transforming the data so that future prices cannot enter the analysis."""
    path = ROOT / "data" / "index_daily.csv"
    if not path.is_file():
        raise ValueError("缺少原始指数行情，请检查 data/index_daily.csv。")
    prices = pd.read_csv(path, dtype={"code": str, "date": str})
    prices = prices.loc[(prices.code == code) & (prices.date <= date)]
    if prices.empty or date not in prices.date.values:
        raise ValueError("截止日没有该指数的收盘记录，请选择缓存内的交易日。")
    daily = normalize(prices).sort_values("date").reset_index(drop=True)
    daily["date"] = daily.date.dt.strftime("%Y-%m-%d")
    returns = daily.close.pct_change(fill_method=None)
    daily["return_pct"] = returns * 100
    # Keep research/event_screen.py's tie rule: equal prior values count against today's rank.
    daily["price_rank"] = (
        returns.abs().rolling(RANK_WINDOW).rank(method="max", ascending=False)
    )
    daily["volume_rank"] = daily.volume.rolling(RANK_WINDOW).rank(
        method="max", ascending=False
    )
    # Today minus 60 through today minus 21, inclusive, consistent with event_frame.
    log_volume = np.log(daily.volume.where(daily.volume > 0))
    daily["log_multiple"] = log_volume - log_volume.shift(21).rolling(40).mean()
    daily["volume_multiple"] = np.exp(daily.log_multiple)
    daily["prior_5d_pct"] = daily.close.pct_change(5, fill_method=None).shift(1) * 100
    return daily


def _point(row):
    """Encode a trading day with explicit missing values until a window fills."""
    return {
        "date": row.date,
        "close": float(row.close),
        "return_pct": float(row.return_pct) if pd.notna(row.return_pct) else None,
        "volume_multiple": float(row.volume_multiple)
        if pd.notna(row.volume_multiple)
        else None,
        "price_rank": int(row.price_rank) if pd.notna(row.price_rank) else None,
        "volume_rank": int(row.volume_rank) if pd.notna(row.volume_rank) else None,
    }


def _screen(prior, today, cutoff):
    price_hit = prior.price_rank <= cutoff
    ready = pd.notna(today.price_rank) and pd.notna(today.volume_rank)
    return {
        "cutoff": cutoff,
        "review_today": bool(today.price_rank <= cutoff) if ready else None,
        "extra_execution_review_today": (
            bool(max(today.price_rank, today.volume_rank) <= cutoff) if ready else None
        ),
        "price_review_days": int(price_hit.sum()) if len(prior) else None,
        "price_and_volume_days": int((price_hit & (prior.volume_rank <= cutoff)).sum())
        if len(prior)
        else None,
    }


def _analogs(daily):
    """Match on information at each close, leaving the subsequent five returns out of selection."""
    features = ["return_pct", "log_multiple", "prior_5d_pct"]
    # Even the final outcome of a matched episode must be known *before* the selected day.
    candidates = daily.iloc[: -(HORIZON + 1)].dropna(subset=features)
    query = daily.iloc[-1]
    if candidates.empty or query[features].isna().any():
        return [], np.array([])
    closes = daily.close.to_numpy()
    positions = candidates.index.to_numpy()
    baseline = 100 * (closes[positions + HORIZON] / closes[positions] - 1)
    scale = candidates[features].std(ddof=0).replace(0, 1)
    delta = (candidates[features] - query[features].astype(float)) / scale
    distance = np.sqrt(delta.pow(2).sum(axis=1))
    # Magnitude alone would match crashes with rallies. Keep direction and avoid
    # counting overlapping outcomes repeatedly during a single volatile episode.
    same_side = np.sign(candidates.return_pct) == np.sign(query.return_pct)
    selected = []
    cases = []
    for i, score in distance[same_side].sort_values(kind="stable").items():
        if any(abs(i - other) <= HORIZON for other in selected):
            continue
        selected.append(i)
        path = 100 * (closes[i : i + HORIZON + 1] / closes[i] - 1)
        cases.append(
            {
                **_point(daily.iloc[i]),
                "distance": float(score),
                "end_date": daily.date.iloc[i + HORIZON],
                "forward_5d_pct": float(path[-1]),
                "path": path.tolist(),
            }
        )
        if len(cases) == MAX_ANALOGS:
            break
    return cases, baseline


def radar(code: str, date: str, cutoff: int = 6, direction: str = "all") -> dict:
    """按收盘时点筛查历史异动，并复盘同向量价相似日期之后的五日表现。

    Args:
        code: 六位权益指数代码，例如 000300。
        date: YYYY-MM-DD 格式的截止交易日。
        cutoff: 在含当日的 121 日中取前若干名，默认 6。
        direction: all、up 或 down，仅筛选最近异动列表。
    Returns:
        包含历史复核工作量、异动列表和相似样本的可序列化字典。
        数据不足时 status 为 partial，尚不可计算的指标为 None。
    """
    if code not in EQUITIES:
        raise ValueError("请选择沪深300、创业板指、中证500或上证综指。")
    try:
        if calendar_date.fromisoformat(date).isoformat() != date:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("截止日请使用 YYYY-MM-DD 格式。") from None
    if type(cutoff) is not int or not 1 <= cutoff <= RANK_WINDOW:
        raise ValueError("筛查门槛须为 1 至 121 的整数。")
    if direction not in ("all", "up", "down"):
        raise ValueError("方向可选 all、up 或 down。")
    daily = _daily(code, date)
    today = daily.iloc[-1]
    prior = (
        daily.iloc[:-1].tail(WORKLOAD_DAYS).dropna(subset=["price_rank", "volume_rank"])
    )
    thresholds = [_screen(prior, today, n) for n in sorted({3, 6, 12, cutoff})]
    screen = next(row for row in thresholds if row["cutoff"] == cutoff)
    hits = daily.price_rank <= cutoff
    if direction == "up":
        hits &= daily.return_pct > 0
    elif direction == "down":
        hits &= daily.return_pct < 0
    alerts = [_point(row) for row in daily.loc[hits].tail(30).iloc[::-1].itertuples()]
    cases, baseline = _analogs(daily)
    values = np.array([c["forward_5d_pct"] for c in cases])
    metrics = {**_point(today), **screen}
    del metrics["date"], metrics["cutoff"]
    metrics.update(
        {
            "prior_days": len(prior),
            "analog_count": len(cases),
            "analog_mean_5d_pct": float(values.mean()) if len(values) else None,
            "analog_up_pct": float(100 * (values > 0).mean()) if len(values) else None,
            "baseline_count": len(baseline),
            "baseline_mean_5d_pct": float(baseline.mean()) if len(baseline) else None,
            "baseline_up_pct": float(100 * (baseline > 0).mean())
            if len(baseline)
            else None,
        }
    )
    if screen["review_today"] is None:
        conclusion = "历史不足 121 个日收益，尚无法给出价格复核排名。"
    elif screen["extra_execution_review_today"]:
        conclusion = "绝对涨跌幅和成交量均达标，建议复核价格风险、成交深度和执行成本。"
    elif screen["review_today"]:
        conclusion = "绝对涨跌幅达到门槛，建议复核价格风险。"
    else:
        conclusion = "绝对涨跌幅未进入所选排名，未触发价格复核。"
    if len(cases):
        conclusion += f" 历史同向相似样本 {len(cases)} 个，随后 5 日平均收益 {values.mean():+.2f}%。"
    risks = [
        "相似样本数量有限，后续收益仅供历史对照。",
        "复核天数衡量人力负担，无法推算漏报率。",
    ]
    if len(prior) < WORKLOAD_DAYS:
        risks.append(f"事前可复核样本只有 {len(prior)} 日，未满 250 日。")
    return {
        "agent": "radar",
        "as_of": date,
        "universe": [code],
        "params": {
            "cutoff": cutoff,
            "direction": direction,
            "rank_window": RANK_WINDOW,
            "horizon": HORIZON,
            "max_analogs": MAX_ANALOGS,
        },
        "metrics": metrics,
        "conclusion": f"{NAMES[code]}：{conclusion}",
        "risk": risks,
        "status": "ok"
        if len(prior) == WORKLOAD_DAYS and len(cases) == MAX_ANALOGS
        else "partial",
        "prior_start": prior.date.iloc[0] if len(prior) else None,
        "prior_end": prior.date.iloc[-1] if len(prior) else None,
        "source": "期中真实行情缓存 · data/index_daily.csv",
        "method": "以日涨跌幅、对数成交量倍数、截至前一日的五日收益为特征，用历史标准差归一后按欧氏距离选同向近邻。各案例的五日窗互不重叠，且在截止日前结束。基准为同期所有特征完整且已知五日结果的交易日。",
        "thresholds": thresholds,
        "alerts": alerts,
        "analogs": cases,
        "history": [_point(row) for row in daily.tail(RANK_WINDOW).itertuples()],
    }
