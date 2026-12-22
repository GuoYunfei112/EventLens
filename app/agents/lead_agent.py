"""Conversational coordinator. Only the six named research tools can produce evidence."""

import re
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import perf_counter

from studio_api import (
    ALIASES,
    DATES_PATTERN,
    INDEX_PATTERN,
    calendar,
    explore,
    params,
    plan,
    predict,
    scan,
)

from .synthesis import brief, compose, followups
from . import model_api, model_tasks, team_research, conversation, dialogue

TOOLS = ("radar", "baseline", "did", "rdit", "placebo", "forecast")
ROUTES = {
    "full": TOOLS,
    "effect": ("baseline", "did", "rdit", "placebo"),
    "strength": ("did", "rdit", "placebo"),
    "did": ("did",),
    "reference": ("did",),
    "rdit": ("rdit",),
    "gap": ("rdit",),
    "baseline": ("baseline",),
    "signal": ("radar",),
    "analog": ("radar",),
    "scan": ("radar",),
    "future": ("forecast",),
    "joint": ("radar", "forecast"),
}
TASKS = dict(
    full="综合复盘",
    effect="比较两组变化",
    strength="核查结论",
    did="拆解双差",
    reference="构造等幅变化参照",
    rdit="估计局部跳跃",
    gap="估计组差断点",
    baseline="比较市场基线",
    signal="核查首日信号",
    analog="寻找相似窗口",
    scan="扫描异动日期",
    future="检验当时的预测",
    joint="对照历史与预测",
)
FIELDS = ("agent", "as_of", "universe", "params", "metrics", "conclusion", "risk")
MODEL_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="eventlens-model")
POOL = ThreadPoolExecutor(max_workers=5, thread_name_prefix="eventlens")
STARTERS = [
    "完整复盘九二四的成交量",
    "找近一年沪深300跌幅最大的一天并分析",
    "预测最新收盘后的涨跌",
]
HELP = (
    "我能分析四个指数的历史行情。给我一个交易日，或者让我先找异常日期。"
    "之后可以直接说“换成收益率”“把窗口改成10天”或“只看当天”。"
    "你也可以点右侧的 Agent，查看各自的分工。"
)


def forecast_focus(text, previous):
    """Interpret questions about a forecast separately from event-study robustness."""
    if re.search(
        r"双差|双重差分|DID|RDD|断点|平行趋势|安慰剂|置信区间|因果", text, re.I
    ):
        return None
    after_prediction = previous in ("future", "joint")
    if re.search(
        r"覆盖率|预测区间|经验区间|区间预测|80[%％]|八成会涨|(?<![0-9近过])5个?(?:交易日|天|日)(?:后|的)?(?:累计)?(?:收益区间|区间|涨跌|能涨|上涨概率|收益范围|会涨|会跌)",
        text,
    ) or (
        (after_prediction or re.search(r"预测|未来", text))
        and re.search(r"区间|上下界|上下限|落在|越界|超出范围", text)
    ):
        return "range"
    if re.search("AUC|Brier|区分能力|布里尔|概率误差", text, re.I):
        return "scores"
    if re.search(
        r"准不准|准确率|有多准|准吗|准么|多准确|命中率|猜对|猜错|判对|判错|验证了多少|预测表现|样本外|历史频率基准|历史胜率",
        text,
    ) or (
        (after_prediction or re.search("模型|预测|上涨概率", text))
        and re.search(
            "靠谱吗|靠不靠谱|可靠|可信|信得过|能信|稳健|稳不稳|基准|比.*好|更准|表现如何|有效吗|有用吗|有用么",
            text,
        )
    ):
        return "accuracy"
    return None


def intent(text, previous):
    def has(pattern):
        return bool(re.search(pattern, text, re.IGNORECASE))

    if has(
        "完整|全面|综合|全流程|所有|全员|一起分析|复盘.*预测|分析.*并预测|预测.*并分析"
    ):
        return "full"
    if has(
        "反事实|没有事件|没发生|如果没有|假如没有|等幅变化|没这次|没有这次|参照值|参照线"
    ):
        return "reference"
    if has("相似|类似|相近|像这样的|可比日"):
        return "joint" if has("预测|明天|涨的概率") else "analog"
    if forecast_focus(text, previous):
        return "future"
    if has(
        "预测|拆解概率|概率试算|概率怎么来|明天|明日|次日|下一交易日|上涨概率|涨的概率|会涨|会跌|未来|胜率|模型|准不准|准确率|AUC|Brier"
    ):
        return "future"
    if has(
        "跌幅最大|最大跌幅|涨幅最大|最大涨幅|最多|最狠|最惨|第一|波动最大|绝对涨跌幅最大"
    ):
        return "full"
    if has(
        "稳健|可靠|可信|常见|罕见|安慰剂|平行趋势|显著|靠谱吗|特殊吗|因果|归因|校验|检验|异常吗"
    ):
        return "strength"
    if has("双方|两组|两只|分化|对比|比较") and has("涨跌幅|涨幅|跌幅|收益率"):
        return "effect"
    if has("扫描|筛选|找出|大跌日|大涨日|最近.*(大跌|大涨|异动)|找.*(大涨|大跌)"):
        return "scan"
    if has(
        "门槛|前[0-9]+名|首日信号|触发|雷达|相对成交量|量比|排名|异动|复核|预警|收盘价|涨了多少|跌了多少|涨跌幅"
    ):
        return "signal"
    if has("组差|组间差|组间差异|只看组差") and has("断点|RDD|RDiT|带宽|跳跃"):
        return "gap"
    if has(
        "双差|双重差分|DID|负数|负的|正的|两边都|同时放量|为什么.*放量|为什么.*负|为何.*负"
    ):
        return "strength" if has("RDD|断点") else "did"
    if has("断点|RDD|RDiT|带宽|跳跃"):
        return "rdit"
    if has("回撤|波动率|年化|基线|累计收益"):
        return "baseline"
    if has(
        "首日|当天|当日|事件日|第[0-9]+个?(交易)?日|T[+]|事件那天|推进|下一步|回到那天"
    ):
        return "full"
    if (
        has("换|改|再看|呢|沿用|再算")
        and previous
        and (
            DATES_PATTERN.search(text)
            or INDEX_PATTERN.search(text)
            or has("九二四|春节|金融委")
        )
        and not has("收益|成交量|比较|窗口|对调|放量|差异|对比|改用.*组")
    ):
        return previous
    if has(
        "换|改为|改成|再看|窗口|比较|对比|相对|分化|对调|反过来|倒过来|收益|风格|成交量呢|看成交量|放量"
    ):
        if previous in ("future", "scan", "signal", "analog", "joint") and not has(
            "对比|相对|比较|窗口|收益|成交量|对调"
        ):
            return previous
        return "effect"
    if (
        has(
            "为什么|怎么理解|解释|说人话|通俗|什么意思|怎么算|怎么得|详细|具体|再来|继续|再跑|重算"
        )
        and previous
    ):
        return "did" if previous in ("effect", "full", "did") else previous
    if (
        has(
            "分析|复盘|研究|回放|冲击|影响|变化|行情|成交量|九二四|金融委|春节|今天|最新|最近|涨跌|看看|大盘"
        )
        or DATES_PATTERN.search(text)
        or INDEX_PATTERN.search(text)
    ):
        return "full"
    return None


def normalize(text):
    # Canonicalize a compact date while separators from the user still exist.
    text = re.sub(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)", r"\1-\2-\3", text)
    t = re.sub(r"\s+", "", text)
    for a, b in (
        ("９２４", "九二四"),
        ("924政策", "九二四"),
        ("9·24", "九二四"),
        ("疫情复市", "春节复市"),
        ("沪深三百", "沪深300"),
        ("中证五百", "中证500"),
        ("上证综合指数", "上证综指"),
        ("第一天", "首日"),
        ("第一日", "首日"),
        ("第一个交易日", "首日"),
        ("最近一年", "近一年"),
        ("过去一年", "近一年"),
        ("近1年", "近一年"),
        ("最近一个月", "近一个月"),
        ("过去一个月", "近一个月"),
        ("近1个月", "近一个月"),
        ("近一周", "近5个交易日"),
        ("近一个月", "近20个交易日"),
        ("近一月", "近20个交易日"),
        ("近三个月", "近60个交易日"),
        ("近半年", "近125个交易日"),
        ("跌得最厉害", "跌幅最大"),
        ("跌得最猛", "跌幅最大"),
        ("跌最多", "跌幅最大"),
        ("涨最多", "涨幅最大"),
        ("跌的最多", "跌幅最大"),
        ("涨的最多", "涨幅最大"),
        ("最大跌幅", "跌幅最大"),
        ("暴跌最严重", "跌幅最大"),
        ("涨得最厉害", "涨幅最大"),
        ("跌得最凶", "跌幅最大"),
        ("跌得最大", "跌幅最大"),
        ("涨得最大", "涨幅最大"),
        ("最大单日跌幅", "最大跌幅"),
        ("最大单日涨幅", "最大涨幅"),
    ):
        t = t.replace(a, b)
    t = re.sub(r"第([0-9]+|[二十五]+)天", r"第\1个交易日", t)
    t = re.sub(r"(?:最近|过去)([0-9]+个?(?:交易日|日|天))", r"近\1", t)
    t = re.sub(r"(?<!\d)924(?!\d)", "九二四", t)
    t = re.sub(r"上证(?!指数|综指|\d|国债)", "上证综指", t)
    t = re.sub(r"筛查阈值|筛选阈值|阈值", "门槛", t)
    t = re.sub(r"近3个月", "近60个交易日", t)
    t = re.sub(
        r"(沪深300|中证500|上证综指|创业板指?)(5|10|15|20)(?:个交易日|天|日)窗口",
        r"\1窗口\2日",
        t,
    )
    for word, v in (
        ("二十", 20),
        ("十五", 15),
        ("十二", 12),
        ("十", 10),
        ("五", 5),
        ("三", 3),
        ("六", 6),
    ):
        t = re.sub(word + r"(?=个?交易日|天|日|名)", str(v), t)
    # Keep the 5 in “沪深300五日区间” separate from the index code.
    return re.sub(
        r"(沪深300|中证500|上证综指|创业板指?)(?=\d+个?(?:交易日|日|天)(?:的)?(?:预测|收益|涨跌|区间))",
        r"\1的",
        t,
    )


def threshold_change(text, base):
    """A stricter screening gate admits fewer ranks. Explicit rank takes precedence."""
    gates = (3, 6, 12)
    raw = DATES_PATTERN.sub("", text)
    match = re.search(r"前(\d+)(?=名|位|档|个(?!交易日)|$|[，。？?])", raw)
    if not match and "门槛" in raw:
        match = re.search(
            r"门槛(?:调高|调低|调整|改|设|提高|增大|降低|收紧|放宽|调)?(?:到|至|成|为)?(?:前)?(\d+)",
            raw,
        )
    if match:
        n = int(match[1])
        if n not in gates:
            raise ValueError("筛查门槛可选前 3、6 或 12 名。")
        return n
    if "门槛" not in raw and not (
        base["view"] == "radar" and re.search("宽松|严格|收紧|放宽|松一点|严一点", raw)
    ):
        return None
    strict = bool(
        re.search("更严|严一点|严格|收紧|缩紧|缩小范围|调高|增大|提高|抬高|上调", raw)
    )
    loose = bool(re.search("宽松|放松|放宽|松一点|扩大范围|调低|降低|下调", raw))
    if (strict and loose) or (
        not (strict or loose)
        and re.search("调整|改一下|改成|改为|换成|调一下|设成|改下", raw)
    ):
        raise ValueError(
            "想更严格还是更宽松？可说“收紧门槛”，或直接指定前 3、6 或 12 名。"
        )
    if not (strict or loose):
        return None
    position = gates.index(base["cutoff"]) + (-1 if strict else 1)
    if position not in range(len(gates)):
        bound = "最严格的前 3 名" if strict else "最宽松的前 12 名"
        raise ValueError(f"当前已是{bound}。可直接指定前 3、6 或 12 名。")
    return gates[position]


def prepare(question, raw, previous=None, use_model=False, lead=None):
    """Carry over validated slots. An unrecognized prompt never dispatches the default case."""
    if not isinstance(question, str) or not question.strip() or len(question) > 200:
        raise ValueError("请输入 1 至 200 字的研究问题。")
    record = team_research.lookup(question, raw)
    if record:
        return record
    text = normalize(question)
    if previous and re.fullmatch(
        r"(?:我|这|还是|刚才|没|有点|能不能|完全|请)*(?:不懂|没懂|听不懂|看不懂|没看懂|说简单点|用人话解释|说人话|说得简单点|这是什么意思|啥意思|换个说法|通俗一点|继续|再讲讲|再说一遍|详细点|然后呢|为啥|解释下|举个例子|什么意思|简单点)[啊呀呢吗？?！!。]*",
        text,
    ):
        text = "请用通俗的话解释"
    if re.search(
        r"(?:预测|未来|明天).*(?:大盘点位|收盘点位|具体点位|收盘价|具体涨幅)|涨到多少点|跌到多少点",
        text,
    ):
        raise ValueError("预测支持次日上涨概率和五日累计收益区间，无法预测具体点位。")
    if not isinstance(previous, str) or previous not in ROUTES:
        previous = None
    base = params(raw)
    slots = DATES_PATTERN.sub("", text)
    # Remove dates before checking index boundaries, so a date next to a name stays valid.
    if re.search(
        r"上证(?:综指|指数)?\d|中证500\d|沪深300\d|创业板(?:指)?\d|腾讯控股|招商银行|中国平安|比亚迪|贵州茅台|道琼斯|英伟达|苹果公司|股票|个券|纳斯达克|沪深[ＡA]股|AAPL|TSLA|NVDA",
        slots,
        re.IGNORECASE,
    ):
        raise ValueError(
            "这个标的不在日线缓存中。请选择沪深300、创业板指、中证500、上证综指。"
        )
    cutoff_change = threshold_change(text, base)
    if re.search(
        "数据来源|数据从哪|怎么取数|哪里来的数据|行情来源|数据哪来|数据截止|数据更新到",
        text,
    ):
        raise ValueError(
            f"四个指数来自小组保存的腾讯日线，另有新浪核验记录。共同交易日覆盖 {calendar()[0]} 至 {calendar()[-1]}，共 {len(calendar())} 天。异动和预测使用本地 CSV，事件分析使用 DuckDB。"
        )
    if re.search(
        r"买入|卖出|加仓|减仓|投资建议|推荐股|买什么|能买|买哪|炒股|选股|目标价|仓位|荐股|买卖",
        text,
    ):
        raise ValueError(
            "这里只做指数历史研究，不能提供交易决策。可以改问“最新收盘后，沪深300的预测有多准？”"
        )
    if re.search(
        r"实时|现在几点|盘中|分钟线|新闻|联网|个股|茅台|宁德时代|黄金|美股|港股|债券|国债|科创|北证|恒生|标普|纳指|比特币|汇率|期货|基金|ETF|深成指|深证|上证50|中证(?!500)|沪深(?!300)|创业板50|成交额|市盈率|股价|分红",
        text,
        re.IGNORECASE,
    ):
        raise ValueError(
            "这里仅有沪深300、创业板指、中证500、上证综指的日线缓存。可复盘收盘价和成交量，无法查询实时行情或其它资产。"
        )
    if re.search(
        r"(?<!\d)\d{6}(?!\d)", INDEX_PATTERN.sub("", DATES_PATTERN.sub("", text))
    ):
        raise ValueError("没有这个指数代码。可选 000300、399006、000905 或 000001。")
    if re.search(r"工具变量|\bIV\b|量价传导", text, re.IGNORECASE):
        raise ValueError(
            "工具变量分析沿用原项目的境外汇总数据，无法任意换日重估。请看小组报告的量价传导部分。工作台可重算双差和断点。"
        )
    if re.search("揭晓|实绩|实际涨|实际跌|实际结果|后来涨|后来跌|实际走势", text):
        raise ValueError(
            "为保留盲测，聊天不会读取未来结果。请打开预测实验室，点击“揭晓结果”查看随后真实行情。"
        )
    if (
        len(set(re.findall("九二四|金融委|春节", text))) > 1
        or len(DATES_PATTERN.findall(text))
        + int(bool(re.search("九二四|金融委|春节", text)))
        > 1
    ):
        raise ValueError(
            "一次请指定一个事件。可以先复盘九二四，再追问“换成金融委会议呢”。"
        )
    explicit = DATES_PATTERN.search(text)
    if (
        not explicit
        and re.search(
            r"20\d\d[年./-]|(?<!\d)\d{1,2}月\d{1,2}日|昨天|前天|上周|去年|今年", text
        )
        and "9月24日政策" not in text
    ):
        raise ValueError("请写出完整交易日，例如 2025-04-07，或使用“最新收盘”。")
    if (
        re.search("换个|换一|换成别|改成别", text)
        and not INDEX_PATTERN.search(text)
        and not re.search("收益|成交量|窗口", text)
    ):
        raise ValueError(
            "你想改哪项？可以指定日期、比较指数、收益率或成交量，其余参数会沿用上轮。"
        )
    prior = previous or ("future" if base["view"] == "predict" else None)
    route = intent(text, prior)
    focus = forecast_focus(text, prior)
    # A change of estimation window belongs to the event study, even within a forecast.
    if (
        route == "future"
        and prior == "future"
        and re.search(
            r"(?:改成|改为|换成|换到|改到|换用|换)(?:5|10)个?(?:交易日|天|日)(?:的?窗口|呢)?[？?]?$",
            text,
        )
        and not re.search("未来|预测|区间", text)
    ):
        route = "effect"
    if cutoff_change is not None and route in (None, "signal", "effect"):
        route = (
            "scan"
            if previous == "scan"
            or base["view"] == "radar"
            and base["direction"] != "all"
            else "signal"
        )
    mode, reason = "Fallback", ""
    if re.fullmatch(r"(?:那|如果)?(5|10)日(?:窗口)?(?:呢)?[?？]?", text) and previous:
        text = "窗口改为" + re.search("[0-9]+", text)[0] + "日"
        route = "effect"
    lead_api = None
    if use_model and lead is None:
        # Compatibility for older one-shot Qwen requests.
        try:
            lead = model_api.resolve(
                {"lead": {"provider": "qwen", "model": "qwen-plus", "key": ""}}
            )["lead"]
        except ValueError:
            reason = "未配置密钥，已切回本地规则"
    if lead is not None and not route:
        return {"message": dialogue.chat(question, [], lead)}
    if lead is not None:
        suggestion, lead_api = model_tasks.classify(lead, question, previous, TASKS)
        if suggestion == "reply" and not route:
            return {
                "message": dict(
                    title="主 Agent · " + lead_api["label"],
                    answer=lead_api["reply"],
                    suggestions=STARTERS,
                    actions=["help"],
                    topic="chat",
                )
            }
        if suggestion == "reply":
            reason = "已按本地规则识别研究任务。"
        elif suggestion:
            route, mode = suggestion, "LLM"
        else:
            reason = lead_api["reason"] + "，已切回本地规则。"
    if not route:
        raise ValueError(
            "这句话我没理解清楚。你想复盘某一天、找一次大涨大跌，还是试试预测？可以点下面的示例，也可以告诉我日期和指数。"
        )
    # The model has no control over dates, numerics, tool names, SQL or arbitrary commands.
    if re.search(
        r"绝对涨跌幅最大|波动最大|涨幅最大|跌幅最大|最大涨幅|最大跌幅|涨得最多|跌得最多|跌得最狠|跌最多|跌得最惨|涨最多|[涨跌]幅第一",
        text,
    ):
        route = "future" if route == "future" else "full"
        if re.search(r"近(?:期)?\d+(?:个)?(?:交易日|天|日)|近一年", text) and re.search(
            "九二四|金融委|春节", text
        ):
            raise ValueError(
                "要指定回溯截止日，请输入完整交易日，例如“截至2024-09-24近60个交易日涨幅最大的一天”。"
            )
    period = re.search(
        r"(\d+)个?(?:交易日|天|日)(?:的)?(?:预测|累计)?(?:收益)?区间", slots
    )
    if focus == "range" and period and period[1] != "5":
        raise ValueError(
            "预测区间只支持未来 5 个交易日，请改问“五日区间是什么意思？”。"
        )
    if focus == "range" and re.search(r"(?:90|95|99)[%％]", text):
        raise ValueError(
            "当前仅提供 80% 经验预测区间。可以问“五日区间的覆盖率是多少？”。"
        )
    if re.search("预测|未来|会涨|会跌|上涨概率", text):
        horizon = re.search(
            r"(?:未来|接下来|之后|预测|往后|后)(?:的)?([0-9]+|[两二三四五六七八九十]+)个?(交易日|天|日|周|月|年)",
            slots,
        )
        if re.search("下周|下个月|明年|下季度|未来一周|未来一个月", slots) or (
            horizon
            and (horizon[1] not in ("1", "5") or horizon[2] in ("周", "月", "年"))
        ):
            raise ValueError(
                "支持下一交易日的上涨概率和未来五个交易日的累计收益区间。请按这两个期限提问。"
            )
    if (
        re.search(r"近(?:一年|[0-9]+个?(?:交易日|天|日))", text)
        and re.search("回撤|年化波动|累计收益", text)
        and not re.search("涨幅最大|跌幅最大|波动最大", text)
    ):
        raise ValueError(
            "市场基线按事件窗口计算，含事前 20 日和事件起 5 或 10 日。请指定事件，例如“九二四的最大回撤”。"
        )
    if (
        re.search(r"(近|过去)[0-9一二三四五六七八九十两]+(个月|年|周|季度)", text)
        and "近一年" not in text
    ):
        raise ValueError("请用交易日数指定区间，例如“近 60 个交易日跌幅最大的一天”。")
    try:
        req = plan(text + "分析" if len(text) <= 198 else text, base)
    except ValueError as exc:
        if explicit and "没有交易记录" in str(exc):
            y, m, d, stamp = explicit.groups()
            day = (
                f"{y}-{int(m):02d}-{int(d):02d}"
                if y
                else f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}"
            )
            days = calendar()
            if days[0] < day < days[-1]:
                following = next(x for x in days if x > day)
                before = days[days.index(following) - 1]
                raise ValueError(
                    f"{day} 不是交易日。可改选前一个交易日 {before} 或下一个交易日 {following}。"
                ) from None
            raise ValueError(
                f"这个日期不在行情范围内。请选 {days[0]} 至 {days[-1]} 的交易日。"
            ) from None
        raise
    p = req["params"]
    codes = list(dict.fromkeys(ALIASES[m[0]] for m in INDEX_PATTERN.finditer(text)))
    if len(codes) == 1 and re.search("比较组|比较指数|分析组|处理组|替换创业板", text):
        p["control"], p["treated"] = base["control"], codes[0]
    if re.search("对调|互换|反过来|倒过来|调换", text):
        p["control"], p["treated"] = p["treated"], p["control"]
    if (
        len(codes) == 2
        and route == "signal"
        and "涨跌幅" in text
        and cutoff_change is None
    ):
        route = "effect"
    if len(codes) == 2 and route in ("future", "scan", "analog", "signal", "joint"):
        raise ValueError(
            "预测和雷达一次看一个主指数。请指定其中一个，或改问两个指数的双差。"
        )
    if route in ("future", "analog", "joint", "signal", "scan"):
        p["outcome"] = base["outcome"]
    elif re.search("收益|涨跌|涨幅|跌幅", text) and not re.search(
        "成交量|放量|缩量", text
    ):
        p["outcome"] = "return"
    if re.search("成交量|放量|缩量", text):
        p["outcome"] = "volume"
    if re.search("改成|改为|换成|改用|换用", text):
        from . import taskplan as _taskplan
        changed_outcome = _taskplan.event_outcome(text)
        if changed_outcome:
            p["outcome"] = changed_outcome
    if re.search("今天|最新|当前收盘|最近|近一年|近[0-9]+个?交易日", text) and not (
        explicit or re.search("九二四|春节|金融委", text) or req.get("selection")
    ):
        p["event"] = calendar()[-1]
    if (
        not previous
        and re.search("明天|明日", text)
        and not (
            explicit or re.search("九二四|春节|金融委", text) or req.get("selection")
        )
    ):
        p["event"] = calendar()[-1]
    for key, pattern, allowed, hint in (
        (
            "post",
            r"(?:窗口|事后|双差|DID)(?:期|天数)?(?:换成|改成|改为|调到|改到|改|用|设为|为|是|看|取)?(\d+)",
            [5, 10],
            "双差事后窗口可选 5 或 10 个交易日。",
        ),
        (
            "bandwidth",
            r"带宽(?:换成|改成|改为|改到|改|用|设为|为|取)?(\d+)",
            [10, 15, 20],
            "断点单侧带宽可选 10、15 或 20 个交易日。",
        ),
    ):
        found = re.search(pattern, DATES_PATTERN.sub("", text), re.IGNORECASE)
        if key == "post" and not found and "带宽" not in text:
            found = re.search(
                r"(?:改成|改为|换成|换到|改到|换用|换|看|用)(\d+)个?(?:交易日|天|日)(?:的)?(?:窗口|呢|[？?]|$)|(?<![近\d])(\d+)个?(?:交易日|天|日)(?:的)?窗口",
                text,
            )
        if found:
            value = int(next(v for v in found.groups() if v))
            if value not in allowed:
                raise ValueError(hint)
            p[key] = value
    if cutoff_change is not None:
        p["cutoff"] = cutoff_change
    stage = re.search(r"第(\d+)个?(?:交易)?日|T\+(\d+)", text, re.IGNORECASE)
    if re.search("下一步|下一个阶段|再推进", text) and not stage:
        p["stage"] = next(
            (
                v
                for v in (base["post"] - 1, base["bandwidth"] - 1, 19)
                if v > base["stage"]
            ),
            19,
        )
    elif stage:
        start = int(stage[1]) - 1 if stage[1] else int(stage[2])
        if start not in (0, 4, 9, 14, 19):
            raise ValueError("可回放第 1、5、10、15、20 个交易日。")
        p["stage"] = start
    elif re.search("首日|当天|当日|只看事件日|只看事件那天", text):
        p["stage"] = 0
    elif not req.get("selection") and (
        p["post"] != base["post"]
        or p["bandwidth"] != base["bandwidth"]
        or re.search("完整|全流程|推进|全部|收齐", text)
    ):
        p["stage"] = p["bandwidth"] - 1
    elif not req.get("selection") and not (
        explicit or re.search("九二四|金融委|春节|今天|最新|最近", text)
    ):
        p["stage"] = base["stage"]
    if req.get("selection"):
        # An explicit historical search must never move an observation cutoff past the search end.
        days = calendar()
        available = days.index(req["selection"]["end"]) - days.index(p["event"])
        p["stage"] = max(
            k for k in (0, 4, 9, 14, 19) if k <= min(p["stage"], available)
        )
    p["view"] = (
        "predict"
        if route == "future"
        else "radar"
        if route in ("scan", "signal", "analog")
        else "work"
    )
    if (
        route == "future"
        and focus
        and not explicit
        and not req.get("selection")
        and not re.search("今天|最新|当前收盘|九二四|春节|金融委", text)
        and re.search(r"(?:最近|近|过去)252(?:次|天|个?交易日)", text)
    ):
        # The 252 validation targets are relative to the selected close, not the end of the file.
        p["event"] = base["event"]
    if route == "scan":
        p["direction"] = (
            "down"
            if re.search("跌", text)
            else "up"
            if re.search("涨", text)
            else base["direction"]
            if cutoff_change is not None and "全部" not in text
            else "all"
        )
    tasks = list(ROUTES[route])
    from . import taskplan as _taskplan
    method_banned, method_only = _taskplan.method_controls(text)
    tasks = [t for t in tasks if t not in method_banned]
    if method_only:
        tasks = [t for t in tasks if t in method_only]
    if not tasks:
        raise ValueError("已按你的要求排除全部方法，请至少保留一种分析。")
    if "selection" in req and "radar" not in tasks:
        tasks.insert(0, "radar")
    p = params(p)
    days = calendar()
    end = (
        days[min(days.index(p["event"]) + p["stage"], len(days) - 1)]
        if any(k in tasks for k in ("did", "baseline", "rdit"))
        else p["event"]
    )
    focus = focus if route == "future" else None
    if focus and not re.search(r"窗口|事后|双差|DID", text, re.I):
        p["post"] = base["post"]
    return dict(
        params=p,
        as_of=end,
        at_end=end == days[-1],
        previous_cutoff=base["cutoff"] if p["cutoff"] != base["cutoff"] else None,
        intent=route,
        forecast_focus=focus,
        title={
            "accuracy": "检查预测准确率",
            "range": "核对五日区间",
            "scores": "解释模型评分",
        }.get(focus, TASKS[route]),
        tasks=tasks,
        mode=mode,
        lead_api=lead_api,
        reason=reason,
        selection=req.get("selection"),
    )


def run_team(
    question,
    raw,
    previous=None,
    use_model=False,
    selected=False,
    models=None,
    last_topic=None, history=None, free_chat=False,
):
    """Yield observations as they happen. Replays use these recorded events, never invented delays."""
    models = models or {}
    origin = perf_counter()

    def elapsed():
        return round((perf_counter() - origin) * 1000, 1)

    yield dict(type="start", at=0)
    try:
        valid = isinstance(question, str) and question.strip() and len(question) <= (1200 if free_chat else 200)
        if free_chat and not valid:
            raise ValueError("自由对话请输入 1 至 1200 字。")
        if valid and free_chat:
            yield dict(type="message", **dialogue.chat(question, history, models.get("lead")), at=elapsed())
            return
        guidance = conversation.guide(question, raw, previous, last_topic)
        if guidance:
            yield dict(type="message", **guidance, at=elapsed())
            return
        question = conversation.followup(question, previous, last_topic)
        info = prepare(question, raw, previous, use_model, lead=models.get("lead"))
        if "message" in info:
            yield dict(type="message", **info["message"], at=elapsed())
            return
    except (TypeError, ValueError) as exc:
        if valid and str(exc).startswith("这句话我没理解清楚") and not models.get("lead"):
            yield dict(type="message", **dialogue.chat(question, history), at=elapsed())
            return
        options = re.findall(r"20\d\d-\d\d-\d\d", str(exc))
        examples = (
            [f"复盘 {day}" for day in options[1:]] if len(options) == 3 else STARTERS
        )
        yield dict(
            type="message",
            title="补充研究条件",
            answer=str(exc),
            suggestions=examples,
            actions=["help"],
            at=elapsed(),
        )
        return
    yield from execute_plan(info, raw, selected, models, elapsed)


def execute_plan(info, raw, selected, models, elapsed):
    """Execute a validated set of members without re-parsing the original wording."""
    p = info["params"]
    report = info.get("report")
    info["selected"] = not report and bool(
        info["selection"] or (selected and raw.get("event") == p["event"])
    )
    tasks = info["tasks"]
    info["member_models"] = {
        k: model_tasks.describe(models[k], "selected") for k in tasks if k in models
    }
    yield dict(type="plan", **info, at=elapsed())
    results, pending, timing = {}, {}, {}
    q = Queue()

    def emit(key, state, payload):
        now = elapsed()
        if state == "start":
            timing[key] = now
        q.put((key, state, payload, now, round(now - timing.get(key, now), 1)))

    def single(key):
        emit(key, "start", None)
        if key == "radar":
            data = scan(p["control"], p["event"], p["cutoff"], p["direction"])
        else:
            data = predict(p["control"], p["event"])
        emit(key, "done", data)

    def execute(group):
        try:
            if report:
                for key in group:
                    emit(key, "start", None)
                    emit(key, "done", team_research.evidence(info, key))
            elif group[0] in ("forecast", "radar"):
                single(group[0])
            else:
                r = explore(
                    p["event"],
                    info["as_of"],
                    p["treated"],
                    p["control"],
                    p["outcome"],
                    p["post"],
                    p["bandwidth"],
                    only=set(group),
                    on_step=emit,
                    gap_only=info.get("intent") == "gap",
                )
                q.put(
                    (
                        "research",
                        {
                            "windows": r["windows"],
                            "gap": r["gap_rdit"],
                            "source": r["data_info"]["source"],
                        },
                    )
                )
        except Exception as exc:
            msg = (
                str(exc)
                if isinstance(exc, ValueError)
                else "本地计算异常，请检查行情后重试。"
            )
            q.put(("error", group, msg, elapsed()))
        finally:
            q.put(("end",))

    def explain_member(key, evidence, done):
        # Separate pool: a slow explanation never holds a shared local estimate
        # or prevents the dependent placebo calculation.
        try:
            api, interpretation = model_tasks.explain(models[key], key, evidence, p)
            done["api"] = api
            if interpretation:
                done["interpretation"] = interpretation
        except Exception:
            done["api"] = model_tasks.describe(
                models[key], "fallback", reason="解读失败，保留本地结果"
            )
        finally:
            done["at"] = elapsed()
            done["ms"] = round(done["at"] - timing[key], 1)
            q.put(("interpreted", done))

    groups = [[k] for k in tasks if k in ("radar", "forecast")]
    subset = [k for k in tasks if k not in ("radar", "forecast")]
    if subset:
        groups.append(subset)
    jobs = [POOL.submit(execute, group) for group in groups]
    count = len(jobs)
    extra = {}
    try:
        while count:
            packet = q.get()
            if packet[0] == "end":
                count -= 1
            elif packet[0] == "interpreted":
                count -= 1
                yield packet[1]
            elif packet[0] == "research":
                extra = packet[1]
            elif packet[0] == "error":
                for key in packet[1]:
                    if key not in results and key not in pending:
                        pending[key] = packet[2]
                        yield dict(
                            type="step",
                            key=key,
                            state="pending",
                            summary=packet[2],
                            at=packet[3],
                        )
            else:
                key, state, data, at, ms = packet
                event = dict(type="step", key=key, state=state, at=at, ms=ms)
                if state == "done":
                    results[key] = data
                    event["evidence"] = {k: data[k] for k in FIELDS}
                    # Keep the seven-field evidence intact. The optional fit travels with its own step.
                    if key == "forecast" and "explanation" in data:
                        event["explanation"] = data["explanation"]
                    event["summary"] = (
                        team_research.summary(info, key)
                        if report
                        else brief(key, data["metrics"], p)
                    )
                    if key in models:
                        yield dict(
                            type="step",
                            key=key,
                            state="interpreting",
                            at=at,
                            ms=ms,
                            summary=models[key].label + " 正在解读本地结果",
                            api=model_tasks.describe(models[key], "running"),
                        )
                        jobs.append(MODEL_POOL.submit(explain_member, key, data, event))
                        count += 1
                        continue
                if state == "pending":
                    pending[key] = data
                    event["summary"] = data
                yield event
    finally:
        for job in jobs:
            job.cancel()
    yield dict(
        type="answer",
        **(
            team_research.answer(info)
            if report
            else compose(info, results, pending, extra)
        ),
        suggestions=team_research.followups(info)
        if report
        else followups(info, results, pending),
        extra=extra,
        at=elapsed(),
    )
