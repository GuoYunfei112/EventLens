"""Explain verified tool cards. Keep live estimates separate from archived checks."""

from datetime import date
import math
import re

from . import team_research as team


_INVALID = (ValueError, TypeError, KeyError, IndexError, ArithmeticError, AttributeError, OSError)
_UNITS = {"volume": "对数成交量点", "return": "日对数百分点"}
_NAMES = {"399006": "创业板指", "000300": "沪深300", "000001": "上证综指"}


def _day(value):
    day = date.fromisoformat(value).isoformat()
    if day != value:
        raise ValueError("日期须为交易日")
    return day


def _name(code):
    if not re.fullmatch(r"(?:sh|sz|bj)?[0-9]{6}", code, re.I):
        raise ValueError("证券代码无效")
    return _NAMES.get(code, code)


def _number(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError("指标缺失")
    return value


def _interval(m):
    if m.get("ci_lo") is None or m.get("ci_hi") is None:
        return "区间无法可靠估计"
    lo, hi = _number(m["ci_lo"]), _number(m["ci_hi"])
    return f"95% 区间 [{lo:+.2f}, {hi:+.2f}]" + ("，包含零" if lo <= 0 <= hi else "，未包含零")


def _trend(p):
    if p is None:
        return "事前组差检验无法可靠估计，平行趋势待核实。"
    return f"事前 4 周的组间差联合检验 p {team.prob(_number(p))}。" + (
        "事前差异已显著变化，平行趋势存疑。" if p < 0.05 else "未检出显著差异，仍无法证明平行趋势。"
    )


def _did(m, unit, first, second):
    a, b = (_number(m[side + "_post"]) - _number(m[side + "_pre"]) for side in ("treated", "control"))
    d = _number(m["coef"])
    text = f"{first}变化 {a:+.2f}，{second}变化 {b:+.2f}。前者减后者得 {d:+.2f} {unit}，{_interval(m)}。"
    if unit == _UNITS["volume"]:
        text += "两者均放量。" if min(a, b) > 0 else ""
        text += "双差衡量相对放量幅度，不能直接读成成交量涨跌百分比。"
    return text


def _iv(m, market):
    coef, wald = ("first_stage_coef", "first_stage_wald") if market else ("first_stage", "wald")
    n = int(_number(m["n"]))
    text = (
        f"{n} 个观测，第一阶段系数 {_number(m[coef]):+.3f}，Wald 统计量 {_number(m[wald]):.3f}。"
        f"简化式系数 {_number(m['reduced_form']):+.3f}。"
    )
    if m["weak"]:
        text += "存在弱工具风险，暂不解释结构斜率。"
    elif m.get("coef") is not None:
        text += f"2SLS 斜率 {_number(m['coef']):+.3f}，{_interval(m)}。"
    text += {
        "all_real": "弱工具稳健的 AR 集合覆盖整条实数轴。",
        "outside_interval": "弱工具稳健的 AR 集合为两段无界区间。",
        "interval": "弱工具稳健的 AR 集合有界。",
    }.get(m.get("ar_shape"), "")
    text += "仍需论证工具独立性与排除限制。"
    if market:
        text += "海外消息也能直接影响定价。"
    return text


def _uploaded(key, m):
    """Column names and input values stay private. Only report selected statistics."""
    if key == "did":
        design = (
            f"按 {int(_number(m['n_units']))} 个个体配对" if m.get("n_units") else "按独立重复截面分组"
        )
        low, high = map(_number, m["leave_one_out"])
        return [
            [
                "上传样本 · DID",
                f"检查组别和时期编码、核对四组均值，{design}。"
                + _did(m, "个原始单位", "处理组", "对照组"),
            ],
            [
                "敏感性",
                f"按组内方差做 Welch 推断。逐一剔除后双差范围 [{low:+.3f}, {high:+.3f}]。"
                "仅有一个事前时期，无法检验平行趋势。",
            ],
        ]
    if key == "rd":
        widths = "、".join(
            f"带宽 {_number(r['bandwidth']):.3g} 时 {_number(r['coef']):+.3f}"
            for r in m["sensitivity"]
            if r and r.get("coef") is not None
        )
        return [
            [
                "上传样本 · 评分断点",
                f"围绕阈值 {_number(m['cutoff']):.4g}，左右各 {int(_number(m['n_left']))}、"
                f"{int(_number(m['n_right']))} 条。三角核局部线性跳跃 {_number(m['coef']):+.3f}，"
                f"按 HC1 推断，{_interval(m)}。",
            ],
            [
                "带宽检查",
                (widths + "。" if widths else "替代带宽的样本不足。")
                + "需核实评分能否操纵，以及阈值旁是否有其他规则生效。",
            ],
        ]
    if key == "iv":
        return [["上传样本 · IV", "核对结果、内生变量与工具的有限值，使用 HC1 标准误。" + _iv(m, False)]]
    return []


def _market(key, card, cutoff):
    p, m, codes = card["params"], card["metrics"], card["universe"]
    day, end = _day(p["event"]), _day(card["as_of"])
    if not day <= end <= cutoff:
        return []
    label = f"{day} 至 {end}（含事件日）"
    if p.get("requested_event") and p["requested_event"] != day:
        label += f"，由 {_day(p['requested_event'])} 顺延"
    if key == "rdit":
        target = _name(codes[0])
    else:
        a, b = map(_name, codes)
        target = f"{a}相对{b}"
    if key == "iv":
        if p.get("instrument") != "sp500_down":
            return []
        return [
            [
                "本次 IV · " + target,
                f"事后观察期 {label}。仅用开盘前已公布的标普500下跌信号。"
                "用事件前第 60 至第 21 日校准对数成交量差，第一阶段考察量差，简化式考察日收益差，使用 HAC(3) 标准误。",
            ],
            ["识别检查", _iv(m, True)],
        ]
    unit = _UNITS[p["outcome"]]
    if key == "placebo":
        n, ge = int(_number(m["n"])), int(_number(m["n_ge"]))
        return [
            [
                "本次历史安慰剂",
                f"{target}，事件日 {day}。在事前滑动窗口中，"
                f"{ge} / {n} 个伪事件的绝对双差至少与本次一样大。窗口重叠，频数只作历史参照。",
            ]
        ]
    transform = (
        "以事件前第 60 至第 21 个交易日的 40 日平均对数成交量为基准，偏离量乘 100。"
        if p["outcome"] == "volume"
        else "用相邻收盘价之比取自然对数再乘 100。"
    )
    rows = [["本次数据处理", f"{target}，事后观察期 {label}。按交易日对齐并检查正值。" + transform]]
    if key == "did":
        post = int(_number(p["post"]))
        rows += [
            ["双重差分 · DID", f"事前 20 日对比事件起 {post} 日。" + _did(m, unit, a, b)],
            [
                "事前趋势",
                "每日组间差回归采用 HAC(3) 标准误。"
                + _trend(m["pretrend_p"])
                + "共同冲击的影响若不相等，双差仍含混杂因素。",
            ],
        ]
    elif key == "rdit":
        h = int(_number(p["bandwidth"]))
        rows += [
            [
                "时间断点 · RDiT",
                f"分界设在前一交易日与事件日之间。两侧各 {h} 日，"
                f"三角核加权拟合两条局部直线，采用 HAC(3) 标准误。"
                f"右减左跳跃 {_number(m['coef']):+.2f} {unit}，{_interval(m)}。"
                "同期消息也可能造成跳跃。",
            ]
        ]
    return rows


def _original_check(key, card, cutoff):
    """Compare only a matching local specification whose observations have closed."""
    p = card["params"]
    day, outcome = p["event"], "log_" + p["outcome"]
    if day not in team.EVENTS or card.get("agent") != key or "requested_event" in p:
        return [], []
    codes = ["399006", "000300"] if key == "did" else ["000300"]
    if card["universe"] != codes:
        return [], []

    def same(row):
        return math.isclose(float(row["coef"]), card["metrics"]["coef"], abs_tol=1e-6)

    def visible(row):
        return _day(row["end_date"]) <= cutoff

    rows, files = [], []
    if key == "did":

        def window(pre, post):
            if (pre, post) == (20, 5):
                return dict(
                    team.find("means", day, outcome=outcome),
                    end_date=team.find("replay", day, stage_k=4)["date"],
                )
            return team.find(
                "alt",
                day,
                outcome=outcome,
                series="399006",
                control="000300",
                spec="window_or_lag",
                pre=pre,
                post=post,
                lag=3,
            )

        match = window(20, p["post"])
        if not visible(match) or match["end_date"] != card["as_of"] or not same(match):
            return [], []
        checks = []
        for pre, post in ((40, 5), (20, 5), (20, 10)):
            if (pre, post) == (20, p["post"]):
                continue
            entry = window(pre, post)
            if visible(entry):
                checks.append(f"事前 {pre} 日、事后 {post} 日为 {float(entry['coef']):+.2f}")
        if checks:
            rows.append(["原表 · 双差窗口", "。".join(checks) + "，单位同上。"])
        alt = team.find(
            "alt",
            day,
            outcome=outcome,
            series="399006",
            control="000001",
            spec="other_indices",
            pre=20,
            post=5,
        )
        if visible(alt):
            rows.append(
                [
                    "原表 · 更换对照",
                    f"事前 20 日、事后 5 日改用上证综指，双差 {float(alt['coef']):+.2f}，"
                    + _interval({k: float(alt[k]) for k in ("ci_lo", "ci_hi")})
                    + "。",
                ]
            )
        files.extend(["alt", "means", "replay"])
        method, stage, main = "DID", 4, p["post"] == 5
    else:

        def spec(name):
            return team.find("omit", day, outcome=outcome, spec=name)

        match = spec({10: "band10", 15: "main", 20: "band20"}[p["bandwidth"]])
        if not visible(match) or match["end_date"] != card["as_of"] or not same(match):
            return [], []
        checks = []
        for name, label in (
            ("band10", "两侧各 10 日"),
            ("main", "两侧各 15 日"),
            ("band20", "两侧各 20 日"),
            ("donut", "15 日带宽剔除边界两日"),
        ):
            entry = spec(name)
            if name != match["spec"] and visible(entry):
                checks.append(f"{label}为 {float(entry['coef']):+.2f}")
        if checks:
            rows.append(["原表 · 断点敏感性", "。".join(checks) + "，单位同上。"])
            files.append("omit")
        method, stage, main = "RDiT", 14, p["bandwidth"] == 15
    # The Holm family spans both outcomes for *all three* events.
    if main and max(_day(team.find("replay", d, stage_k=stage)["date"]) for d in team.EVENTS) <= cutoff:
        primary = team.find("primary", day, outcome=outcome, method=method)
        if same(primary):
            rows.append(
                [
                    "原表 · 多重检验",
                    f"{method} 在三次事件、两项指标的 6 个主检验中，"
                    f"本项 Holm 校正后 p {team.prob(float(primary['p_holm']))}。",
                ]
            )
            files.extend(["primary", "replay"])
    return rows, ["results/" + team.SOURCES[f] for f in files]


def _paper(reference):
    topic, outcome = reference["topic"], reference["outcome"]
    unit = _UNITS[outcome]
    roles = team.TOPICS[topic][1]
    rows, sources = [], []
    for day in reference["days"]:
        result = team.case(day, outcome)
        for role in roles:
            if role not in ("did", "rdit", "baseline", "placebo"):
                continue
            entry = result[role]
            m = entry["metrics"]
            if role == "did":
                text = f"双差 {m['coef']:+.2f} {unit}，{_interval(m)}。" + _trend(m["pretrend_p"])
            elif role == "rdit":
                text = f"沪深300跳跃 {m['coef']:+.2f} {unit}，剔除边界两日后为 {m['omit_pair']:+.2f}。"
            elif role == "baseline":
                text = f"第一阶段 Wald = {m['wald']:.3f}。" + entry["detail"] + "弱工具风险限制因果解释。"
            else:
                text = (
                    f"双差与断点各对 6 项主检验作 Holm 校正，p 分别为 {m['p_holm']:.3g}、"
                    f"{m['rdit_holm']:.3g}。全样本 {m['pseudo_ge']} / {m['pseudo_total']} 个"
                    "伪断点的绝对跳跃不小于实际值，频数仅供参考。"
                )
            rows.append([f"原表 · {team.EVENTS[day]} · {entry['title']}", text])
            sources.extend(entry["sources"])
    return rows, sources


def build(report):
    """Return a renderable table without changing verified cards or their status."""
    rows, sources = [], []
    meta = report.get("meta") or {}
    for card in report.get("cards", []):
        try:
            key = re.sub(r"_\d+$", "", card["key"])
            if key not in ("did", "rdit", "placebo", "iv", "rd", "paper"):
                continue
            bounds = [
                meta.get("end"),
                meta.get("as_of"),
                report.get("as_of"),
                report.get("end"),
                (card.get("params") or {}).get("as_of"),
            ]
            limits = [_day(x) for x in bounds if x]
            if key == "paper":
                if limits or card.get("as_of"):
                    continue
                extra, files = _paper(card["reference"])
                rows.extend(extra)
                sources.extend(files)
            elif "column_map" in card["metrics"]:
                rows.extend(_uploaded(key, card["metrics"]))
            elif key != "rd":
                cutoff = min(limits) if limits else _day(card["as_of"])
                actual = _market(key, card, cutoff)
                rows.extend(actual)
                if actual and key in ("did", "rdit"):
                    extra, files = _original_check(key, card, min(cutoff, card["as_of"]))
                    rows.extend(extra)
                    sources.extend(files)
        except _INVALID:
            # Missing archived checks must never suppress a valid calculation.
            continue
    if not rows:
        return None
    return dict(
        title="项目方法与诊断",
        summary="按小组研究口径，核对数据处理、估计方法与识别条件。",
        columns=["环节", "本次依据与解释"],
        rows=rows,
        note=("标注「原表」的项目来自小组事后复核，单独列示。" if sources else "")
        + "统计差异本身无法确认事件的因果效应。",
        sources=sorted(set(sources)),
    )
