"""Deterministic finance cards over a single request-scoped market snapshot."""

from __future__ import annotations

from itertools import combinations
import json
from math import expm1, fsum, isfinite, log1p, sqrt
from statistics import correlation

import numpy as np
import pandas as pd

from .quant_skills import _METRICS, _TITLES, _pct

TITLES = {**_TITLES, "event_study": "金融事件研究 · AR 与 CAR"}


def _daily(snapshot):
    daily = snapshot["prices"].pct_change(fill_method=None).reindex(snapshot["dates"])
    daily = daily.drop(snapshot["meta"].get("invalid_returns", []), errors="ignore").dropna()
    if not np.isfinite(daily.to_numpy()).all():
        raise ValueError("日收益超出可计算范围，请核实收盘价。")
    return daily


def _annualized(returns):
    """Geometric annualization over the same valid returns as the volatility."""
    try:
        annual = expm1(fsum(log1p(r) for r in returns) * (252 / len(returns)))
    except (ValueError, OverflowError):
        return None
    return annual if isfinite(annual * 100) else None


def _risk(s, daily, notes):
    if not len(daily):
        raise ValueError("缺少可比的前收盘价，无法计算收益与风险。")
    rows, metrics, summaries = [], {}, []
    for code, prices in s["prices"].items():
        daily_returns = daily[code]
        total = float(prices.iloc[-1] / prices.iloc[0] - 1)
        underwater = prices / prices.cummax() - 1
        low = underwater.idxmin()
        high = prices.loc[:low].idxmax()
        draw = float(underwater.loc[low])
        annual = _annualized(daily_returns)
        annual_tag = (
            f"{annual * 100:+.3e}%" if annual is not None and abs(annual) >= 1e4 else _pct(annual)
        )
        vol = float(daily_returns.std(ddof=1) * sqrt(252)) if len(daily_returns) >= 2 else None
        sharpe = float(daily_returns.mean() * 252 / vol) if vol and vol > 1e-12 else None
        var95 = -float(daily_returns.quantile(0.05)) if len(daily_returns) >= 20 else None
        label = s["names"][code]
        tag = f"{vol:.2%}" if vol is not None else "—"
        rows.append(
            [
                label,
                _pct(total),
                tag,
                f"{draw:.2%}",
                high if draw else "—",
                low if draw else "—",
                f"{sharpe:.2f}" if sharpe is not None else "—",
                f"{var95:.2%}" if var95 is not None else "—",
                annual_tag,
            ]
        )
        metrics[code] = dict(
            n=len(daily_returns),
            **{"return": total},
            ann_vol=vol,
            drawdown=draw,
            peak=high if draw else None,
            trough=low if draw else None,
            sharpe=sharpe,
            var95=var95,
            ann_return=annual,
        )
        summaries.append(
            f"{label} 累计收益 {_pct(total)}，最大回撤 {draw:.2%}"
            + (f"，年化波动率 {tag}" if vol is not None else "")
            + (f"，折算年化收益率 {annual_tag}" if annual is not None else "")
        )
    notes.append(
        "年化收益率按有效日收益的几何平均折算为 252 个交易日，"
        "即所有有效 (1＋日收益) 的乘积取 252/有效日数 次方后减 1。"
    )
    if len(daily) % 252:
        notes.append(
            f"本次为非整年样本，共 {len(daily)} 个有效日收益。短期波动会被放大，年化值不宜用于预测。"
        )
    if s["meta"]["gaps"]:
        notes.append("样本覆盖不完整，年化剔除缺失和跨缺口日收益，可能与端点累计收益折算结果不同。")
    annual_missing = any(m["ann_return"] is None for m in metrics.values())
    if annual_missing:
        notes.append("部分标的年化折算超出可用数值范围，以“—”显示。")
    notes.append(
        "年化波动率采用日简单收益的样本标准差乘 √252。最大回撤按可见收盘路径从峰到谷计算。"
        "夏普比率按无风险利率为零年化。单日历史 VaR 95% 取收益率 5% 样本分位数的相反数。"
    )
    if len(daily) < 20:
        notes.append("有效收益样本不足 20 日，暂不报告 VaR。")
    if len(daily) < 2:
        notes.append("波动率和夏普比率至少需要两个日收益。")
    if any(m["sharpe"] is None for m in metrics.values()) and len(daily) > 1:
        notes.append("波动接近零的标的不报告夏普比率。")
    return dict(
        columns=[
            "标的",
            "累计涨跌",
            "年化波动率",
            "最大回撤",
            "峰值日",
            "谷值日",
            "年化夏普",
            "单日 VaR 95%",
            "年化收益率",
        ],
        rows=rows,
        metrics=metrics,
        summary="。".join(summaries) + "。",
        partial=len(daily) < 2 or annual_missing,
    )


def _correlation(s, daily, notes):
    if len(daily.columns) < 2:
        raise ValueError("相关性需要至少两个不同标的。")
    if len(daily) < 2:
        raise ValueError("相关性至少需要两对共同日收益。")
    rows, pairs, available = [], [], []
    for a, b in combinations(daily.columns, 2):
        x, y = daily[a].tolist(), daily[b].tolist()
        coef = None if min(np.ptp(x), np.ptp(y)) < 1e-14 else correlation(x, y)
        fa, fb = s["names"][a], s["names"][b]
        tag = "无波动，无法估计" if coef is None else f"{coef:+.4f}"
        rows.append([fa, fb, tag, str(len(daily))])
        pairs.append(dict(a=a, b=b, correlation=coef, n=len(daily)))
        if coef is not None:
            available.append((abs(coef), f"{fa}与{fb}的日收益相关系数为 {tag}"))
    if not available:
        raise ValueError("收益序列没有足够变化，无法估计相关系数。")
    prefix = "相关系数绝对值最高的组合为" if len(available) > 1 else ""
    notes.append("按共同交易日的简单收益计算 Pearson 相关系数。相关性不能证明因果。")
    return dict(
        columns=["标的 A", "标的 B", "相关系数", "共同收益样本"],
        rows=rows,
        summary=prefix + max(available)[1] + "。",
        metrics=dict(pairs=pairs),
        partial=len(available) != len(rows),
    )


def _prices(s, daily, notes, chart, base_first=False):
    dates = s["dates"]
    base = s["prices"].index[0]
    first_close = s["prices"].index[1] if base_first and len(s["prices"].index) > 1 else None
    base_for_return = first_close if first_close is not None else base
    last = dates[-1]
    if chart and base_for_return == last:
        raise ValueError("只有一个收盘价，无法绘制累计收益，请添加前收盘数据。")
    if base_first and first_close is not None:
        notes.append(f"累计收益以首日收盘 {first_close} 为基准。")
    rows, lines, metrics, summaries = [], [], {}, []
    for code, prices in s["prices"].items():
        label = s["names"][code]
        close = float(prices.loc[last])
        vol = s["volumes"].at[last, code]
        vol = float(vol) if pd.notna(vol) else None
        total = float(close / prices.loc[base_for_return] - 1) if base_for_return != last else None
        ret = float(daily.at[last, code]) if last in daily.index else None
        rows.append(
            [label, f"{close:,.2f}", _pct(ret), f"{vol:,.2f}" if vol is not None else "—", _pct(total)]
        )
        metrics[code] = dict(close=close, volume=vol, daily_return=ret, cumulative_return=total)
        if len(dates) == 1:
            price_label = "后复权收盘价为" if s["meta"]["basis_by_code"][code] == "股票后复权" else "收于"
            summaries.append(
                f"{label} {price_label} {close:,.2f}" + (f"（{_pct(ret)}）" if ret is not None else "")
            )
        else:
            summaries.append(f"{label} 累计 {_pct(total)}")
        if chart:
            values = ((prices.loc[dates] / prices.loc[base_for_return] - 1) * 100).round(6).tolist()
            lines.append(dict(name=label, values=values))
    units = s["meta"]["volume_units"]
    unit_text = (
        s["meta"]["volume_unit"]
        if len(set(units.values())) == 1
        else "、".join(f"{s['names'][code]}为{unit}" for code, unit in units.items())
    )
    notes.append("收盘和成交量取最后一个共同交易日的记录。成交量单位为" + unit_text + "。")
    if any(m["volume"] is None for m in metrics.values()):
        notes.append("部分成交量未提供，以“—”显示。")
    result = dict(
        columns=["标的", "期末收盘", "当日涨跌", "当日成交量", "累计涨跌"],
        rows=rows,
        metrics=metrics,
        summary=(last if len(dates) == 1 else "区间内") + "，" + "，".join(summaries) + "。",
    )
    if chart:
        result["series"] = dict(dates=dates, lines=lines)
    return result


def _extreme(s, daily, notes, metric):
    if len(s["names"]) != 1:
        raise ValueError("极值日一次只筛选一个标的。")
    if not isinstance(metric, str) or metric not in _METRICS:
        raise ValueError("请选择涨幅、跌幅、绝对涨跌幅、成交量或放量倍数。")
    code, label = next(iter(s["names"].items()))
    if metric in ("volume", "multiple"):
        volume = s["volumes"][code].loc[s["dates"]]
        if metric == "multiple":
            full = pd.concat([s["history_volumes"][code], volume])
            normal = np.exp(np.log(full.where(full > 0)).shift(21).rolling(40).mean())
            values = (volume / normal.loc[volume.index]).dropna()
            notes.append("放量倍数为当日成交量与此前第 60 至第 21 个共同交易日成交量几何均值之比。")
        else:
            values = volume.dropna()
            notes.append("成交量单位为" + s["meta"]["volume_units"][code] + "。")
    else:
        values = daily[code]
        notes.append("使用相对前一交易日收盘价的简单收益。")
    if values.empty:
        raise ValueError("可比较的行情不足，请补充前收盘价或相应成交量历史。")
    score = -values if metric == "down" else values.abs() if metric == "abs" else values
    day = score.idxmax()
    value = float(values.loc[day])
    if metric in ("up", "down") and score.loc[day] <= 0:
        raise ValueError("所选期间没有符合要求的涨跌方向。")
    shown = (
        f"{value:,.2f}"
        if metric == "volume"
        else f"{value:.2f} 倍"
        if metric == "multiple"
        else _pct(value)
    )
    if len(values) < len(s["dates"]):
        notes.append(f"有效筛选日仅有 {len(values)} 日。")
    notes.append("并列时取最早日期。按已知结果事后选样，不能视作事前预警。")
    return dict(
        columns=["标的", "日期", "筛选条件", "数值"],
        rows=[[label, day, _METRICS[metric], shown]],
        event=day,
        summary=f"{label} 在 {day} {_METRICS[metric]}，数值为 {shown}。",
        metrics=dict(code=code, metric=metric, event=day, value=value, n=len(values)),
        partial=len(values) < len(s["dates"]),
    )


def _event_study(s, daily, notes, event, post):
    """Fit the market model only on T-120 ... T-21 and score T ... T+post-1."""
    if len(s["names"]) != 2:
        raise ValueError("金融事件研究需要研究标的与一个不同的市场基准，请按该顺序指定。")
    if type(post) is not int or not 1 <= post <= 60:
        raise ValueError("金融事件窗口支持 1 至 60 日。")
    if not isinstance(event, str) or event not in s["dates"]:
        raise ValueError("所选事件日不在共同交易日内，请指定可用的市场反应日。")
    pos = s["dates"].index(event)
    if pos < 120:
        raise ValueError("市场模型需要事件前 120 个共同交易日的收益及其前收盘价。")
    all_dates = s["dates"][pos - 120 : pos + post]
    if not set(all_dates) <= set(daily.index):
        raise ValueError("估计期或事件窗口存在无法对齐的日收益，已暂停事件研究。")
    fit_days, target_days = all_dates[:100], all_dates[120:]
    asset, market = daily.columns
    x, y = daily.loc[fit_days, market].to_numpy(), daily.loc[fit_days, asset].to_numpy()
    if np.ptp(x) < 1e-12:
        raise ValueError("估计期内市场基准缺少波动，无法拟合市场模型。")
    matrix = np.column_stack([np.ones(len(x)), x])
    alpha, beta = np.linalg.lstsq(matrix, y, rcond=None)[0]
    realized = daily.loc[target_days, asset].to_numpy()
    expected = alpha + beta * daily.loc[target_days, market].to_numpy()
    ar = realized - expected
    car = ar.cumsum()
    first, second = s["names"][asset], s["names"][market]
    label = f"{first}相对{second}"
    notes.append(
        f"市场模型以{second}为基准，使用 {fit_days[0]} 至 {fit_days[-1]} 共 100 日"
        f"（T−120 至 T−21）拟合日简单收益，截距 {alpha:+.5f}，β 为 {beta:.4f}。"
        "AR 为实际收益减模型预期收益，CAR 按日相加，未作复利累乘。"
    )
    partial = len(target_days) != post
    if partial:
        notes.append(
            f"只观察到 {len(target_days)} 日，尚缺 {post - len(target_days)} 日，未补入后续行情。"
        )
    notes.append("同期消息、基准选择和估计误差均可能影响结果。异常表现本身不能识别净因果效应。")
    return dict(
        event=event,
        start=event,
        end=target_days[-1],
        count=len(target_days),
        summary=f"{label}，自 {event} 起已观察 {len(target_days)} 日，"
        f"首日异常收益 {_pct(ar[0])}，累计异常收益 {_pct(car[-1])}。",
        columns=["交易日", "实际收益", "模型预期", "AR", "CAR"],
        rows=[
            [day, _pct(r), _pct(f), _pct(a), _pct(c)]
            for day, r, f, a, c in zip(target_days, realized, expected, ar, car)
        ],
        metrics=dict(
            asset=asset,
            benchmark=market,
            n=100,
            estimation_start=fit_days[0],
            estimation_end=fit_days[-1],
            alpha=float(alpha),
            beta=float(beta),
            dates=target_days,
            realized=realized.tolist(),
            expected=expected.tolist(),
            ar=ar.tolist(),
            car=float(car[-1]),
            daily_car=car.tolist(),
            requested_post=post,
            observed_post=len(target_days),
        ),
        series=dict(
            dates=target_days,
            lines=[
                dict(name="异常收益 AR", values=(ar * 100).round(6).tolist()),
                dict(name="累计异常收益 CAR", values=(car * 100).round(6).tolist()),
            ],
        ),
        partial=partial,
        claim="descriptive",
    )


def run(name, snapshot, **kwargs):
    """All raw returns, volatility and VaR are fractions. Series use percentage points."""
    if not isinstance(name, str) or name not in TITLES:
        raise ValueError("请选择受支持的区间分析方法。")
    s, meta = snapshot, snapshot["meta"]
    daily = _daily(s)
    notes = [f"价格口径为{meta['basis']}。"]
    if "股票后复权" in meta["basis"]:
        notes.append("个股后复权价格用于历史比较，与当日实际成交价格有别。")
    if name == "event_study":
        result = _event_study(s, daily, notes, kwargs.get("event"), kwargs.get("post", 5))
    else:
        notes.append(
            f"{meta['start']} 至 {meta['end']}，共 {meta['count']} 个共同交易日，"
            f"{len(daily)} 个有效日收益。"
        )
        if name in ("risk", "chart", "prices") and meta["base_date"]:
            notes.append(f"累计收益以 {meta['base_date']} 收盘为基准。")
        if name in ("risk", "correlation") and len(daily) <= 20:
            notes.append("样本较短，估计可能不稳定。")
        if name == "risk":
            result = _risk(s, daily, notes)
        elif name == "correlation":
            result = _correlation(s, daily, notes)
        elif name == "extreme":
            result = _extreme(s, daily, notes, kwargs.get("metric", "down"))
        else:
            result = _prices(s, daily, notes, name == "chart", base_first=kwargs.get("base_first", False))
    card = dict(
        title=TITLES[name],
        start=meta["start"],
        end=meta["end"],
        count=meta["count"],
        snapshot_id=meta["snapshot_id"],
        source=meta["source"],
        claim="descriptive",
    )
    card.update(result)
    card["partial"] = bool(card.get("partial") or meta["gaps"])
    card["note"] = "".join(dict.fromkeys(notes + meta["gaps"] + meta["warnings"]))
    try:
        json.dumps(card, allow_nan=False)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("计算出现不可用数值，请检查行情范围和价格单位。") from None
    return card
