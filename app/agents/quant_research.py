"""Deterministic research tools over one market_data.get_market snapshot.

No I/O or event discovery. All returns in metrics are fractions; chart values
are percentages. The order of the price columns defines asset and benchmark.
"""

from __future__ import annotations

from bisect import bisect_left
from datetime import date
import json
from math import expm1, log1p, sqrt

import numpy as np
from statsmodels.regression.linear_model import OLS

from .finance_tools import _annualized, _daily


TITLES = {
    "factor_regression": "市场模型与基准风险",
    "portfolio": "投资组合与风险贡献",
    "event_windows": "多事件窗口表现",
    "rolling": "滚动年化波动率",
}
_OPTIONS = {
    "factor_regression": {"risk_free", "hac_lags"},
    "portfolio": {"weights"},
    "event_windows": {"events", "horizons", "before"},
    "rolling": {"window"},
}
_YEAR = 252


def _fmt(x, spec="+.2%"):
    return "—" if x is None else format(x, spec)


def _line(name, values):
    return {"name": name, "values": (np.asarray(values) * 100).round(6).tolist()}


def _factor(s, daily, notes, risk_free=0.0, hac_lags=None):
    if daily.shape[1] != 2:
        raise ValueError("市场模型需要两个标的，请依次提供研究标的和市场基准。")
    n = len(daily)
    if n < 20:
        raise ValueError(f"市场模型至少需要 20 个有效日收益，目前仅有 {n} 个。")
    if type(risk_free) not in (int, float) or not -1 < risk_free <= 1:
        raise ValueError("请用年化小数指定无风险利率，须大于 -1 且不超过 1，例如 0.02。")
    if hac_lags is None:
        hac_lags = int(4 * (n / 100) ** (2 / 9))
    if type(hac_lags) is not int or not 0 <= hac_lags <= min(n - 2, 252):
        raise ValueError(f"HAC 滞后阶数须为 0 至 {min(n - 2, 252)} 间的整数。")
    asset, benchmark = daily.columns
    a, b = s["names"][asset], s["names"][benchmark]
    r, m = daily.to_numpy().T
    if np.ptp(m) <= 1e-12 or np.ptp(r) <= 1e-12:
        raise ValueError("基准或标的日收益缺少波动，无法可靠估计市场模型和拟合优度。")
    rf = expm1(log1p(risk_free) / _YEAR)
    x = np.column_stack((np.ones(n), m - rf))
    fit = OLS(r - rf, x).fit(
        cov_type="HAC", cov_kwds={"maxlags": hac_lags, "use_correction": True}, use_t=False
    )
    alpha, beta = map(float, fit.params)
    r2 = float(fit.rsquared)
    active = r - m
    te = float(np.std(active, ddof=1) * sqrt(_YEAR))
    ir = float(active.mean() * _YEAR / te) if te > 1e-12 else None
    total, market = map(float, (1 + daily).prod() - 1)
    interval_a = interval_b = None
    if np.std(fit.resid) > 1e-12 and np.isfinite(fit.bse).all() and (fit.bse > 0).all():
        interval_a, interval_b = fit.conf_int().tolist()
    else:
        notes.append("残差或标准误接近零，区间估计不可用。")
    if ir is None:
        notes.append("跟踪误差接近零，不报告信息比率。")
    if n < 60:
        notes.append("样本不足 60 日，年化和区间估计容易受个别交易日影响。")
    if s["meta"].get("invalid_returns"):
        notes.append("已排除跨缺口日收益，累计复利与滞后阶数均按保留的有效收益计算。")
    notes.append(
        f"按年化无风险利率 {risk_free:.2%}、每年 252 日等效折为日利率，两列简单收益均先减该值。"
        f"以{b}解释{a}，日截距为 α，β 衡量市场敏感度。95% 区间使用 {hac_lags} 阶 Bartlett 核 "
        "Newey–West 标准误、自由度修正和正态近似。年化 α 为日 α 乘 252，未作复利。"
        "区间超额为两项累计收益相减。跟踪误差取日收益差的年化样本标准差，"
        "信息比率为年化日均差除以跟踪误差。历史 α 受基准和遗漏因子影响，不能据此认定投资能力。"
    )
    rows = [
        [
            "日 α",
            _fmt(alpha, "+.4%"),
            _fmt(interval_a[0], "+.4%") if interval_a else "—",
            _fmt(interval_a[1], "+.4%") if interval_a else "—",
        ],
        [
            "β",
            f"{beta:.4f}",
            _fmt(interval_b[0], ".4f") if interval_b else "—",
            _fmt(interval_b[1], ".4f") if interval_b else "—",
        ],
        ["R²", f"{r2:.2%}", "—", "—"],
        ["年化 α", _fmt(alpha * _YEAR), "—", "—"],
        [a + "累计", _fmt(total), "—", "—"],
        [b + "累计", _fmt(market), "—", "—"],
        ["累计超额", f"{(total - market) * 100:+.2f} 个百分点", "—", "—"],
        ["年化跟踪误差", f"{te:.2%}", "—", "—"],
        ["信息比率", _fmt(ir, "+.3f"), "—", "—"],
    ]
    return dict(
        summary=f"{a}相对{b}的累计超额为 {(total - market) * 100:+.2f} 个百分点。"
        f"日 α 为 {alpha:+.4%}，β 为 {beta:.3f}，R² 为 {r2:.2%}，年化跟踪误差为 {te:.2%}。",
        columns=["指标", "估计值", "HAC 95% 下限", "HAC 95% 上限"],
        rows=rows,
        metrics=dict(
            asset=asset,
            benchmark=benchmark,
            n=n,
            risk_free=risk_free,
            daily_rf=rf,
            hac_lags=hac_lags,
            alpha=alpha,
            alpha_ci95=interval_a,
            ann_alpha=alpha * _YEAR,
            beta=beta,
            beta_ci95=interval_b,
            r_squared=r2,
            asset_return=total,
            benchmark_return=market,
            active_return=total - market,
            tracking_error=te,
            information_ratio=ir,
        ),
        partial=interval_a is None,
    )


def _weights(codes, supplied):
    if supplied is None:
        return np.full(len(codes), 1.0 / len(codes))
    if isinstance(supplied, dict):
        if set(supplied) != set(codes):
            raise ValueError("权重字典须与快照的证券代码逐一对应。")
        supplied = [supplied[c] for c in codes]
    if (
        not isinstance(supplied, list)
        or len(supplied) != len(codes)
        or not all(type(x) in (float, int) and 0 <= x <= 1 for x in supplied)
        or abs(sum(supplied) - 1) > 1e-8
    ):
        raise ValueError("请按标的顺序填写非负小数权重，数量需匹配且合计为 1，例如 [0.6, 0.4]。")
    return np.array(supplied) / sum(supplied)


def _portfolio(s, daily, notes, weights=None):
    codes = list(daily.columns)
    if len(codes) < 2:
        raise ValueError("组合分析至少需要两个不同的标的。")
    w = _weights(codes, weights)
    n = len(daily)
    if n < 2 or n != len(s["prices"]) - 1:
        raise ValueError("按日再平衡需要至少两个连续的日收益，请补齐缺失的共同收盘价或缩短区间。")
    path = daily.to_numpy() @ w
    wealth = np.r_[1.0, 1 + path].cumprod()
    underwater = wealth / np.maximum.accumulate(wealth) - 1
    low = int(np.argmin(underwater))
    high = int(np.argmax(wealth[: low + 1]))
    peak = s["prices"].index[high] if low else None
    trough = s["prices"].index[low] if low else None
    total, draw = float(wealth[-1] - 1), float(underwater[low])
    covariance = daily.cov().to_numpy() * _YEAR
    volatility = float(np.std(path, ddof=1) * sqrt(_YEAR))
    has_risk = volatility > 1e-12
    sharpe = float(path.mean() * _YEAR / volatility) if has_risk else None
    # Euler allocation of annualized volatility, including negative diversification contributions.
    allocations = w * (covariance @ w) / volatility if has_risk else [None] * len(codes)
    components, rows = {}, []
    for i, code in enumerate(codes):
        vol = sqrt(covariance[i, i])
        allocation = float(allocations[i]) if has_risk else None
        share = allocation / volatility if has_risk else None
        components[code] = dict(weight=float(w[i]), ann_vol=vol, contribution=allocation, share=share)
        rows.append([s["names"][code], f"{w[i]:.2%}", f"{vol:.2%}", _fmt(allocation), _fmt(share)])
    rows.append(
        [
            "组合",
            "100%",
            f"{volatility:.2%}",
            _fmt(volatility) if has_risk else "—",
            "100%" if has_risk else "—",
        ]
    )
    q05 = q95 = var = es = None
    if n >= 20:
        q05, q95 = map(float, np.quantile(path, [0.05, 0.95]))
        var = -q05
        es = -float(path[path <= q05].mean())
        tail = (
            f"日收益 5% 和 95% 分位数为 {q05:+.2%} 和 {q95:+.2%}。"
            f"单日历史 VaR 95% 为 {var:.2%}，尾部平均损失为 {es:.2%}。"
        )
    else:
        tail = "不足 20 个日收益，暂不估计尾部分位数和历史 VaR。"
    if not has_risk:
        notes.append("组合波动接近零，不报告夏普比率和波动贡献。")
    notes.append(
        f"每个交易日开始前恢复目标权重，允许零权重，不计税费、冲击成本及交易限制。"
        f"净值以 {s['prices'].index[0]} 收盘为 1，按日简单收益复利。"
        "样本协方差按 252 日年化。波动贡献为权重乘该标的与组合的年化协方差再除以组合波动率，"
        "可为负值。占比为该项贡献除以组合波动率。夏普比率假设无风险利率为零。"
        "历史 VaR 取日收益 5% 分位数的相反数，尾部损失取该分位及以下日收益的平均值再取反。"
        "历史极端样本有限，分位数不能限定未来损失。"
    )
    return dict(
        summary=f"{'等权' if weights is None else '指定权重'}组合每日再平衡，累计收益 {total:+.2%}，"
        f"年化波动率 {volatility:.2%}，最大回撤 {draw:.2%}，"
        f"年化夏普比率 {_fmt(sharpe, '.2f')}。{tail}",
        columns=["标的", "权重", "年化波动率", "波动贡献", "贡献占比"],
        rows=rows,
        metrics=dict(
            n=n,
            weights=dict(zip(codes, w.tolist())),
            components=components,
            cumulative_return=total,
            ann_return=_annualized(path),
            ann_vol=volatility,
            drawdown=draw,
            peak=peak,
            trough=trough,
            sharpe=sharpe,
            q05=q05,
            q50=float(np.median(path)),
            q95=q95,
            var95=var,
            es95=es,
        ),
        series=dict(
            dates=daily.index.tolist(),
            lines=[_line("组合累计收益", wealth[1:] - 1), _line("回撤", underwater[1:])],
        ),
        partial=not has_risk or n < 20,
    )


def _events(events, horizons):
    if not isinstance(events, list) or not 1 <= len(events) <= 30:
        raise ValueError("请明确提供 1 至 30 个事件，包含 id、session 和 title。")
    if (
        not isinstance(horizons, list)
        or not 1 <= len(horizons) <= 8
        or any(type(h) is not int or not 1 <= h <= 120 for h in horizons)
        or len(set(horizons)) != len(horizons)
    ):
        raise ValueError("请给出 1 至 8 个不同的窗口长度，每个须为 1 至 120 间的整数交易日。")
    cleaned = {}
    for event in events:
        if not isinstance(event, dict) or any(
            not isinstance(event.get(k), str) or not event[k].strip() for k in ("id", "session", "title")
        ):
            raise ValueError("每个事件须指定非空的 id、session 和 title。")
        identifier, day, title = (event[k].strip() for k in ("id", "session", "title"))
        if identifier in cleaned:
            raise ValueError("事件 id 重复，请为每个事件指定独立编号。")
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except ValueError:
            raise ValueError("事件 session 须为有效日期 YYYY-MM-DD。") from None
        cleaned[identifier] = dict(id=identifier, session=day, title=title)
    return cleaned


def _windows(s, daily, notes, events=None, horizons=None, before=False):
    if daily.shape[1] not in (1, 2):
        raise ValueError("事件窗口仅支持一个研究标的及一个可选的市场基准。")
    horizons = [1, 5, 20] if horizons is None else horizons
    items = _events(events, horizons)
    dates, prices = s["dates"], s["prices"]
    asset, *other = daily.columns
    benchmark = other[0] if other else None
    first = s["meta"].get("requested_start")
    valid = set(daily.index)
    windows = []
    for event in items.values():
        session = event["session"]
        pos = bisect_left(dates, session)
        prior_to_sample = session <= prices.index[0] and session < dates[0]
        if (first and session < first) or prior_to_sample or pos == len(dates):
            event["start"] = None
        else:
            event["start"] = dates[pos]
        for h in horizons:
            row = dict(
                id=event["id"],
                horizon=h,
                start=event["start"],
                end=None,
                asset_return=None,
                benchmark_return=None,
                active_return=None,
                status="完整",
                overlap=False,
            )
            if event["start"] is None:
                row["status"] = "超出观察范围"
            elif pos + h > len(dates):
                row["status"] = f"仅有 {len(dates) - pos} 日"
            elif not valid.issuperset(dates[pos : pos + h]):
                row["status"] = "缺少前收盘或窗口有缺口"
            else:
                row["end"] = dates[pos + h - 1]
                base = prices.index.get_loc(event["start"]) - 1
                row["base_date"] = prices.index[base]
                returns = prices.loc[row["end"]] / prices.iloc[base] - 1
                row["asset_return"] = float(returns[asset])
                if benchmark:
                    row["benchmark_return"] = float(returns[benchmark])
                    row["active_return"] = row["asset_return"] - row["benchmark_return"]
            if before:
                row.update(pre_return=None, pre_start=None, pre_end=None, pre_benchmark=None)
                if event["start"] and pos >= h and valid.issuperset(dates[pos - h : pos]):
                    first_idx = prices.index.get_loc(dates[pos - h])
                    if first_idx > 0:
                        pre = prices.loc[dates[pos - 1]] / prices.iloc[first_idx - 1] - 1
                        row.update(
                            pre_return=float(pre[asset]),
                            pre_start=dates[pos - h],
                            pre_end=dates[pos - 1],
                            pre_benchmark=float(pre[benchmark]) if benchmark else None,
                        )
                if row["pre_return"] is None:
                    row["status"] = "事前窗口不足" if row["end"] else row["status"] + "，事前也不足"
            windows.append(row)
    complete = [w for w in windows if w["end"]]
    grouped, summaries = {}, []
    for h in horizons:
        group = [w for w in complete if w["horizon"] == h]
        for w in group:
            w["overlap"] = any(
                w is not v and w["start"] <= v["end"] and v["start"] <= w["end"] for v in group
            )
        values = [w["asset_return"] for w in group]
        mean = float(np.mean(values)) if group else None
        active = float(np.mean([w["active_return"] for w in group])) if group and benchmark else None
        grouped[str(h)] = dict(
            n=len(group),
            overlaps=sum(w["overlap"] for w in group),
            mean_return=mean,
            mean_active=active,
            median_return=float(np.median(values)) if group else None,
        )
        summary = ("事后" if before else "") + f"{h} 日完整 {len(group)}/{len(items)} 个"
        if group:
            summary += f"，平均收益 {mean:+.2%}"
        if active is not None:
            summary += f"，平均超额 {active * 100:+.2f} 个百分点"
        summaries.append(summary + "。")
    columns = ["事件", "给定日期", "起算日", "窗口", "截止日", s["names"][asset]]
    if benchmark:
        columns.extend([s["names"][benchmark], "超额（百分点）"])
    if before:
        columns[5] = "事后 · " + columns[5]
        columns.extend(["事前起算日", "事前截止日", "事前 · " + s["names"][asset]])
        if benchmark:
            columns.append("事前 · " + s["names"][benchmark])
        notes.append("事前窗口截至起算日前一交易日，事后窗口含起算日。汇总均值按完整的事后窗口计算。")
    rows = []
    for w in windows:
        event = items[w["id"]]
        cells = [
            f"{w['id']} · {event['title']}",
            event["session"],
            w["start"] or "—",
            f"{w['horizon']} 日",
            w["end"] or "—",
            _fmt(w["asset_return"]),
        ]
        if benchmark:
            cells.extend(
                [_fmt(w["benchmark_return"]), f"{w['active_return'] * 100:+.2f}" if w["end"] else "—"]
            )
        if before:
            cells.extend([w["pre_start"] or "—", w["pre_end"] or "—", _fmt(w["pre_return"])])
            if benchmark:
                cells.append(_fmt(w["pre_benchmark"]))
        rows.append(cells + [w["status"] + (" · 窗口重叠" if w["overlap"] else "")])
    if any(w["overlap"] for w in windows):
        summaries.append("部分事件窗口重叠，样本不能视为独立。")
    if benchmark:
        notes.append("超额按标的与基准累计收益之差计算，未调整市场风险。")
    notes.append(
        "给定日期须已按时区和发布时点确定，收盘后公布的消息应提供下一可观察日期。"
        "遇休市顺延到首个共同交易日，以其前收盘为基准，首日计作第 1 日。"
        "各期限仅对完整窗口等权平均，重叠按同期限内不同事件标记，均值仍含重叠样本。"
        "同期消息、事件选择及样本重叠可能影响比较，不能归因为事件的净效应。"
    )
    label = s["names"][asset] + (f"相对{s['names'][benchmark]}" if benchmark else "")
    return dict(
        summary=f"{label}，共 {len(items)} 个事件。" + "".join(summaries),
        columns=columns + ["可比性"],
        rows=rows,
        metrics=dict(
            asset=asset,
            benchmark=benchmark,
            events=list(items.values()),
            horizons=horizons,
            windows=windows,
            by_horizon=grouped,
            complete=len(complete),
        ),
        partial=len(complete) != len(windows)
        or (before and any(w["pre_return"] is None for w in windows)),
        claim="descriptive" if complete else "insufficient",
    )


def _rolling(s, daily, notes, window=20):
    if type(window) is not int or not 2 <= window <= _YEAR:
        raise ValueError("滚动窗口须为 2 至 252 间的整数交易日。")
    # Restore invalid sessions as missing values so no window bridges a gap.
    vol = daily.reindex(s["dates"]).rolling(window).std(ddof=1) * sqrt(_YEAR)
    valid = vol.dropna()
    if valid.empty:
        raise ValueError(f"需要至少 {window} 个连续、有效的日收益才能计算滚动波动率。")
    rows, metrics, lines, summaries = [], {}, [], []
    for code, values in valid.items():
        label = s["names"][code]
        latest, median, peak = map(float, (values.iloc[-1], values.median(), values.max()))
        metrics[code] = dict(latest=latest, median=median, peak=peak, peak_date=values.idxmax())
        rows.append([label, f"{latest:.2%}", f"{median:.2%}", f"{peak:.2%}", values.idxmax()])
        summaries.append(f"{label}为 {latest:.2%}")
        lines.append(_line(label, values))
    notes.append(
        f"每个窗口以当日及此前 {window - 1} 个有效日收益的样本标准差乘 √252。"
        "只使用连续完整的窗口，相邻窗口共享观测，历史波动不能直接预测未来风险。"
    )
    result = dict(
        summary=f"截至 {valid.index[-1]}，按最近 {window} 日计算的年化波动率，"
        + "，".join(summaries)
        + "。",
        columns=["标的", "最近有效窗口", "样本中位数", "最高值", "最高值日期"],
        rows=rows,
        metrics=dict(
            window=window, n=len(valid), first=valid.index[0], last=valid.index[-1], assets=metrics
        ),
        partial=len(valid) < len(vol) - window + 1,
    )
    if len(vol.loc[valid.index[0] : valid.index[-1]]) == len(valid):
        result["series"] = dict(dates=valid.index.tolist(), lines=lines)
    else:
        notes.append("完整窗口之间有缺口，未用连线跨越缺失区间。")
    return result


_TOOLS = {
    "factor_regression": _factor,
    "portfolio": _portfolio,
    "event_windows": _windows,
    "rolling": _rolling,
}


def run(name, snap, **options):
    """Return a JSON-safe result card. No network, date inference or sample extension."""
    if not isinstance(name, str) or name not in _TOOLS:
        raise ValueError("请选择市场模型、组合分析、事件窗口或滚动风险。")
    if set(options) - _OPTIONS[name]:
        raise ValueError("工具参数不匹配。可用参数为 " + "、".join(sorted(_OPTIONS[name])) + "。")
    meta = snap["meta"]
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            daily = _daily(snap)
            notes = [
                f"{meta['start']} 至 {meta['end']}，共 {len(daily)} 个有效日收益。价格口径为{meta['basis']}。"
            ]
            result = _TOOLS[name](snap, daily, notes, **options)
            card = dict(
                title=TITLES[name],
                claim="descriptive",
                start=meta["start"],
                end=meta["end"],
                count=meta["count"],
                as_of=meta["as_of"],
                source=meta["source"],
                snapshot_id=meta["snapshot_id"],
            )
            card.update(result)
            card["partial"] = bool(card.get("partial") or meta["partial"])
            card["note"] = "".join(dict.fromkeys(notes + meta["gaps"] + meta["warnings"]))
    except (ArithmeticError, np.linalg.LinAlgError) as exc:
        raise ValueError("样本数值异常，无法稳定计算，请核对价格和收益范围。") from exc
    try:
        json.dumps(card, allow_nan=False)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("结果含无效数值或字段，请核实样本。") from None
    return card
