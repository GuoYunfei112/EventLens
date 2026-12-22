"""Project IV diagnostics with a strict pre-open alignment for any asset pair."""

from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
from time import monotonic

import numpy as np
import pandas as pd
import requests
from scipy.stats import norm
import statsmodels.api as sm

from . import causal_tools, paired_event


_FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
_UPLOAD = "请上传包含 date、SP500 两列的美国交易日收盘表，配合本地行情计算。"
_DATES = {"date", "observation_date", "日期"}


def _download(start, end):
    """Only dates and the public series ID go to FRED. Never send the user's question."""
    try:
        params = {"id": "SP500", "cosd": start, "coed": end}
        deadline = monotonic() + 24
        with requests.get(
            _FRED,
            params=params,
            auth=lambda request: request,
            allow_redirects=False,
            stream=True,
            timeout=(5, 16),
        ) as response:
            if response.status_code != 200:
                raise requests.RequestException()
            buf = bytearray()
            for part in response.iter_content(16384):
                if monotonic() > deadline or len(buf) + len(part) > 100000:
                    raise requests.RequestException()
                buf.extend(part)
        return pd.read_csv(BytesIO(buf), usecols=["observation_date", "SP500"], dtype=str)
    except (requests.RequestException, ValueError, OSError):
        raise ValueError("未能取得 FRED 的标普500日线，已停止工具变量分析。" + _UPLOAD) from None


def _us_closes(frame, start, end):
    """Accept the original FRED schema or date/SP500. FRED uses blanks on exchange holidays."""
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(_UPLOAD)
    fields = [str(c).strip().casefold() for c in frame.columns]
    days = [k for k in fields if k in _DATES]
    if len(days) != 1 or fields.count("sp500") != 1:
        raise ValueError(_UPLOAD)
    dates = frame.iloc[:, fields.index(days[0])].astype("string").str.strip()
    dates = pd.to_datetime(dates, format="%Y-%m-%d", errors="coerce")
    if dates.isna().any():
        raise ValueError("美国收盘日需使用 YYYY-MM-DD 格式。")
    values = frame.iloc[:, fields.index("sp500")].astype("string").str.strip()
    observed = dates.between(start, end) & values.notna() & ~values.isin(["", "."])
    us_dates = pd.DatetimeIndex(dates[observed])
    close = pd.to_numeric(values[observed], errors="coerce").to_numpy(dtype=float, na_value=np.nan)
    if not len(close):
        raise ValueError(f"没有覆盖 {start} 至 {end} 的标普500日线。" + _UPLOAD)
    if us_dates.has_duplicates or (us_dates.dayofweek >= 5).any():
        raise ValueError("标普500日线存在重复日期或周末记录，请按美国交易日核对。")
    if not np.isfinite(close).all() or (close <= 0).any():
        raise ValueError("标普500收盘价必须为有限正数。")
    return pd.Series(close, index=us_dates).sort_index()


def _align(trading_days, us):
    """Accumulate all new US closes since the previous Chinese open, including holidays."""
    dates = pd.DatetimeIndex(trading_days)
    # Left insertion excludes a U.S. close stamped with the Chinese session's date.
    positions = us.index.searchsorted(dates, side="left") - 1
    if (positions < 0).any() or ((dates - us.index[positions]).days > 4).any():
        raise ValueError("标普500收盘日不足或相隔过久，无法确认每次开盘前的有效信号。" + _UPLOAD)
    chosen = us.iloc[positions]
    signals = np.diff(np.log(chosen.to_numpy())) < 0
    return signals.astype(float), chosen


def _estimate(x, y, z):
    """Joint HAC covariance via Var(X+Y), as in research/iv_equations.py."""
    if len(z) != 40 or len(x) != len(z) or len(y) != len(z) or not np.isfinite([x, y, z]).all():
        raise ValueError("工具变量分析需要完整的 40 日对齐样本。")
    ones = int(z.sum())
    if min(ones, len(z) - ones) < 2:
        raise ValueError("标普500下跌或未下跌组不足两天，无法核实第一阶段。")
    design = np.column_stack((np.ones(len(z)), z))

    def fit(outcome):
        result = sm.OLS(outcome, design).fit(
            cov_type="HAC", cov_kwds={"maxlags": 3, "use_correction": True}, use_t=False
        )
        return float(result.params[1]), float(result.cov_params()[1, 1])

    pi, vpi = fit(x)
    rho, vrho = fit(y)
    _, total = fit(x + y)
    if (
        not np.isfinite([pi, vpi, rho, vrho, total]).all()
        or vpi <= 1e-24 * max(1, float(x @ x))
        or vrho <= 1e-24 * max(1, float(y @ y))
    ):
        raise ValueError("量差或收益差缺少可估计的波动，无法可靠计算 HAC 区间。")
    cross = (total - vpi - vrho) / 2
    variance = np.array([[vpi, cross], [cross, vrho]])
    shape, roots = causal_tools._ar_set(pi, rho, variance)
    wald = pi * pi / vpi
    crit = float(norm.ppf(0.975))
    se = vpi**0.5
    reduced_se = vrho**0.5
    return dict(
        n=len(z),
        n_down=ones,
        first_stage_coef=pi,
        first_stage_se=se,
        first_stage_wald=wald,
        first_stage_p=float(2 * norm.sf(abs(pi / se))),
        first_stage_ci=[pi - crit * se, pi + crit * se],
        reduced_form=rho,
        reduced_form_se=reduced_se,
        reduced_form_ci=[rho - crit * reduced_se, rho + crit * reduced_se],
        ar_shape=shape,
        ar_roots=[float(r) for r in roots],
        weak=bool(wald < 10 or shape != "interval"),
    )


def run(plan, config):
    """Return an IV diagnostic card. A failed or weak first stage never produces a causal slope."""
    codes = plan.get("codes")
    if not isinstance(codes, (list, tuple)) or len(codes) != 2:
        raise ValueError("请按研究对象、比较基准的顺序给出两个不同证券。")
    if not plan.get("event"):
        raise ValueError("请指定事件日期，以便构建前后各 20 个交易日的量价样本。")
    if plan.get("steps", ["iv"]) != ["iv"] or plan.get("instrument", "sp500_down") != "sp500_down":
        raise ValueError("本工具仅检查开盘前的标普500下跌信号。")
    frame = config.get("frame")
    if frame is not None:
        if not isinstance(frame, pd.DataFrame) or len(frame.columns) != 2:
            raise ValueError(_UPLOAD)
        market_config = dict(provider="local", online=False, frame=None)
    else:
        if config.get("online") is not True or config.get("provider") == "local":
            raise ValueError("本地行情未含标普500，请启用自动联网行情，或" + _UPLOAD[1:])
        market_config = config
    # The additional prior close makes exactly T−60…T+19 available.
    window = paired_event.get_window(
        codes, plan["event"], market_config, end=plan.get("end"), pre=59, post=20, stage=plan.get("stage")
    )
    meta = window["meta"].copy()
    prices = window["prices"].iloc[-80:]
    volumes = window["volumes"].loc[prices.index]
    if len(prices) != 80 or prices.index[60] != meta["event"]:
        raise ValueError("需要事件前 60 日和含事件日在内的事后 20 日完整日线。")
    if not np.isfinite(volumes).all().all() or (volumes <= 0).any().any():
        raise ValueError("量差校准和估计需要两个证券完整的正成交量。")
    a, b = meta["codes"]
    gap = 100 * (np.log(volumes[a].to_numpy()) - np.log(volumes[b].to_numpy()))
    x = gap[40:] - gap[:40].mean()
    y = 100 * np.diff(np.log(prices[a].to_numpy()[-41:]) - np.log(prices[b].to_numpy()[-41:]))
    days = prices.index[-41:]
    start = (date.fromisoformat(days[0]) - timedelta(days=7)).isoformat()
    end = (date.fromisoformat(days[-1]) - timedelta(days=1)).isoformat()
    source = "上传标普500日线" if frame is not None else "FRED SP500"
    us = _us_closes(frame if frame is not None else _download(start, end), start, end)
    z, chosen = _align(days, us)
    m = _estimate(x, y, z)
    m["no_fresh_us_close"] = int(chosen.index.duplicated().sum())
    # Hash only data that were eligible for these estimates.
    serial = meta["snapshot_id"] + chosen.to_csv(float_format="%.17g")
    snapshot = sha256(serial.encode()).hexdigest()[:16]
    meta.update(
        source=meta["source"] + " · " + source,
        start=days[1],
        end=days[-1],
        count=40,
        return_count=40,
        base_date=days[0],
        calibration_start=prices.index[0],
        calibration_end=prices.index[39],
        us_first=chosen.index[0].date().isoformat(),
        us_last=chosen.index[-1].date().isoformat(),
        snapshot_id=snapshot,
    )
    params = dict(
        event=meta["event"],
        requested_event=plan["event"],
        treated=a,
        control=b,
        as_of=days[-1],
        instrument="sp500_down",
        outcome="return",
    )
    reason = "存在弱工具风险" if m["weak"] else "通过第一阶段强度初筛，工具有效性仍待论证"
    summary = (
        f"{window['names'][a]}相对{window['names'][b]}，第一阶段 Wald 统计量为 "
        f"{m['first_stage_wald']:.3f}，{reason}。尚不能确认放量导致收益变化。"
    )
    risks = list(meta.get("warnings", []))
    risks.extend(
        [
            "海外消息可能直接影响定价，独立性和排除限制需要额外证据。",
            "仅用 40 日样本。Wald 小于 10 或 AR 集合非有界区间用于提示弱工具风险。",
        ]
    )
    if frame is not None:
        risks.append("上传表按美国交易日收盘处理，需自行核实休市日与缺数。")
    note = (
        f"量差取两者对数成交量之差乘 100，再扣除 {prices.index[0]} 至 {prices.index[39]} "
        "的 40 日均值。收益差取两者日对数收益之差乘 100。"
        "两项回归均含截距，区间采用 HAC(3) 标准误。仅报告识别诊断。"
    )

    def interval(pair):
        return f"95% 区间 [{pair[0]:+.3f}, {pair[1]:+.3f}]"

    rows = [
        ["估计窗口", f"{days[1]} 至 {days[-1]}", "事前 20 日、事件起 20 日"],
        [
            "开盘前信息",
            f"{meta['us_first']} 至 {meta['us_last']}",
            source + "，逐日选取严格早于本地交易日的最近收盘价",
        ],
        [
            "标普500下跌",
            f"{m['n_down']} / 40 日",
            f"对比相邻两次本地开盘前的最新美股收盘价。无新增收盘的 {m['no_fresh_us_close']} 日归入未下跌组",
        ],
        ["第一阶段 · 对数成交量差", f"{m['first_stage_coef']:+.3f}", interval(m["first_stage_ci"])],
        ["第一阶段 Wald", f"{m['first_stage_wald']:.3f}", reason],
        ["简化式 · 日收益差", f"{m['reduced_form']:+.3f}", interval(m["reduced_form_ci"])],
        [
            "弱工具稳健的 95% 集合",
            causal_tools._ar_label(m["ar_shape"], m["ar_roots"]),
            "AR 检验反演，仍须满足工具有效性",
        ],
    ]
    card = dict(
        key="iv",
        agent="iv",
        title="工具变量 · 量价识别诊断",
        summary=summary,
        conclusion=summary,
        universe=[a, b],
        params=params,
        metrics=m,
        as_of=days[-1],
        snapshot_id=snapshot,
        risk=risks,
        columns=["步骤", "结果", "口径"],
        rows=rows,
        note=note,
    )
    design = dict(
        method="工具变量 · IV",
        reason="比较开盘前标普500累计下跌和未下跌两个组的相对量价，"
        "先检查第一阶段，再用 AR 检验评估弱工具不确定性。",
        claim="识别诊断",
        assumptions=["相关性", "独立性", "排除限制"],
    )
    steps = [
        dict(
            title="对齐量价数据",
            state="done",
            detail=f"已核对 40 日校准期及 40 日估计期，观察截至 {days[-1]}。",
        ),
        dict(
            title="构造开盘前信号",
            state="done",
            detail=source + "，对比相邻两个本地开盘前最新的美股收盘价。",
        ),
        dict(title="第一阶段及弱工具检查", state="done", detail=summary),
    ]
    return dict(
        status="complete",
        headline=summary,
        paragraphs=[note],
        cards=[card],
        meta=meta,
        design=design,
        risks=risks,
        pending=[],
        plan=steps,
    )
