"""Read the team's fixed report estimates separately from live, as-of calculations."""

import csv
from datetime import date
from functools import lru_cache
import re

from .data_agent import ROOT

EVENTS = {"2020-02-03": "春节复市", "2022-03-16": "金融委会议", "2024-09-24": "九二四"}
DATES_BY_NAME = (
    ("春节|复市|疫情", "2020-02-03"),
    ("金融委|三一六", "2022-03-16"),
    ("九二四|924政策|9·24", "2024-09-24"),
)
TOPICS = {
    "compare": ("方法比较", ("did", "rdit")),
    "did": ("双重差分", ("did",)),
    "rdit": ("时间断点", ("rdit",)),
    "iv": ("工具变量", ("baseline",)),
    "check": ("稳健性", ("placebo",)),
    "event": ("收盘回放", ("radar", "forecast")),
    "overview": (
        "研究全貌",
        ("radar", "did", "rdit", "baseline", "placebo", "forecast"),
    ),
}
# General methods are safe to use at any observation date. No future estimates live here.
METHODS = {
    "radar": (
        "event",
        "事件评估",
        "把当日绝对涨跌幅和成交量分别放进含当日的 121 个交易日排名。先看价格，再判断是否还要复核成交。",
        "触发只是提醒复核。历史上能筛出异常日，不代表事前能预测它。",
    ),
    "baseline": (
        "iv",
        "量价传导 · IV",
        "用开盘前已经知道的标普 500 下跌信号，检验它能否推动创业板相对大盘的成交活跃度，再看相对收益是否改变。",
        "同一天量价会互相影响。海外消息还可能直接改变估值，不能只凭时间先后认定因果。",
    ),
    "did": (
        "did",
        "双重差分 · DID",
        "先算两组各自的事后均值减事前均值，再用比较指数的变化减主指数的变化。原报告用事前 20 日和含事件日的 5 日。",
        "两组都受到冲击。识别相对效应需要没有提前反应，且没有事件时组差本会保持稳定。",
    ),
    "rdit": (
        "rdit",
        "时间断点 · RDiT",
        "把分界放在事件前最后一次收盘和事件日收盘之间。两侧各拟合一条局部趋势线，靠近分界的样本权重更大，比较分界处的高度。",
        "单指数跳跃和风格差是不同问题。假期、提前交易及同期消息都会削弱因果解释。",
    ),
    "placebo": (
        "check",
        "稳健性与诊断",
        "先看事前趋势，再换对照指数、调整带宽或剔除分界旁两天。报告的时间断点伪日期检验与工作台滚动双差安慰剂分开计算。",
        "换设定后同向可以增强描述性证据，不能消除所有混杂。多项检验需要考虑同时误报的风险。",
    ),
    "forecast": (
        "event",
        "时点验证",
        "沿用小组逐次收盘回放的原则。先冻结可见行情，再用过去已知结果滚动检验。预测的五日从次日算起，事件窗从事件日算起。",
        "方向预测是网站扩展。原报告的事后估计不进入预测特征，不能把事件解释当成事前胜率。",
    ),
}
SOURCES = {
    "primary": "method_comparison/primary_tests.csv",
    "gap": "method_comparison/gap_estimands.csv",
    "first": "context/iv_equations.csv",
    "weak": "context/iv_weak_robust.csv",
    "screen": "event_monitor/screening.csv",
    "replay": "event_monitor/replay.csv",
    "prior": "pretrends.csv",
    "alt": "sensitivity.csv",
    "omit": "method_checks/rdit_checks.csv",
    "pseudo": "method_checks/rdit_placebo_summary.csv",
    "means": "main.csv",
}
NOTES = {
    "2020-02-03": "春节休市期间信息累积。复市当天急跌，随后出现修复，事前两组走势已经有差异。",
    "2022-03-16": "沪深300在会议前后明显反弹，但相对收益的证据较弱。共同上涨和风格分化是两个问题。",
    "2024-09-24": "两个指数均放量，沪深300相对自身常态的增幅更大。窗口还包含 9 月 26 日的消息，难以单独归因。",
}


@lru_cache(maxsize=None)
def rows(key):
    with (ROOT / "results" / SOURCES[key]).open(encoding="utf-8-sig") as f:
        return tuple(csv.DictReader(f))


def find(table, day, **terms):
    matches = [
        r
        for r in rows(table)
        if r["event"] == day and all(r[k] == str(v) for k, v in terms.items())
    ]
    if len(matches) != 1:
        raise ValueError("原研究表缺少唯一匹配行，请检查完整数据包。")
    return matches[0]


def number(row, *keys):
    return tuple(float(row[k]) for k in keys)


def prob(x):
    return "< 0.001" if x < 0.001 else f"= {x:.3f}"


def entry(title, summary, metrics, values, detail, risk, until, files):
    return dict(
        title=title,
        summary=summary,
        metrics=metrics,
        values=values,
        detail=detail,
        risk=risk,
        until=until,
        sources=["results/" + SOURCES[k] for k in files.split()],
    )


@lru_cache(maxsize=6)
def case(day, outcome):
    if day not in EVENTS or outcome not in ("volume", "return"):
        raise ValueError("小组原报告仅覆盖三次事件的收益与成交量。")
    target = "log_" + outcome
    unit = "对数成交量点" if outcome == "volume" else "日对数百分点"
    indicator = "成交量" if outcome == "volume" else "收益"
    get = lambda table, **kwargs: find(table, day, outcome=target, **kwargs)
    did, rd = [get("primary", method=m) for m in ("DID", "RDiT")]
    gap = get("gap")
    m = get("means")
    td, tc = [
        float(m[k + "_post"]) - float(m[k + "_pre"]) for k in ("treated", "control")
    ]
    d, dl, dh, dp = number(did, "coef", "ci_lo", "ci_hi", "p_holm")
    r, rl, rh, rp = number(rd, "coef", "ci_lo", "ci_hi", "p_holm")
    g = float(gap["coef_rd"])
    prior = float(get("prior", week=-4)["joint_p"])
    trend = (
        "事前组差已经发生变化，平行趋势存疑。"
        if prior < 0.05
        else "事前差异未达显著，短样本仍不能证明平行趋势成立。"
    )
    t0, t5, t15 = [find("replay", day, stage_k=k) for k in (0, 4, 14)]
    screen = find("screen", day, cutoff_rank=6)
    end5, end15 = t5["date"], t15["date"]
    alt = get(
        "alt", series="399006", control="000001", spec="other_indices", pre=20, post=5
    )
    a, al, ah = number(alt, "coef", "ci_lo", "ci_hi")
    pl = get("pseudo")
    donut = get("omit", spec="donut")
    z, zl, zh = number(donut, "coef", "ci_lo", "ci_hi")
    iv, rf = [
        find(
            "first",
            day,
            instrument="us_down",
            window="local_40",
            spec="unadjusted",
            stage=k,
        )
        for k in ("first_stage", "reduced_form")
    ]
    phi, w, p, lo, hi = number(iv, "coef", "wald", "p", "ci_lo", "ci_hi")
    rho = float(rf["coef"])
    weak = find("weak", day)
    ar = (
        "覆盖整个实数轴"
        if weak["shape"] == "all_real"
        else f"为小于等于 {float(weak['root1']):.4f} 或大于等于 {float(weak['root2']):.4f} 的两段无界区间"
    )
    price, volume = number(t0, "event_return_pct", "event_volume_multiple")
    flag = (
        "同时触发价格和成交核查"
        if screen["extra_execution_review_today"] == "True"
        else "只触发价格核查"
    )
    check = (
        f"以创业板减上证综指复算，双差为 {a:+.2f}，95% 区间 [{al:+.2f}, {ah:+.2f}]"
        + ("，包含零。" if al <= 0 <= ah else "，未跨零。")
    )
    return {
        "radar": entry(
            "事件评估",
            f"沪深300当日涨跌 {price:+.2f}%，{flag}。",
            dict(
                return_pct=price,
                volume_multiple=volume,
                price_rank=int(screen["price_rank"]),
                volume_rank=int(screen["volume_rank"]),
            ),
            [
                ["当日涨跌", f"{price:+.2f}%"],
                ["成交量倍数", f"{volume:.2f} 倍"],
                ["双重门槛", "前 6 名"],
            ],
            f"含当日共 121 个交易日，绝对涨跌幅排第 {screen['price_rank']}，成交量排第 {screen['volume_rank']}。此前 250 个交易日中共 {screen['price_review_days']} 天触发价格核查。",
            METHODS["radar"][3],
            day,
            "screen replay",
        ),
        "forecast": entry(
            "逐日回放",
            f"事件日能做筛查。到 {end5} 才有完整五日双差，{end15} 才能计算主规格断点。",
            dict(days_did=5, days_rdit=15),
            [["事件日", day], ["第 5 日", end5], ["第 15 日", end15]],
            METHODS["forecast"][2],
            METHODS["forecast"][3],
            end15,
            "replay",
        ),
        "did": entry(
            "双重差分",
            f"创业板指减沪深300的{indicator}双差为 {d:+.2f} 个{unit}。"
            + (
                "两边都放量，负号表示创业板放量幅度较小。"
                if min(td, tc) > 0 and d < 0 and outcome == "volume"
                else ""
            ),
            dict(
                coef=d,
                ci_lo=dl,
                ci_hi=dh,
                treated_change=td,
                control_change=tc,
                pretrend_p=prior,
                p_holm=dp,
            ),
            [
                ["创业板变化", f"{td:+.2f}"],
                ["沪深300变化", f"{tc:+.2f}"],
                ["双差", f"{d:+.2f}"],
            ],
            f"比较事前 20 日与事件起 5 日。95% 区间 [{dl:+.2f}, {dh:+.2f}]。事前组差联合检验 p {prob(prior)}。"
            + trend,
            METHODS["did"][3],
            end5,
            "means prior primary",
        ),
        "rdit": entry(
            "时间断点",
            f"沪深300自身的{indicator}断点为 {r:+.2f} 个{unit}。将结果改为创业板减沪深300，组差断点为 {g:+.2f}。",
            dict(coef=r, ci_lo=rl, ci_hi=rh, gap_coef=g, p_holm=rp, omit_pair=z),
            [
                ["沪深300断点", f"{r:+.2f}"],
                ["组差断点", f"{g:+.2f}"],
                ["剔除边界两天", f"{z:+.2f}"],
            ],
            f"分界两侧各 15 日加权拟合。单指数断点的 95% 区间为 [{rl:+.2f}, {rh:+.2f}]。去掉分界最近两天后为 [{zl:+.2f}, {zh:+.2f}]。",
            METHODS["rdit"][3],
            end15,
            "primary gap omit",
        ),
        "baseline": entry(
            "工具变量",
            f"开盘前的标普500下跌信号对相对成交量的第一阶段 Wald 值为 {w:.3f}，证据弱，无法据此识别量对价的因果效应。",
            dict(first_stage=phi, wald=w, p=p, reduced_form=rho, n=int(iv["n"])),
            [
                ["第一阶段", f"{phi:+.3f}"],
                ["Wald 统计量", f"{w:.3f}"],
                ["简化式", f"{rho:+.3f}"],
            ],
            f"{iv['start']} 至 {iv['end']} 共 40 个交易日。第一阶段看成交量差，95% 区间 [{lo:+.3f}, {hi:+.3f}]，p {prob(p)}。简化式看日收益差。弱工具稳健的 95% 集合{ar}。",
            "工具需要相关性、独立性和排除限制。海外消息也能直接改变估值，不能用简化式除以接近零的第一阶段来报告可靠因果斜率。",
            iv["end"],
            "first weak",
        ),
        "placebo": entry(
            "稳健性检验",
            check,
            dict(
                p_holm=dp,
                rdit_holm=rp,
                other_did=a,
                other_lo=al,
                other_hi=ah,
                pseudo_total=int(pl["n_pseudo"]),
                pseudo_ge=int(pl["n_abs_ge"]),
            ),
            [
                ["双差校正 p", prob(dp)],
                ["断点校正 p", prob(rp)],
                ["伪断点达到本次", pl["n_abs_ge"] + " / " + pl["n_pseudo"]],
            ],
            f"收益和成交量跨三次事件，每种方法各对六项主检验做 Holm 校正。双差校正后{'仍通过' if dp < 0.05 else '未通过'} 5% 检验。单指数断点另有 {pl['n_pseudo']} 个伪日期，其中 {pl['n_abs_ge']} 次绝对跳跃至少与本次一样大。",
            "伪断点次数不能当作显著性概率。这里的时间断点诊断与工作台的历史双差安慰剂检验口径不同。",
            end15,
            "primary alt pseudo",
        ),
    }


@lru_cache(maxsize=1)
def book():
    return dict(
        events=EVENTS,
        notes=NOTES,
        topics=TOPICS,
        methods=METHODS,
        cases={day: {y: case(day, y) for y in ("return", "volume")} for day in EVENTS},
    )


def lookup(question, base):
    """Only explicit report or specialist questions can read post-event report data."""
    if not isinstance(question, str) or not 0 < len(question) <= 200:
        return None
    from studio_api import DEFAULT, DATES_PATTERN, params
    from . import taskplan as _taskplan
    from .lead_agent import normalize

    t = normalize(question)
    has = lambda s: bool(re.search(s, t, re.I))
    if has(
        r"买入|卖出|投资建议|加仓|推荐股|仓位|明天|明日|预测|实时|盘中|揭晓|盲测|只看|截至|第\d+个交易日|T\+"
    ):
        return None
    report = has(
        "你们|小组|论文|研究报告|原报告|项目报告|原研究|原文|原表|组员|队友|报告中|报告里|报告的|报告是|作业"
    )
    many = has("三次|三个事件|三场|三大事件|各次事件|跨事件")
    iv = has(
        "工具变量|弱工具|(?<![a-z])IV(?![a-z])|2sls|两阶段最小二乘|量价传导|一阶段|简化式|排除限制|标普.*(信号|工具)|成交量.*(引起|导致|因果|影响).*(涨跌|收益|价格)"
    )
    did = has("双差|双重差分|DID")
    rd = has("断点|RDiT|RDD")
    check = has("稳健|安慰剂|事前趋势|平行趋势|显著|检验|换对照|稳不稳")
    method = has(
        "是什么|什么是|为什么用|为何用|怎么选|怎么做|有何区别|什么区别|原理|假设|怎么理解|有什么用|怎么解释"
    )
    if iv:
        topic = "iv"
    elif has("同口径|组差断点|方法比较") or (
        did
        and rd
        and has("不同|区别|矛盾|相反|冲突|一致|比较|方向|对比|为什么|怎么|为啥|负|正")
    ):
        topic = "compare"
    elif has("holm|多重检验|多重比较|伪断点|剔除边界|安德森|边界两天") or (
        check and (method or report or many)
    ):
        topic = "check"
    elif not (report or many or (method and (did or rd))):
        return None
    elif rd:
        topic = "rdit"
    elif did:
        topic = "did"
    elif has("事件评估|回放|筛查|预警|第一天|首日|门槛"):
        topic = "event"
    elif has(
        "分析|分化|比较|对比|差异|收益|成交量|和|为啥|结论|结果|思路|汇报|负责|分工|项目|做了|做的|做什|怎么|概括|介绍|研究|内容|讲了|报告|案例|异同|方法|发现|事件|联系|关系"
    ):
        topic = "overview"
    else:
        return None
    if has(
        "美股行情|个股|苹果公司|贵州茅台|比特币|基金|股价预测|实时行情|股票推荐|代码是"
    ):
        return None
    names = [date_ for pattern, date_ in DATES_BY_NAME if has(pattern)]
    for m in DATES_PATTERN.finditer(t):
        try:
            day = (
                date.fromisoformat(m[4]) if m[4] else date(*map(int, m.groups()[:3]))
            ).isoformat()
        except ValueError:
            raise ValueError("请写出有效的交易日。") from None
        if day not in EVENTS:
            if not iv and not report and not many:
                return None
            raise ValueError(
                f"{day} 不在原报告的三次事件中，不能套用原表。可用工作台重算该日的双差和断点，也可以问“三次事件的工具变量有效吗”。"
            )
        names.append(day)
    if has("上证指数|上证综指|中证500|000001|000905"):
        if not report and not many and not iv:
            return None
        if iv:
            raise ValueError(
                "量价传导只估计了创业板指与沪深300的相对变化，不能套用到其他指数。"
            )
    names = list(dict.fromkeys(names))
    if not names:
        if has("2020年|2022年|2024年") and not has(r"20\d\d年\d+月"):
            names = [d for d in EVENTS if d[:4] + "年" in t]
        elif has(r"20\d\d|今天|最新|昨天|上周|上月|今年|去年|自选"):
            if iv or report:
                raise ValueError(
                    "原表仅含春节复市、金融委会议、九二四三个事件。请选择其中一个案例。"
                )
            return None
    base = params(base)
    multi = (
        many
        or len(names) > 1
        or (not names and (topic in ("iv", "overview") or base["event"] not in EVENTS))
    )
    day = (
        names[0]
        if names
        else base["event"]
        if base["event"] in EVENTS
        else "2024-09-24"
    )
    if not names and base["event"] not in EVENTS and not (report or iv or many):
        return None
    if (
        not names
        and not report
        and not many
        and not iv
        and not method
        and (
            base["stage"] < 14
            or base["treated"] != "399006"
            or base["control"] != "000300"
        )
    ):
        return None
    if not report and not many and has("当天|当日|首日|事件日收盘|T日|当时|只用"):
        return None
    outcome = (
        "volume"
        if has("成交量|放量|缩量|量能")
        else "return"
        if has("价格|收益|涨跌|涨幅")
        else base["outcome"]
    )
    days = (names if len(names) > 1 and not many else list(EVENTS)) if multi else [day]
    title, roles = TOPICS[topic]
    banned, only = _taskplan.method_controls(t)
    roles = [role for role in roles if role not in banned]
    if only:
        roles = [role for role in roles if role in only]
    if not roles:
        raise ValueError("已按你的要求排除全部方法，请至少保留一种分析。")
    if len(roles) == 1 and topic in ("compare", "overview"):
        solo = {"did": "did", "rdit": "rdit", "baseline": "iv", "placebo": "check"}.get(roles[0])
        if solo:
            topic = solo
            title, roles = TOPICS[topic]
    stages = {"did": 4, "iv": 19, "overview": 19}
    return dict(
        intent="report",
        title=title,
        tasks=list(roles),
        mode="Report",
        reason="",
        selection=None,
        forecast_focus=None,
        lead_api=None,
        params={
            **DEFAULT,
            "event": day,
            "outcome": outcome,
            "stage": stages.get(topic, 14),
        },
        report=dict(topic=topic, day=day, outcome=outcome, days=days, wide=multi),
        as_of=max(case(d, outcome)[key]["until"] for d in days for key in roles),
    )


def evidence(plan, role):
    report = plan["report"]
    selected = report["days"]
    items = [case(d, report["outcome"])[role] for d in selected]
    one = items[0]
    metrics = (
        {d: x["metrics"] for d, x in zip(selected, items)}
        if report["wide"]
        else one["metrics"]
    )
    return dict(
        agent=role,
        as_of=max(x["until"] for x in items),
        universe=["000300"] if role in ("radar", "forecast") else ["399006", "000300"],
        params=dict(
            report=one["title"],
            events=selected,
            source=one["sources"],
            outcome=report["outcome"]
            if role not in ("baseline", "radar", "forecast")
            else "volume_and_return",
        ),
        metrics=metrics,
        conclusion=" ".join(
            EVENTS[d] + "：" + x["summary"] for d, x in zip(selected, items)
        ),
        risk=[one["risk"]],
    )


def summary(plan, role):
    report = plan["report"]
    if report["wide"]:
        return f"已核对 {len(report['days'])} 次事件"
    entry = case(report["day"], report["outcome"])[role]
    label, value = entry["values"][{"did": 2, "baseline": 1}.get(role, 0)]
    return label + " " + value


def answer(info):
    report = info["report"]
    topic, day, y, days = (report[k] for k in ("topic", "day", "outcome", "days"))
    cases = [case(d, y) for d in days]
    rows = cases[0]
    name = "成交量" if y == "volume" else "日收益"
    role = info["tasks"][0]
    c = rows[role]
    risk = c["risk"]
    paragraphs = []
    if topic == "overview":
        headline = "小组先看沪深300在事件边界有没有跳跃，再看创业板相对大盘的变化，最后检验成交能否解释收益变化。"
        for event, result in zip(days, cases):
            d = result["did"]["metrics"]["coef"]
            rd = result["rdit"]["metrics"]["coef"]
            paragraphs.append(
                f"{EVENTS[event]} · {name}断点 {rd:+.2f}，双差 {d:+.2f}。"
                + NOTES[event]
            )
        paragraphs.append(
            "工具变量的第一阶段证据较弱。事件评估按可见收盘逐日推进，预测是工作台另做的样本外检验。"
        )
        risk = "收益用日对数百分点，成交量用对数成交量点。不能把共同反弹、风格差异和量价因果当成同一个结论。"
    elif topic == "compare":
        headline = "单指数断点看沪深300自身，双差看创业板相对沪深300的变化。要核对方向，应把断点也改为同一组指数差。"
        for event, result in zip(days, cases):
            d = result["did"]["metrics"]["coef"]
            m = result["rdit"]["metrics"]
            paragraphs.append(
                f"{EVENTS[event]} · {name}的单指数断点 {m['coef']:+.2f}，组差断点 {m['gap_coef']:+.2f}，五日双差 {d:+.2f}。"
                + (
                    "两项组差估计同向。"
                    if m["gap_coef"] * d > 0
                    else "两项组差估计方向不同。"
                )
            )
        if len(days) == 1:
            paragraphs.append(NOTES[days[0]])
        risk = "组差断点强调分界附近，双差比较两个窗口均值。两者共用行情，不能算两次独立验证。"
    elif topic == "iv":
        headline = "这里的候选工具是 A 股开盘前已知的标普500下跌信号。它与相对成交量的关联太弱，无法用它确认成交量导致收益变化。"
        for event, result in zip(days, cases):
            m = result["baseline"]["metrics"]
            paragraphs.append(
                f"{EVENTS[event]} · 第一阶段 {m['first_stage']:+.3f} 个对数成交量点，Wald = {m['wald']:.3f}，p {prob(m['p'])}。"
            )
        paragraphs.append(
            c["detail"]
            if len(days) == 1
            else "每个事件取事前 20 日和含当日的 20 日。三个窗口的第一阶段 Wald 值均小于 1，分母难以和零区分。"
        )
    elif topic == "event":
        headline = "先按当日收盘筛查风险，等到事件起第 5 日算双差，第 15 日再看两边各 15 日的时间断点。"
        paragraphs = [
            EVENTS[d] + " · " + r["radar"]["summary"] for d, r in zip(days, cases)
        ]
        if len(days) == 1:
            paragraphs.append(rows["forecast"]["summary"])
    else:
        headline = METHODS[role][2]
        for event, result in zip(days, cases):
            record = result[role]
            paragraphs.append(
                EVENTS[event]
                + " · "
                + record["summary"]
                + (record["detail"] if len(days) == 1 else "")
            )
        if len(days) > 1 and topic == "check":
            paragraphs.append(
                "主检验按方法分别做 Holm 校正。校正后的双差 p 值依次为 "
                + "、".join(prob(x["placebo"]["metrics"]["p_holm"]) for x in cases)
                + "。"
            )
    return dict(headline=headline, paragraphs=paragraphs, risks=[risk], points=[])


def followups(info):
    d = EVENTS[info["report"]["day"]]
    return [
        x
        for k, x in (
            ("compare", d + "的双差和断点为什么不同？"),
            ("iv", "三次事件的工具变量有效吗？"),
            ("check", d + "在报告里做了哪些稳健性检验？"),
            ("event", "原报告怎么做收盘回放？"),
        )
        if k != info["report"]["topic"]
    ][:3]
