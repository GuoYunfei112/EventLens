"""Event studies for a user-selected trading date, with a hard information cutoff."""

from datetime import date

import numpy as np
import pandas as pd

from . import analysis_agents as analysis
from . import data_agent as data


EQUITIES = ("399006", "000300", "000905", "000001")


def _trading_date(value, label):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except (TypeError, ValueError):
        raise ValueError(f"{label}须按 YYYY-MM-DD 填写。") from None


def _observations(event, as_of, codes):
    """Filter at the database boundary before computing any transformations."""
    first = _trading_date(event, "事件日")
    cutoff = _trading_date(as_of, "截至日")
    if first > cutoff:
        raise ValueError("截至日需等于或晚于事件日。")
    with data.open_db() as con:
        source = con.execute("SELECT source FROM provenance").fetchone()[0]
        event_detail = con.execute(
            "SELECT name, source FROM event_calendar WHERE event = ?", [event]
        ).fetchone()
        quotes = con.execute(
            """SELECT date, code, close, volume FROM daily_index
               WHERE code IN (?, ?) AND date <= ? ORDER BY date, code""",
            [*codes, cutoff],
        ).df()
    if quotes.empty:
        raise ValueError("截至日之前没有可用行情，请选择样本内的交易日。")
    prices = quotes.pivot(index="date", columns="code", values=["close", "volume"])
    if set(prices.close.columns) != set(codes) or not np.isfinite(prices).all().all():
        raise ValueError("所选指数的行情有缺失，无法按交易日对齐。")
    if (prices <= 0).any().any():
        raise ValueError("收盘价和成交量必须为正。")
    if pd.Timestamp(first) not in prices.index:
        raise ValueError("事件日没有行情，请选择样本内的实际交易日。")
    if pd.Timestamp(cutoff) != prices.index[-1]:
        raise ValueError(
            f"截至日没有行情，最近可用交易日为 {prices.index[-1].date()}。"
        )
    i = prices.index.get_loc(pd.Timestamp(first))
    info = {
        "source": source,
        "event_name": event_detail[0] if event_detail else "自选交易日",
        "news_source": event_detail[1]
        if event_detail
        else "用户选定，事件背景需自行核实",
        "rows": len(quotes),
        "pre_days": int(i),
        "post_days": int(len(prices) - i),
        "calibration_start": str(prices.index[i - 60].date()) if i >= 60 else None,
        "calibration_end": str(prices.index[i - 21].date()) if i >= 60 else None,
    }
    frame = pd.DataFrame(index=prices.index)
    frame["t"] = np.arange(len(prices)) - i
    for side, code in zip(("treated", "control"), codes):
        close, volume = prices.close[code], prices.volume[code]
        frame[side + "_close"] = close
        frame[side + "_volume_raw"] = volume
        frame[side + "_return"] = 100 * np.log(close / close.shift())
        # The course fixes the volume reference in the 40 sessions before T−20.
        reference = np.log(volume.iloc[i - 60 : i - 20]).mean() if i >= 60 else np.nan
        frame[side + "_volume"] = 100 * (np.log(volume) - reference)
    return frame, info


def _history_placebo(frame, codes, params, observed):
    """Slide the same 20+post DID through history before the actual pre-period."""
    post = params["post"]
    pre = int((frame.t < 0).sum())
    if params["outcome"] == "volume":
        # Each index's fixed log-volume reference cancels in its own post-minus-pre.
        # Raw log ratios also avoid bringing a later calibration into pseudo windows.
        spread = 100 * np.log(frame.treated_volume_raw / frame.control_volume_raw)
        earliest = 60
    else:
        spread = frame.treated_return - frame.control_return
        earliest = 21
    last = pre - 20 - post
    centers = np.arange(max(earliest, last - 249), last + 1)
    if len(centers) < 20:
        return None
    before = spread.rolling(20).mean().shift(1)
    after = spread.rolling(post).mean().shift(1 - post)
    estimates = (after - before).iloc[centers]
    absolute = estimates.abs()
    count = int((absolute >= abs(observed)).sum())
    n = len(estimates)
    metrics = {
        "observed": observed,
        "n": n,
        "n_ge": count,
        "percentile": 100 * (n - count) / n,
        "tail_p": (count + 1) / (n + 1),
    }
    result = analysis.pack(
        "placebo",
        frame[frame.t < post],
        codes,
        params,
        metrics,
        f"{n} 个历史伪事件中，有 {count} 个双重差分的绝对值达到或超过本次结果。",
        ["伪事件均取自事前，窗口彼此重叠。经验尾部比例仅供历史参照，不能证明因果。"],
    )
    result["distribution"] = [
        {"date": str(day.date()), "coef": float(value)}
        for day, value in estimates.items()
    ]
    return result


def _summary(result, days):
    return {
        "days": days,
        **{key: result["metrics"][key] for key in ("coef", "ci_lo", "ci_hi", "p")},
    }


def explore(
    event: str,
    as_of: str,
    treated: str,
    control: str,
    outcome: str,
    post: int,
    bandwidth: int,
    *,
    only=None,
    on_step=None,
    gap_only=False,
) -> dict:
    """Run market, DID, RDiT and historical placebo agents on a shared vintage.

    Dates are inclusive local trading dates. T counts as the first post-event
    observation. Each estimator waits for its own full window. A user-selected
    date establishes a comparison boundary only, not an exogenous treatment.
    Filter agents with only; placebo also requires DID. The optional callback
    receives (key, "start", None), then the result or a pending explanation.
    """
    agents = {"baseline", "did", "rdit", "placebo"}
    requested = agents if only is None else set(only)
    if not requested <= agents:
        raise ValueError("分析任务仅支持 baseline、did、rdit 和 placebo。")
    if "placebo" in requested:
        requested.add("did")
    if treated not in EQUITIES or control not in EQUITIES or treated == control:
        raise ValueError("请选择两个不同的权益指数。")
    if outcome not in ("return", "volume"):
        raise ValueError("指标仅支持收益率或成交量。")
    if type(post) is not int or post not in (5, 10):
        raise ValueError("双差事后窗口可选 5 或 10 个交易日。")
    if type(bandwidth) is not int or bandwidth not in (10, 15, 20):
        raise ValueError("断点半带宽可选 10、15 或 20 个交易日。")

    codes = (treated, control)
    frame, info = _observations(event, as_of, codes)
    params = dict(
        event=event,
        as_of=as_of,
        outcome=outcome,
        post=post,
        bandwidth=bandwidth,
        treated=treated,
        control=control,
    )
    pre, available = info["pre_days"], info["post_days"]
    chart = frame[frame.t.between(-20, 19)].copy()
    info.update(
        start=str(chart.index[0].date()),
        end=str(chart[chart.t < post].index[-1].date()),
    )
    outputs, pending = {}, {}
    windows = {"did": [], "rdit": []}
    gap_rdit = None

    def start(key):
        if on_step is not None:
            on_step(key, "start", None)

    def finish(key):
        if on_step is None:
            return
        if key in pending:
            on_step(key, "pending", pending[key])
        else:
            on_step(key, "done", outputs[key])

    if "baseline" in requested:
        start("baseline")
        if pre >= 21:
            outputs["baseline"] = analysis.baseline(chart, codes, params)
            if available < post:
                outputs["baseline"]["conclusion"] = (
                    f"事前 20 日及已收盘的 {available} 日，随回放更新。"
                )
        else:
            pending["baseline"] = "需要事前 20 日收益及首笔收益的前收盘价。"
        finish("baseline")

    for method, periods, selected, field, estimate in (
        ("did", (5, 10), post, "post", analysis.did),
        ("rdit", (10, 15, 20), bandwidth, "bandwidth", analysis.rdit),
    ):
        if method not in requested:
            continue
        start(method)
        for days in periods:
            min_pre = (
                60 if outcome == "volume" else (21 if method == "did" else days + 1)
            )
            if pre < min_pre or available < days:
                if days == selected:
                    if pre < min_pre:
                        pending[method] = (
                            f"需要至少 {min_pre} 个事前交易日，当前仅有 {pre} 日。"
                        )
                    else:
                        pending[method] = (
                            f"需第 {days} 个收盘，当前仅有 {available} 日，还差 {days - available} 日。"
                        )
                continue
            result = estimate(chart, codes, {**params, field: days})
            windows[method].append(_summary(result, days))
            if days == selected:
                outputs[method] = result
        if method == "rdit" and method in outputs:
            # The main RDiT estimates the reference alone; the bridge uses its pair spread.
            gap = chart.copy()
            gap["control_" + outcome] = (
                chart["treated_" + outcome] - chart["control_" + outcome]
            )
            gap_result = analysis.rdit(gap, codes, params)
            gap_rdit = _summary(gap_result, bandwidth)
            if gap_only:
                gap_result["universe"] = list(codes)
                gap_result["conclusion"] = "两侧局部趋势外推至交易时点分界处，系数为研究组减对照组的组差局部跳跃。"
                gap_result["risk"] = [
                    "其他同日消息和均值回归可产生组差跳跃。",
                    "组差假设两组对共同冲击的敏感度相同。",
                    "带宽和交易日历决定估计对象。",
                ]
                outputs["rdit"] = gap_result
        finish(method)

    if "placebo" in requested:
        start("placebo")
        if "did" in outputs:
            placebo = _history_placebo(
                frame, codes, params, outputs["did"]["metrics"]["coef"]
            )
            if placebo is not None:
                outputs["placebo"] = placebo
            else:
                pending["placebo"] = "真实事件基准期之前，可用的完整伪事件窗口不足 20 个。"
        else:
            pending["placebo"] = "等待所选双差窗口完整后，比较历史伪事件。"
        finish("placebo")

    chart["date"] = chart.index.strftime("%Y-%m-%d")
    path = chart.astype(object).where(chart.notna(), None).to_dict("records")
    return {
        "analysis": outputs,
        "pending": pending,
        "path": path,
        "windows": windows,
        "gap_rdit": gap_rdit,
        "params": params,
        "data_info": info,
        "start": info["start"],
        "end": info["end"],
        "instruments": list(codes),
        "as_of": as_of,
    }
