"""The same capability list drives the planner, validation, executor and browser."""

from dataclasses import dataclass, asdict
from math import isfinite
from . import team_research as research


@dataclass(frozen=True)
class Skill:
    name: str
    title: str
    group: str
    summary: str
    runner: str
    requires: tuple = ()


DATA, QUANT, STUDY, FUND, DISPLAY = (
    "金融数据",
    "量化分析",
    "事件研究",
    "基本面研究",
    "图表与报告",
)
SKILLS = {
    s.name: s
    for s in (
        Skill("prices", "区间行情", DATA, "查询收盘、成交量和区间变化", "quant"),
        Skill(
            "extreme",
            "定位极值日",
            DATA,
            "选出单日涨幅、跌幅或成交量极值，日期传给事件研究",
            "quant",
        ),
        Skill("risk", "风险比较", QUANT, "区间收益、年化波动和最大回撤", "quant"),
        Skill(
            "correlation", "收益相关性", QUANT, "至少两个指数的日收益相关系数", "quant"
        ),
        Skill(
            "forecast",
            "走势预测",
            QUANT,
            "按当日信息估计次日方向，核对滚动验证",
            "member",
        ),
        Skill(
            "fundamentals",
            "财务比率",
            FUND,
            "用给定的同口径财务数计算销售净利率或净资产收益率，无财报库",
            "financial",
        ),
        Skill(
            "radar", "异动筛查", STUDY, "事件日量价排名、历史相似日、异动门槛", "member"
        ),
        Skill(
            "baseline", "市场基线", STUDY, "事件窗口的累计收益、回撤与波动", "member"
        ),
        Skill("did", "双重差分", STUDY, "两指数在事件前后的相对变化与区间", "member"),
        Skill("rdit", "时间断点", STUDY, "主指数在事件日的局部跳跃", "member"),
        Skill(
            "placebo",
            "安慰剂检验",
            STUDY,
            "历史伪事件对照，依赖双差",
            "member",
            ("did",),
        ),
        Skill(
            "paper",
            "小组原表",
            STUDY,
            "核对三个案例的论文结果、工具变量、稳健性及方法比较",
            "paper",
        ),
        Skill("chart", "走势对比图", DISPLAY, "绘制区间累计收益率曲线", "quant"),
        Skill(
            "report", "研究简报", DISPLAY, "按本轮计算证据生成可下载的简报", "report"
        ),
    )
}
MEMBERS = {k for k, v in SKILLS.items() if v.runner == "member"}
INTERVAL = {k for k, v in SKILLS.items() if v.runner == "quant"}
# Published outputs used to cross-check a plan, never to select a tool by themselves.
# A model can ground a different expression by quoting the user's own wording.
OUTPUTS = {
    "prices": ("收盘价", "区间涨跌", "行情"),
    "risk": ("风险", "回撤", "波动"),
    "correlation": ("相关", "联动", "同步", "同涨同跌"),
    "chart": ("图", "走势", "曲线"),
    "forecast": ("预测", "次日", "明天", "明日", "命中率"),
    "extreme": ("最大涨幅", "最大跌幅", "极值", "哪天", "哪一天", "最多"),
    "did": ("双差", "双重差分", "DID"),
    "rdit": ("断点", "RDiT"),
    "placebo": ("安慰剂", "伪事件", "稳健"),
    "radar": ("异动", "雷达"),
    "baseline": ("基线",),
    "paper": ("论文", "原表", "工具变量"),
    "fundamentals": ("净利润", "净利率", "净资产收益率"),
    "full": ("复盘", "综合分析"),
}
UNAVAILABLE_SERIES = ("换手率", "市盈率", "市净率", "北向资金", "分钟线", "分红")
ORDER = (
    "extreme",
    "prices",
    "risk",
    "correlation",
    "fundamentals",
    "paper",
    "radar",
    "baseline",
    "did",
    "rdit",
    "placebo",
    "forecast",
    "chart",
    "report",
)


def catalog():
    return [asdict(s) for s in SKILLS.values()]


def schedule(names):
    if not isinstance(names, list) or len(names) > len(SKILLS):
        raise ValueError("每个工具每轮最多运行一次，请重新选择研究步骤。")
    requested = set()
    missing = []
    for k in names:
        if (
            not isinstance(k, str)
            or not k.isascii()
            or not k.replace("_", "").isalnum()
            or len(k) > 40
        ):
            raise ValueError("研究步骤格式无效，请重新选择工具。")
        if k == "full":
            requested.update(MEMBERS)
        elif k in SKILLS:
            requested.add(k)
            requested.update(SKILLS[k].requires)
        else:
            missing.append("当前没有 " + k + " 工具。")
    if requested - {"report"}:
        requested.add("report")
    else:
        requested.clear()
    return [k for k in ORDER if k in requested], missing


def financial(values):
    def number(k):
        val = values.get(k)
        if val is not None and (
            type(val) not in (int, float)
            or not -1e18 <= val <= 1e18
            or not isfinite(val)
        ):
            raise ValueError("财务数据须为有限的同单位金额。")
        return val

    profit, revenue, equity = map(number, ("profit", "revenue", "equity"))
    if profit is None or (revenue is None and equity is None):
        raise ValueError(
            "没有公司财报库。请提供同一期间、同一单位的净利润和营业收入或平均净资产。"
        )
    rows = []
    for label, denom in [("销售净利率", revenue), ("净资产收益率", equity)]:
        if denom is None:
            continue
        if denom <= 0 or denom < 1e-12:
            raise ValueError("请核对营业收入和平均净资产。本工具的分母须为正数。")
        rows.append([label, str(profit), str(denom), f"{profit / denom:.2%}"])
    return dict(
        title="财务比率",
        summary="，".join(x[0] + "为 " + x[3] for x in rows) + "。",
        columns=["指标", "净利润", "分母", "比率"],
        rows=rows,
        note="仅按本轮提供的数值计算。分母分别为营业收入和平均净资产，未核验公司财报。",
    )


def paper(p, args):
    topic = args.get("topic", "compare")
    if not isinstance(topic, str) or topic not in research.TOPICS:
        raise ValueError("原表可核对双差、断点、方法比较、工具变量、收盘回放和稳健性。")
    days = list(research.EVENTS) if args.get("wide") else [p["event"]]
    if not all(day in research.EVENTS for day in days):
        raise ValueError(
            "原表只含春节复市、金融委会议和九二四。请改选案例，或用双差、断点重新估计。"
        )
    if p["treated"] != "399006" or p["control"] != "000300":
        raise ValueError(
            "原表的主设定只比较创业板指和沪深300。自选指数请用事件研究工具。"
        )
    title, roles = research.TOPICS[topic]
    ref = dict(
        topic=topic, day=days[0], days=days, wide=len(days) > 1, outcome=p["outcome"]
    )
    info = dict(report=ref, tasks=list(roles))
    ans = research.answer(info)
    sources = sorted(
        {f for k in roles for f in research.evidence(info, k)["params"]["source"]}
    )
    return dict(
        title="原表 · " + title,
        summary=ans["headline"],
        columns=["原表记录"],
        rows=[[s] for s in ans["paragraphs"]],
        note=" ".join(ans["risks"]),
        reference=ref,
        sources=sources,
    )
