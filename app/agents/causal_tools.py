"""Small, auditable estimators for user-supplied tables. No I/O or model calls.

The estimators answer distinct questions. Numerical checks cannot certify
parallel trends, continuity of potential outcomes or instrument validity.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
from scipy.stats import norm, t


_FIELDS = {
    "did": (("treated", "post", "y"), ("unit",)),
    "rd": (("running", "y"), ("cutoff", "treated")),
    "iv": (("x", "z", "y"), ()),
}
_Z = float(norm.ppf(0.975))


def _number(x):
    return "无法估计" if x is None else f"{x:.6g}"


def _numeric(value, title):
    try:
        if isinstance(value, (bool, np.bool_)):
            raise ValueError
        result = float(value)
        if math.isfinite(result):
            return result
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError(f"{title}须为有限数值。")


def _prepare(method, frame, options):
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError("请提供包含观测值的 CSV 表。")
    if frame.columns.has_duplicates:
        raise ValueError("列名重复，请为每列设置独立的名称。")
    fields, optional = _FIELDS[method]
    mapping = options.get("columns", {})
    if (
        not isinstance(mapping, dict)
        or set(mapping) - set(fields + optional)
        or not all(isinstance(v, str) and v.strip() for v in mapping.values())
    ):
        raise ValueError("请确认列名映射。此方法允许的变量有 " + "、".join(fields + optional) + "。")
    used = {}
    for field in fields + optional:
        col = mapping.get(field, field)
        if col in frame:
            used[field] = col
        elif field in fields or field in mapping:
            raise ValueError(f"找不到 {field} 对应的列，请核对 CSV 表头或列名映射。")
    if len(set(used.values())) != len(used):
        raise ValueError("请给不同的变量指定不同的数据列。")
    data = {}
    for field, col in used.items():
        values = frame[col]
        if field == "unit":
            if values.isna().any() or values.astype(str).str.strip().eq("").any():
                raise ValueError("个体编号 unit 不得为空。")
            data[field] = values.astype(str).str.strip().to_numpy()
            continue
        if values.dtype.kind in "mMc" or np.iscomplexobj(values):
            raise ValueError(f"{field} 须为实数。")
        numbers = pd.to_numeric(values, errors="coerce").to_numpy(dtype=float, na_value=np.nan)
        if not np.isfinite(numbers).all():
            raise ValueError(f"{field} 含缺失值或非有限数值，请核对原表。本次没有自动删行。")
        if field in ("treated", "post") and not np.isin(numbers, [0, 1]).all():
            raise ValueError(f"{field} 只能取 0 或 1。")
        data[field] = numbers
    return data, used


def _inference(coef, se=None, df=None):
    if coef is None or se is None or se <= 0:
        return dict(coef=coef, se=None, ci_lo=None, ci_hi=None, p=None)
    law = norm if df is None else t(df)
    delta = se * law.ppf(0.975)
    return dict(coef=coef, se=se, ci_lo=coef - delta, ci_hi=coef + delta, p=2 * law.sf(abs(coef / se)))


def _interval(metrics):
    if metrics["ci_lo"] is None:
        return "无法估计"
    return f"[{_number(metrics['ci_lo'])}, {_number(metrics['ci_hi'])}]"


def _did(d, _options):
    """Compare independent units' changes, or independent cross-section means."""
    group, post, y = d["treated"], d["post"], d["y"]
    panel = "unit" in d
    if panel:
        # Single before/after pair per unit. Unbalanced panels and staggered
        # adoption need explicit design choices, not automatic imputation.
        ids = d["unit"]
        before, after = (np.flatnonzero(post == s) for s in (0, 1))
        before = before[np.argsort(ids[before])]
        after = after[np.argsort(ids[after])]
        if not np.array_equal(ids[before], ids[after]) or len(np.unique(ids)) != len(before):
            raise ValueError("两期面板要求每个 unit 恰好有一条事前和一条事后记录，请核对重复和缺期。")
        if not np.array_equal(group[before], group[after]):
            raise ValueError("treated 表示固定组别，同一 unit 在事前、事后必须一致。")
    cells = {(g, s): y[(group == g) & (post == s)] for g in (0, 1) for s in (0, 1)}
    if min(map(len, cells.values())) < 2:
        raise ValueError("处理组和对照组在前后两期都至少需要两条观测才能计算组内方差。")
    if panel:
        delta = y[after] - y[before]
        samples = [(1, delta[group[before] == 1]), (-1, delta[group[before] == 0])]
        design = "两期配对面板，按个体变化量比较两组"
    else:
        samples = [((2 * g - 1) * (2 * s - 1), values) for (g, s), values in cells.items()]
        design = "独立重复截面，按四个组期样本计算"
    coef = sum(sign * np.mean(a) for sign, a in samples)
    components = [(np.var(a, ddof=1) / len(a), len(a) - 1) for _, a in samples]
    variance = sum(v for v, _ in components)
    df = (variance**2 / sum(v**2 / k for v, k in components)) if variance > 0 else None
    # Exact leave-one-out identity for each of the signed sample means.
    removed = np.concatenate([coef + sign * (np.mean(a) - a) / (len(a) - 1) for sign, a in samples])
    bounds = [removed.min(), removed.max()]
    m = _inference(coef, math.sqrt(variance), df)
    m.update(n=len(y), n_units=len(before) if panel else None, df=df, leave_one_out=bounds)
    rows = []
    for g, label, key in [(1, "处理组", "treated"), (0, "对照组", "control")]:
        pre, aft = (cells[g, s].mean() for s in (0, 1))
        m[key + "_pre"], m[key + "_post"] = pre, aft
        m[key + "_counts"] = [len(cells[g, 0]), len(cells[g, 1])]
        rows.append(
            [
                label + "变化",
                _number(aft - pre),
                f"事前 {_number(pre)}（{len(cells[g, 0])} 行），事后 {_number(aft)}（{len(cells[g, 1])} 行）",
            ]
        )
    rows.extend(
        [
            ["双差", _number(coef), "处理组变化减对照组变化"],
            ["标准误", _number(m["se"]), "95% 置信区间 " + _interval(m)],
            ["逐一剔除范围", f"[{_number(bounds[0])}, {_number(bounds[1])}]", "敏感性分析"],
        ]
    )
    risks = [
        "只有一个事前时期，无法检验事前趋势。因果解释还需要可信的平行趋势、无提前反应、无溢出和无差异性同期冲击。",
        "标准误假定个体相互独立。若干预按城市或行业成批实施，需在相应层级处理相关性。",
    ]
    if not panel:
        risks.append("未提供 unit，按各期独立抽样处理。如果重复观测同一个体，请提供 unit。")
    if df is None:
        risks.append("样本变化缺少可估计的随机波动，仅给出组间差异，不报告置信区间。")
    if bounds[0] < 0 < bounds[1]:
        risks.append("剔除单个样本可改变估计方向，结论对样本敏感。")
    return dict(
        title="分组双重差分 · DID",
        summary=f"处理组的前后变化减去对照组的前后变化为 {_number(coef)}，单位与结果变量一致。仅反映相对变化。",
        columns=["比较项", "估计值", "说明"],
        rows=rows,
        note=f"{design}。共 {len(y)} 行。使用 Welch 近似自由度。逐一剔除的对象为"
        + ("个体。" if panel else "单行观测。"),
        metrics=m,
        risks=risks,
        claim="descriptive",
        partial=df is None,
    )


def _rd_fit(x, y, width):
    # Local linear model with distinct slopes, triangular weights and a HC1
    # sandwich. Scale x by h for conditioning and keep only positive weights.
    inside = np.abs(x) < width
    local = x[inside] / width
    right = (local >= 0).astype(float)
    sides = [local[right == side] for side in (0, 1)]
    if any(len(v) < 4 or len(np.unique(v)) < 3 for v in sides):
        return None
    w = 1 - np.abs(local)
    X = np.column_stack((np.ones(len(local)), right, local, right * local))
    weighted = X * np.sqrt(w[:, None])
    if np.linalg.cond(weighted) > 1e8:
        return None
    left_inverse = np.linalg.pinv(weighted) * np.sqrt(w)
    b = left_inverse @ y[inside]
    resid = y[inside] - X @ b
    se = math.sqrt(len(local) / (len(local) - 4)) * np.linalg.norm(left_inverse[1] * resid)
    if np.linalg.norm(resid) <= 1e-12 * np.linalg.norm(y[inside]):
        se = None
    m = _inference(b[1], se)
    m.update(
        n=len(local),
        n_left=len(sides[0]),
        n_right=len(sides[1]),
        left_limit=b[0],
        right_limit=b[0] + b[1],
        bandwidth=width,
    )
    return m


def _rd(d, options):
    if "cutoff" in d and len(np.unique(d["cutoff"])) != 1:
        raise ValueError("cutoff 必须是同一个事先确定的资格阈值。")
    if "cutoff" in options:
        cutoff = _numeric(options["cutoff"], "阈值")
        if "cutoff" in d and cutoff != d["cutoff"][0]:
            raise ValueError("输入阈值与 CSV 中的 cutoff 不一致，请先核对。")
    elif "cutoff" in d:
        cutoff = d["cutoff"][0]
    else:
        raise ValueError("需要制度规定的阈值，请提供 cutoff 参数或同名常数列。")
    x, y = d["running"] - cutoff, d["y"]
    if not (np.any(x < 0) and np.any(x >= 0)):
        raise ValueError("阈值两侧都必须有样本。")
    if "treated" in d and not np.array_equal(d["treated"], x >= 0):
        raise ValueError(
            "实际处理与评分达到阈值的规则不一致。请核对方向或使用模糊断点设计，当前不能按清晰断点估计。"
        )
    # A transparent, outcome-independent illustrative rule, not an MSE optimum.
    specified = "bandwidth" in options
    width = _numeric(options["bandwidth"], "带宽") if specified else 0.6 * min(-x.min(), x.max())
    if width <= 0:
        raise ValueError("带宽必须大于零。")
    primary = _rd_fit(x, y, width)
    if primary is None:
        raise ValueError(
            "阈值两侧带宽内各需至少 4 条观测和 3 个不同评分，且设计矩阵应可稳定估计。请复核带宽。"
        )
    risks = [
        "仅描述阈值附近的结果跳跃。需要另查是否可精准操纵评分、潜在结果是否连续、是否有其他规则同时生效。",
        "区间基于独立观测的 HC1 近似，未作局部多项式偏差校正。时间分界请改用时间断点。",
    ]
    if "treated" not in d:
        risks.append("未提供 treated，无法核对实际处理是否随资格同步变化。仅解释为跨越资格线时的差异。")
    if primary["se"] is None:
        risks.append("带宽内近乎完全拟合，无法可靠估计标准误和置信区间。")
    rows = []
    checks = []
    for label, scale in [("主规格", 1), ("较窄", 0.75), ("较宽", 1.25)]:
        fit = primary if scale == 1 else _rd_fit(x, y, scale * width)
        if fit is None:
            rows.append([label, _number(scale * width), "样本不足", "—", "—", "—"])
            continue
        if scale != 1:
            checks.append(fit)
        rows.append(
            [
                label,
                _number(fit["bandwidth"]),
                f"{fit['n_left']} / {fit['n_right']}",
                _number(fit["coef"]),
                _number(fit["se"]),
                _interval(fit),
            ]
        )
    if any(x["coef"] * primary["coef"] < 0 for x in checks):
        risks.append("备选带宽下估计方向改变，应谨慎解释。")
    primary.update(cutoff=cutoff, n_total=len(y), sensitivity=checks, assignment_checked="treated" in d)
    rule = "用户指定带宽" if specified else "默认带宽为两侧较短覆盖距离的 60%，仅供探索"
    return dict(
        title="阈值断点 · RDD",
        summary=f"在评分 {_number(cutoff)} 处，结果变量的局部跳跃估计为 {_number(primary['coef'])}，按右侧减左侧计算。",
        columns=["规格", "带宽", "左 / 右样本", "跳跃", "标准误", "95% 区间"],
        rows=rows,
        note=f"评分达到阈值即取得资格。使用三角核、两侧局部线性拟合。{rule}。"
        f"主规格使用 {primary['n']} / {len(y)} 行。备选带宽为主规格的 75% 和 125%。",
        metrics=primary,
        risks=risks,
        claim="descriptive",
        partial=primary["se"] is None,
    )


def _ar_set(pi, rho, variance):
    """Invert the HC1 Wald test for z in y - beta*x ~ 1 + z."""
    critical = _Z**2
    a = pi**2 - critical * variance[0, 0]
    b = -2 * (rho * pi - critical * variance[0, 1])
    c = rho**2 - critical * variance[1, 1]
    if abs(a) <= 1e-13 * (pi**2 + critical * variance[0, 0]):
        if b == 0:
            return ("all_real", []) if c <= 0 else ("empty", [])
        return ("below" if b > 0 else "above", [-c / b])
    discriminant = b * b - 4 * a * c
    if a < 0 and discriminant <= 0:
        return "all_real", []
    if discriminant < 0:
        return "empty", []
    q = -0.5 * (b + math.copysign(math.sqrt(discriminant), b))
    roots = sorted([q / a, c / q]) if q != 0 else [0.0, 0.0]
    return "interval" if a > 0 else "outside_interval", roots


def _ar_label(shape, roots):
    if shape == "all_real":
        return "覆盖整个实数轴"
    if shape == "empty":
        return "空集，需检查模型"
    lo, hi = _number(roots[0]), _number(roots[-1])
    return {
        "below": f"≤ {lo}",
        "above": f"≥ {lo}",
        "interval": f"[{lo}, {hi}]",
        "outside_interval": f"≤ {lo} 或 ≥ {hi}",
    }[shape]


def _iv(d, _options):
    # One endogenous regressor, one excluded instrument, an intercept.
    # HC1 is built from structural residuals, not the naive second-stage OLS.
    n = len(d["y"])
    if n < 5:
        raise ValueError("本工具要求至少 5 行完整的工具变量观测，实际推断还需要足够的独立样本。")
    x, z, y = (d[k] - d[k].mean() for k in ("x", "z", "y"))
    if any(not np.ptp(a) for a in (x, z, y)):
        raise ValueError("x、z 和 y 都应有变化，常数列无法支持此项分析。")
    projector = z / (z @ z)
    pi, rho = projector @ x, projector @ y
    first_error = x - pi * z
    if np.linalg.norm(first_error) <= 1e-12 * np.linalg.norm(x):
        raise ValueError("z 完全预测 x，请核对是否重复输入同一变量。无法使用常规第一阶段诊断。")
    scores = np.stack((first_error, y - rho * z)) * projector
    vcov = (n / (n - 2)) * (scores @ scores.T)
    if vcov[0, 0] <= 0:
        raise ValueError("第一阶段方差退化，无法核验工具强度。")
    wald = pi**2 / vcov[0, 0]
    shape, roots = _ar_set(pi, rho, vcov)
    weak = bool(wald < 10 or shape != "interval")
    ar = _ar_label(shape, roots)
    risks = [
        "第一阶段只检验相关性。工具独立性和排除限制须有制度证据，无法仅凭样本确认。解释局部平均处理效应还需单调性等假设。",
        "仅适用于独立观测、截距、单工具与单内生变量的线性模型，不包含控制变量。聚类或时间序列数据需要另行处理相关性。",
    ]
    rows = [
        ["第一阶段", _number(pi), "x 对 z 的斜率"],
        ["第一阶段 Wald", _number(wald), "HC1，单个排除工具"],
        ["简化式", _number(rho), "y 对 z 的斜率"],
        ["AR 型 95% 置信集合", ar, "异方差稳健，渐近近似"],
    ]
    if weak:
        m = _inference(None)
        summary = f"当前证据不足以可靠估计 x 对 y 的效应。第一阶段 Wald 为 {_number(wald)}，弱工具稳健置信集合{ar}。"
        risks.append("触发弱工具警示，已停止报告常规 2SLS 点估计及置信区间。不能据此判定效应为零。")
    else:
        coef = rho / pi
        residual = y - coef * x
        se = math.sqrt(n / (n - 2)) * np.linalg.norm(projector * residual) / abs(pi)
        if np.linalg.norm(residual) <= 1e-12 * np.linalg.norm(y):
            raise ValueError("结构方程接近完全拟合，无法给出可靠的推断。")
        m = _inference(coef, se)
        rows += [
            ["2SLS 斜率", _number(coef), "y 单位 / x 单位"],
            ["结构方程标准误", _number(se), "HC1"],
            ["常规 95% 区间", _interval(m), "正态近似"],
        ]
        summary = (
            f"2SLS 斜率为 {_number(coef)}。只有在工具有效等识别假设成立时，才可进一步解释为因果效应。"
        )
    m.update(
        n=n,
        first_stage=pi,
        first_stage_se=math.sqrt(vcov[0, 0]),
        wald=wald,
        reduced_form=rho,
        weak=weak,
        ar_shape=shape,
        ar_roots=roots,
    )
    return dict(
        title="工具变量 · IV",
        summary=summary,
        columns=["项目", "估计值", "口径"],
        rows=rows,
        note=f"使用 {n} 行数据。第一阶段 Wald 小于 10 或 AR 型集合非有界区间时暂停点估计。此阈值仅用作提醒，超过阈值也不能保证工具有效。",
        metrics=m,
        risks=risks,
        claim="insufficient" if weak else "conditional",
        partial=weak,
    )


def analyze(method: str, frame: pd.DataFrame, options: dict | None = None) -> dict:
    """Return a JSON-safe card or a Chinese clarification; never mutate the source."""
    if not isinstance(method, str) or method not in _FIELDS:
        raise ValueError("上传表可选 did、rd 或 iv。")
    if options is None:
        options = {}
    allowed = {"columns", "cutoff", "bandwidth"} if method == "rd" else {"columns"}
    if not isinstance(options, dict) or set(options) - allowed:
        raise ValueError("存在本方法不支持的参数，请核对列名映射和研究设置。")
    data, mapping = _prepare(method, frame, options)
    try:
        with np.errstate(divide="raise", invalid="raise", over="raise"):
            result = {"did": _did, "rd": _rd, "iv": _iv}[method](data, options)
        result["metrics"]["column_map"] = mapping
        # Ensure strict JSON even when numpy supplied platform-specific scalars.
        return json.loads(json.dumps(result, allow_nan=False, default=lambda v: v.item()))
    except (ArithmeticError, np.linalg.LinAlgError):
        raise ValueError("样本数值范围或矩阵条件异常，请检查变量、重复观测和计量单位。") from None
