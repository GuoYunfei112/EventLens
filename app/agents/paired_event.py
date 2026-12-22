"""Apply the project's historical event estimators to validated stock/index snapshots."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import timedelta
from hashlib import sha256

import numpy as np
import pandas as pd

from . import analysis_agents as analysis, explore_agent, market_data


_TITLES = {"did": "双重差分", "placebo": "历史安慰剂检验", "rdit": "时间断点", "baseline": "事件窗口表现"}
_LABELS = {
    "coef": "估计值",
    "se": "标准误",
    "ci_lo": "95% 下限",
    "ci_hi": "95% 上限",
    "p": "p 值",
    "pretrend_p": "事前趋势联合检验 p 值",
    "treated_pre": "第一组事前均值",
    "treated_post": "第一组事后均值",
    "control_pre": "第二组事前均值",
    "control_post": "第二组事后均值",
    "observed": "实际双差",
    "n_ge": "绝对值不低于实际双差的次数",
    "tail_p": "修正尾部比例",
    "percentile": "历史百分位（%）",
    "n": "样本数",
    "treated_return_pct": "第一组累计收益（%）",
    "control_return_pct": "第二组累计收益（%）",
    "treated_ann_vol_pct": "第一组年化波动（%）",
    "control_ann_vol_pct": "第二组年化波动（%）",
    "treated_drawdown_pct": "第一组最大回撤（%）",
    "control_drawdown_pct": "第二组最大回撤（%）",
}


def _acquire(codes, event, config, end, pre, post, stage, snapshot):
    """Fetch once. Resolve closures against the exchange calendar before aligning instruments."""
    if not isinstance(codes, (list, tuple)) or not 1 <= len(codes) <= 2:
        raise ValueError("事件窗口需要一个或两个证券。")
    online = (
        snapshot is None
        and config.get("online")
        and config.get("frame") is None
        and config.get("provider") != "local"
    )
    codes = [market_data.resolve_symbol(c, online) for c in codes]
    if len(set(codes)) != len(codes):
        raise ValueError("两个比较对象必须不同。")
    if stage is not None:
        if type(stage) is not int or not 0 <= stage <= 19:
            raise ValueError("观察日须介于事件日起第 1 至第 20 个交易日。")
        post = min(post, stage + 1)
    day = market_data._date(event, "事件日期")
    limit = market_data.quote_source._complete_day()
    if end is not None:
        limit = min(limit, market_data._date(end, "观察截止日"))
    if day > limit:
        raise ValueError("事件日不得晚于已收盘的观察截止日。")

    local, _ = market_data._local()
    calendar = (
        [] if local.empty else sorted(local.loc[local.code == "000300", "date"].astype(str).unique())
    )
    first = bisect_left(calendar, event)
    in_calendar = first < len(calendar) and calendar[0] <= event
    if in_calendar and first + post <= len(calendar):
        limit = min(limit, market_data._date(calendar[first + post - 1], "窗口末日"))
    else:
        # A conservative upper bound for holidays, never the final observation boundary.
        limit = min(limit, day + timedelta(days=post * 2 + 20))

    if snapshot is None:
        fetch = codes.copy()
        if (
            online
            and (not in_calendar or limit.isoformat() > calendar[-1])
            and not any(c in market_data.INDEXES for c in codes)
        ):
            # Outside the cache, retain a calendar witness even when all stocks were suspended.
            fetch.append("000300")
        # An upload may include padded rows on weekends or closed-market dates.
        lookback = pre * 2 if config.get("frame") is not None else pre
        snapshot = market_data.get_market(
            fetch, days=lookback + (limit - day).days + 2, end=limit.isoformat(), **config
        )
    m = snapshot["meta"]
    if not set(codes) <= set(m["codes"]):
        raise ValueError("现有行情不包含全部比较对象。")
    available = [d for d in snapshot["prices"].index if d <= limit.isoformat()]
    if m["provider"] == "upload":
        # The exchange calendar takes precedence over zero-filled public holidays.
        sessions = set(calendar)
        available = [
            d
            for d in available
            if (
                d in sessions
                if calendar and calendar[0] <= d <= calendar[-1]
                else market_data._date(d, "日线日期").weekday() < 5
            )
        ]
    i = bisect_left(available, event)
    if i == len(available):
        raise ValueError("截至观察日尚无事件后共同交易记录，请核对交易日、停牌及样本范围。")
    session = available[i]
    if in_calendar and session != calendar[first]:
        raise ValueError(f"事件反应日 {calendar[first]} 缺少共同交易记录，请排查停牌或缺数。")
    if any(event <= d <= session for d in m.get("missing_dates", [])):
        raise ValueError("事件反应日发生停牌或缺数，不能跳至下一共同交易日。")
    dates = available[: i + post]
    # For an upload the two assets might both omit a session. Audit against the
    # known part of the exchange calendar, without altering a shared snapshot.
    if m["provider"] == "upload":
        known = calendar[bisect_left(calendar, dates[0]) : bisect_right(calendar, dates[-1])]
        absent = set(known).difference(dates).union(m.get("missing_dates", []))
        warnings = list(m.get("warnings", []))
        if not calendar or dates[0] < calendar[0] or dates[-1] > calendar[-1]:
            warnings.append("超出本地交易日历的部分按所给日线对齐，无法发现所有证券同时缺失的交易日。")
        snapshot = dict(snapshot, meta=dict(m, missing_dates=sorted(absent), warnings=warnings))
    return snapshot, codes, dates, i


def _window(snap, codes, dates, i, event, pre, post, *, prior=True):
    required = pre + int(prior)
    if i < required:
        raise ValueError(f"需至少 {required} 个事前收盘记录，当前仅有 {i} 个。")
    if len(dates) - i < post:
        raise ValueError(f"需含事件日在内的 {post} 个事后收盘，当前仅有 {len(dates) - i} 个。")
    selected = dates[i - required : i + post]
    observed = dates[i - pre : i + post]
    m = snap["meta"]
    missing = [d for d in m.get("missing_dates", []) if selected[0] <= d <= selected[-1]]
    invalid = set(m.get("invalid_returns", [])) & set(selected[1:])
    if missing or invalid:
        raise ValueError("所需窗口内存在停牌或日线缺口，不能跨缺口计算收益或压缩事件窗口。")
    prices = snap["prices"].loc[selected, codes].copy()
    volumes = snap["volumes"].loc[selected, codes].copy()
    if not np.isfinite(prices).all().all() or (prices <= 0).any().any() or (volumes == 0).any().any():
        raise ValueError("样本存在停牌、无效价格或缺数，不能计算完整事件窗口。")
    warnings = list(m.get("warnings", []))
    if event != dates[i]:
        warnings.append(f"给定日期 {event} 无共同收盘记录，按首个可观察交易日 {dates[i]} 起算。")
    # Hash the selected vintage, not the over-fetched tail or a later, supplied snapshot.
    serial = m["source"] + prices.to_csv(float_format="%.17g") + volumes.to_csv(float_format="%.17g")
    bases = {code: m["basis_by_code"][code] for code in codes}
    units = {code: m["volume_units"][code] for code in codes}
    meta = dict(
        source=m["source"],
        provider=m["provider"],
        codes=codes,
        start=observed[0],
        end=observed[-1],
        as_of=observed[-1],
        event=dates[i],
        requested_event=event,
        count=len(observed),
        base_date=selected[0] if prior else None,
        basis="、".join(dict.fromkeys(bases.values())),
        volume_unit="、".join(dict.fromkeys(units.values())),
        basis_by_code=bases,
        volume_units=units,
        return_count=len(selected) - 1,
        warnings=warnings,
        gaps=[],
        missing_dates=[],
        invalid_returns=[],
        partial=False,
        snapshot_id=sha256(serial.encode()).hexdigest()[:16],
    )
    return dict(
        prices=prices,
        volumes=volumes,
        dates=observed,
        names={c: snap["names"][c] for c in codes},
        meta=meta,
        history_volumes=snap["volumes"].loc[dates[max(i - pre - 60, 0) : i - pre], codes].copy(),
    )


def get_window(codes, event, config, *, end=None, pre=20, post=20, stage=None, snapshot=None):
    """Return a strict, aligned pre + post market snapshot with a prior close and T counted as post."""
    if type(pre) is not int or type(post) is not int or not (1 <= pre <= 1000 and 1 <= post <= 60):
        raise ValueError("请检查事件前后交易日数。")
    source = _acquire(codes, event, config, end, pre, post, stage, snapshot)
    return _window(*source, event, pre, post)


def _transform(window, outcome):
    prices, volumes = window["prices"], window["volumes"]
    day = window["meta"]["event"]
    i = prices.index.get_loc(day)
    frame = pd.DataFrame({"t": np.arange(len(prices)) - i}, index=prices.index)
    if outcome == "volume" and (
        i < 60 or not np.isfinite(volumes).all().all() or (volumes <= 0).any().any()
    ):
        raise ValueError("对数成交量需要事件前 60 日至所选窗口末日的正成交量。")
    for code, side in zip(reversed(window["meta"]["codes"]), ("control", "treated")):
        close = prices[code]
        frame[side + "_return"] = 100 * np.log(close / close.shift())
        if outcome == "volume":
            # Keep the fixed 40-session reference used in the original course project.
            logv = np.log(volumes[code])
            frame[side + "_volume_raw"] = volumes[code]
            frame[side + "_volume"] = 100 * (logv - logv.iloc[i - 60 : i - 20].mean())
    frame.index = pd.to_datetime(frame.index)
    return frame


def _estimate(key, source, event, outcome, post, width):
    snap, codes, dates, i = source
    before, after = (width, width) if key == "rdit" else (20, post)
    volume = key != "baseline" and outcome == "volume"
    pre = 60 if volume else before
    if key == "placebo":
        # Match the last 250 historical windows used by _history_placebo, with no overlap with T−20.
        first = (60 if volume else 21) + 20 + post
        if i < first + 19:
            raise ValueError("真实事件基准期之前的完整历史伪事件窗口不足 20 个。")
        pre = min(i, first + 249)
    window = _window(snap, codes, dates, i, event, pre, after, prior=not volume and key != "placebo")
    meta = window["meta"]
    frame = _transform(window, outcome if key != "baseline" else "return")
    params = dict(
        event=dates[i],
        requested_event=event,
        as_of=meta["end"],
        outcome=outcome,
        post=post,
        bandwidth=width,
        treated=codes[0] if len(codes) == 2 else None,
        control=codes[-1],
    )
    if volume:
        meta.update(calibration_start=dates[i - 60], calibration_end=dates[i - 21])
    if key != "placebo":
        meta.update(start=dates[i - before], count=before + after)
        if volume:
            meta.pop("return_count", None)
    with np.errstate(divide="ignore", invalid="ignore"):
        if key == "rdit":
            raw = analysis.rdit(frame, (params["treated"], codes[-1]), params)
        elif key == "baseline":
            raw = analysis.baseline(frame, codes, params)
            first, second = [window["names"][c] for c in codes]
            m = raw["metrics"]
            raw["conclusion"] = (
                f"事件前 20 日至事件起第 {post} 日，{first}累计收益 {m['treated_return_pct']:+.2f}%，"
                f"{second}累计收益 {m['control_return_pct']:+.2f}%。"
            )
        else:
            raw = analysis.did(frame, codes, params)
            if key == "placebo":
                raw = explore_agent._history_placebo(frame, codes, params, raw["metrics"]["coef"])
                if raw is None:
                    raise ValueError("真实事件基准期之前的完整历史伪事件窗口不足 20 个。")
    return _card(key, raw, window), meta


def _card(key, raw, window):
    m, params = raw["metrics"], raw["params"]
    names = [window["names"][c] for c in raw["universe"]]
    unit = "对数成交量点" if params["outcome"] == "volume" else "对数收益率点"
    risks = list(raw["risk"])
    summary = raw["conclusion"]
    if key in ("did", "rdit"):
        if not np.isfinite(m["coef"]):
            raise ValueError("可用样本不足以估计该项变化。")
        if not np.isfinite(m["se"]) or m["se"] <= 1e-12:
            for field in ("se", "ci_lo", "ci_hi", "p"):
                m[field] = None
            risks.append("残差波动不足，无法可靠估计标准误、区间与显著性。")
        if key == "did":
            if not np.isfinite(m["pretrend_p"]) or m["se"] is None:
                m["pretrend_p"] = None
                risks.append("事前变化不足，无法完成事前趋势检验。")
            elif m["pretrend_p"] < 0.05:
                risks.append("事前趋势联合检验提示两组原有走势存在差异。")
            summary = f"{names[0]}相对{names[1]}的日均变化双差为 {m['coef']:+.2f} 个{unit}。"
        else:
            summary = f"{names[0]}在事件分界处的估计跳跃为 {m['coef']:+.2f} 个{unit}。"
        if m["se"] is not None:
            summary += f"95% 区间为 [{m['ci_lo']:+.2f}, {m['ci_hi']:+.2f}]。"
    if key != "baseline":
        risks.append("仅描述相对变化或局部跳跃。同期消息和暴露差异可能影响结果，不能据此认定因果效应。")
    meta = window["meta"]
    note = f"{'、'.join(names)}，{meta['start']} 至 {meta['end']}。"
    if key != "baseline":
        note += f"单位为{unit}。"
    if key in ("did", "rdit"):
        note += "使用 HAC(3) 标准误。"
    if "calibration_start" in meta:
        note += f"按 {meta['calibration_start']} 至 {meta['calibration_end']} 的 40 个交易日校准成交量。"
    return dict(
        raw,
        key=key,
        title=_TITLES[key],
        summary=summary,
        conclusion=summary,
        risk=risks,
        columns=["指标", "结果"],
        rows=[
            [_LABELS[k], f"{v:.6g}" if v is not None else "无法估计"]
            for k, v in m.items()
            if k in _LABELS
        ],
        note=note + " ".join(risks),
    )


def run(plan, config, snapshot=None):
    """Run the project's estimators in the supplied order, keeping independent successful results."""
    codes, event, steps = plan["codes"], plan["event"], plan["steps"]
    if not isinstance(steps, (tuple, list)) or not steps or not set(steps) <= _TITLES.keys():
        raise ValueError("仅支持双差、时间断点、历史安慰剂或事件窗口表现。")
    pair = any(k != "rdit" for k in steps)
    if not isinstance(codes, (tuple, list)) or len(codes) not in ((2,) if pair else (1, 2)):
        raise ValueError("双重差分及安慰剂需要按研究对象、比较基准的顺序提供两个不同证券。")
    outcome, post, width = plan.get("outcome", "return"), plan.get("post", 5), plan.get("bandwidth", 15)
    if (
        type(post) is not int
        or post not in (5, 10)
        or type(width) is not int
        or width not in (10, 15, 20)
    ):
        raise ValueError("双差事后窗口选 5 或 10 日，时间断点半带宽选 10、15 或 20 日。")
    if outcome not in ("volume", "return"):
        raise ValueError("结果变量仅支持成交量或收益率。")
    pre = 60 if outcome == "volume" else 21
    if "placebo" in steps:
        pre += 20 + post + 249
    source = _acquire(
        codes,
        event,
        config,
        plan.get("end"),
        pre,
        max(width if "rdit" in steps else 0, post if pair else 0),
        plan.get("stage"),
        snapshot,
    )
    cards, pending, risks, records, metas = [], [], [], [], []
    for key in dict.fromkeys(steps):
        try:
            card, meta = _estimate(key, source, event, outcome, post, width)
        except ValueError as error:
            pending.append(key)
            msg = _TITLES[key] + "未完成。" + str(error)
            risks.append(msg)
            records.append(dict(title=_TITLES[key], state="pending", detail=msg))
            continue
        cards.append(card)
        metas.append(meta)
        risks.extend(meta["warnings"] + card["risk"])
        records.append(dict(title=card["title"], state="done", detail=card["summary"]))
    if not cards:
        raise ValueError("".join(risks))
    meta = max(metas, key=lambda m: m["end"]).copy()
    if len(metas) > 1:
        meta["start"] = min(m["start"] for m in metas)
        meta["count"] = bisect_right(source[2], meta["end"]) - bisect_left(source[2], meta["start"])
        meta.pop("snapshot_id", None)
        meta.pop("return_count", None)
        meta.pop("base_date", None)
    design = dict(
        method="、".join(_TITLES[k] for k in steps),
        reason=f"以 {meta['event']} 为首个事后交易日。"
        + (f"双差比较事前 20 日与事后 {post} 日。 " if set(steps) & {"did", "placebo"} else "")
        + (f"时间断点按两侧各 {width} 日估计最后一个标的的局部跳跃。" if "rdit" in steps else ""),
        claim="描述性结果",
        assumptions=["双差作因果解释需要平行趋势及合理的对照选择。"]
        if pair
        else ["需要排除分界处其他同步冲击。"],
    )
    return dict(
        status="partial" if pending else "complete",
        headline=cards[0]["summary"],
        paragraphs=[x["summary"] for x in cards[1:]],
        cards=cards,
        meta=meta,
        design=design,
        risks=list(dict.fromkeys(risks)),
        pending=pending,
        plan=records,
    )
