"""Normalize Chinese tasks. Dates, bans and security identities always outrank model guesses."""

from datetime import date
import re
from . import discovery_intent as di
from . import macro
from .market_data import ALIASES, resolve_symbol, frame_symbol, LOCAL
from .engines import ALLOWED

EVENTS = {
    "九二四": "2024-09-24",
    "924政策": "2024-09-24",
    "金融委": "2022-03-16",
    "春节复市": "2020-02-03",
    "春节后复市": "2020-02-03",
}
QUANT = {
    "factor_regression": ("risk_free", "hac_lags"),
    "portfolio": ("weights",),
    "rolling": ("window",),
}
MARKET = {"correlation", "risk", "prices", "chart", "extreme", "event_study", *QUANT}
FACTOR = r"(?<![a-z])(?:Beta|Alpha|CAPM)(?![a-z])|贝塔|阿尔法|[αβ]|跟踪误差|信息比率|市场模型回归"
ROLLING = r"滚动.{0,12}(?:波动|风险|标准差)|波动率.{0,10}滚动"
PORTFOLIO = r"投资组合|资产组合|组合(?:的)?(?:风险|收益|回撤|表现|波动|净值|夏普|分析|最大|年化)|风险贡献|波动贡献|等权|权重|配比|配置比例|按.{1,20}配置"
MEMBERS = {"did", "rdit", "placebo", "baseline", "forecast", "radar"}
NO = r"(?:不要|不用|无需|不必|别|不做|不需要|排除|禁止|取消|去掉|不含|不看|不想|不要再)(?:做|进行|再|计算|看|使用|给出|调用|提供|任何|走势|结果)*"
SYMBOL = re.compile(
    r"(?<![a-z0-9])(?:(?:sh|sz|bj)\.?)?\d{6}(?:\.(?:sh|sz|bj))?(?![0-9])|"
    + "|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True))),
    re.I,
)
FORBID = {
    "forecast": r"预测|预判",
    "chart": r"画图|绘图|图表|曲线|图",
    "did": r"双差|双重差分|DID",
    "iv": r"工具变量|2SLS|(?<![a-z])IV(?![a-z])",
    "rdit": r"时间断点|断点|RDiT",
    "placebo": "安慰剂",
    "risk": "风险|波动率|回撤",
    "correlation": "相关性|相关系数",
    "portfolio": "组合(?:风险)?|投资组合|风险贡献",
    "rolling": "滚动(?:波动率)?",
    "factor_regression": FACTOR,
}
METHOD_PATTERNS = {
    "forecast": r"预测|预判",
    "did": r"双差|双重差分|DID",
    "rdit": r"时间断点|断点|RDiT|RDD",
    "placebo": "安慰剂",
    "baseline": r"基线|事前趋势",
    "radar": r"异动|扫描|雷达",
}


def method_controls(text):
    """Honor explicit method exclusions and 只做/只看 restrictions in one clause."""
    banned, only = set(), set()
    negative = re.compile(NO + r"[^。；;!?！？，,]*", re.I)
    spans = []
    for m in negative.finditer(text):
        spans.append((m.start(), m.end()))
        for key, pattern in METHOD_PATTERNS.items():
            if re.search(pattern, m.group(0), re.I):
                banned.add(key)
    positive = re.compile(
        r"(?:只|仅)(?:要|需|做|看|算|计算)?(?:做|看|算|计算)?([^。；;!?！？，,]*)", re.I
    )
    for m in positive.finditer(text):
        if any(a <= m.start() < b for a, b in spans):
            continue
        found = {k for k, pattern in METHOD_PATTERNS.items() if re.search(pattern, m.group(1), re.I)}
        if found:
            only |= found
    return banned, only
CONCEPTS = [
    (
        r"滚动.{0,8}(?:波动|标准差)",
        "滚动波动率在每个交易日用最近一段日收益的样本标准差衡量风险。这里默认用 20 日窗口，乘 √252 年化。",
    ),
    (
        r"投资组合|资产组合|组合风险|风险贡献|波动贡献",
        "投资组合是按一定权重持有的多项资产。组合波动取决于持仓权重、各标的波动及彼此协方差。具有对冲作用的持仓对组合波动的贡献可以为负。",
    ),
    (
        r"跟踪误差|信息比率",
        "跟踪误差衡量标的和基准日收益之差的波动。信息比率用年化平均收益差除以年化跟踪误差。",
    ),
    (
        FACTOR,
        "市场模型用基准超额收益解释标的超额收益。Beta 是回归斜率，衡量标的对基准变化的敏感度。Alpha 是截距，不能单凭历史截距认定投资能力。",
    ),
    (
        r"大盘(?!股)",
        "大盘通常指整体股市的走势。A 股语境中常用上证综指观察沪市，用沪深300观察沪深两市大盘股。这里默认用上证综指代表大盘，提问时也可直接指定其他指数。",
    ),
    (
        r"双重差分|双差|DID",
        "双重差分比较两组在前后的变化。先算各自事后均值减事前均值，再用第一组变化减第二组变化。因果解释需要可信的平行趋势等假设。",
    ),
    (
        r"相关",
        "收益相关性衡量两列同期收益的线性联动。接近 1 表示同向，接近 −1 表示反向，不能据此确认因果。",
    ),
    (r"回撤", "最大回撤衡量从先前最高点到随后低点的最大跌幅，须保留交易日顺序。"),
    (
        r"波动",
        "波动率衡量收益分布的离散程度。这里用日简单收益的样本标准差乘 √252 估计年化波动。",
    ),
    (
        r"时间断点|RDiT",
        "时间断点在事件分界两侧分别拟合局部趋势，估计分界处的跳跃。同期消息和序列相关都会影响判断。",
    ),
    (
        r"RDD|断点|阈值",
        "阈值断点回归比较资格线附近的个体。需要核实规则、评分是否可操纵，以及跨过门槛时实际处理概率的变化。",
    ),
    (
        r"工具变量|(?<![A-Za-z])IV(?![A-Za-z])|2SLS",
        "工具变量借助外部变化识别内生变量的作用。需论证相关性、独立性和排除限制，第一阶段强度不能单独证明工具有效。",
    ),
    (
        r"安慰剂",
        "安慰剂检验把相同研究方法应用于理论上没有该干预的日期或对象，检查类似结果是否普遍。",
    ),
    (
        r"平行趋势",
        "平行趋势指如果没有干预，两组结果本应呈现相同的平均变化趋势。事前检验不显著不能证明这一假设。",
    ),
    (r"夏普", "夏普比率用平均超额收益除以其标准差，比较单位波动对应的历史超额收益。"),
    (
        r"异常收益|CAR",
        "异常收益是实际收益与模型正常收益之差。对事件期内的异常收益加总可得到 CAR，不能单凭 CAR 归因。",
    ),
    (
        r"净利率|ROE|净资产收益率",
        "销售净利率等于净利润除以营业收入，净资产收益率用净利润除以平均净资产。请保证期间、单位和合并口径一致。",
    ),
    (
        r"收益率",
        "简单收益率等于期末价格除以期初价格再减一。这里的区间收益以首个交易日的前收盘为起点，是否含分红取决于报价口径。",
    ),
    (
        r"股票指数|股指",
        "股票指数按选样、权重和调整规则，把一篮子股票的价格变化汇总为点位。比较时应区分价格指数和全收益指数。",
    ),
    (
        r"股票",
        "股票代表对公司的一份所有权。投资者的回报可能来自股价变化和分红，也可能发生亏损。",
    ),
    (
        r"债券",
        "债券是约定还本付息条件的债务凭证。价格受市场利率、期限、信用和流动性等因素影响。",
    ),
    (
        r"基金",
        "基金将投资者的资金集中，按约定策略投资于资产组合。净值反映扣除负债后每份基金的资产价值。",
    ),
]
RD_TEXT = (
    "可以先评估阈值断点回归（RDD）。请核对评分门槛是否决定实际处理，或仅改变获得处理的概率。"
    "前者可用清晰断点，后者需要模糊断点设计。要有阈值两侧的评分、处理状态、结果和可比样本，排查操纵和其他同步规则。"
    "本版上传工具支持清晰断点，不能用一个交易日期替代评分。"
)
EXAMPLES = [
    "比较最近60个交易日沪深300和创业板指的波动率和相关性，再画图",
    "九二四后创业板指比沪深300放量更多吗？",
    "2025年7月有没有异常事件",
]


def _reply(kind, text):
    return dict(kind=kind, text=text, steps=[], codes=[])


def design_advice(q):
    """Rank by the assignment mechanism described by the user, not an observed effect."""
    if re.search("评分|资格线|门槛|分数线|资格阈值|达到.{0,6}分", q):
        return RD_TEXT
    if re.search("实验组|处理组|对照组|未受影响|试点|非试点|分批实施|受影响企业", q):
        return (
            "先评估双重差分（DID）。请明确干预前后时点、处理组和未受影响的可比对照组，"
            "核查事前趋势及同期差异冲击。分批实施需按处理时间分组，不能直接套用本版的两期估计。"
        )
    if re.search("反向因果|内生性|外生工具|工具强度|排除限制|外生变化", q):
        return (
            "可以评估工具变量（IV）。先论证工具如何改变内生变量、为何独立于未观测冲击、"
            "为何不通过其他渠道影响结果。缺乏可信工具时仅报告相关和敏感性分析。"
        )
    if re.search("只有.{0,12}(时间|日期|股价|指数|行情)|事件日期", q):
        return (
            "只有事件日期和行情，可先估计正常收益，再检查异常收益 AR 和累计异常收益 CAR。"
            "时间断点可描述局部跳跃。缺少外部对照或分配规则时，无法单独识别政策净效应。"
        )
    return (
        "先问干预是怎样分配的。存在可比处理组和对照组且有前后观测，可评估 DID。"
        "按事先规定的评分门槛分配，可评估 RDD。存在内生性且有可信外部工具，才考虑 IV。"
        "若只有事件日期和行情，可以先做异常收益研究。请补充干预规则、比较对象和结果指标。"
    )


def clean_memory(mem):
    if not isinstance(mem, dict):
        return {}
    out = {}
    for k in ("event", "start", "end"):
        if di.valid_day(mem.get(k)):
            out[k] = mem[k]
    for k in ("days", "post", "stage", "bandwidth", "cutoff", "window", "hac_lags"):
        if type(mem.get(k)) is int and 0 <= mem[k] <= 4000:
            out[k] = mem[k]
    for k in ("codes", "steps", "bans"):
        a = mem.get(k)
        if isinstance(a, list) and all(isinstance(s, str) and len(s) < 24 for s in a):
            out[k] = [s for s in a[:15] if k == "codes" or s in ALLOWED or s in QUANT]
    if type(mem.get("risk_free")) in (float, int) and -1 < mem["risk_free"] <= 1:
        out["risk_free"] = mem["risk_free"]
    weights = mem.get("weights")
    if isinstance(weights, dict) and out.get("codes") and set(weights) == set(out["codes"]):
        weights = [weights[c] for c in out["codes"]]
    if (
        isinstance(weights, list)
        and len(weights) == len(out.get("codes", []))
        and all(type(w) in (int, float) and 0 <= w <= 1 for w in weights)
        and abs(sum(weights) - 1) <= 1e-8
    ):
        out["weights"] = weights[:]
    for k in ("kind", "metric", "outcome", "focus", "fingerprint", "topic"):
        if isinstance(mem.get(k), str) and re.fullmatch(r"[\w.-]{1,40}", mem[k]):
            out[k] = mem[k]
    return out


def _dates(q):
    found = [(q.index(k), v) for k, v in EVENTS.items() if k in q]
    for m in di.DAY.finditer(q):
        found.append(
            (
                m.start(),
                (date.fromisoformat(m[4]) if m[4] else date(int(m[1]), int(m[2]), int(m[3]))).isoformat(),
            )
        )
    return list(dict.fromkeys(v for _, v in sorted(found)))


def _replace_role(q, prior, codes):
    """Change one named role without reversing the other side of the comparison."""
    if len(prior) != 2:
        return None
    if len(codes) == 2 and codes[0] in prior and re.search(
        "标的(?:换成|改成|换为|改为)标的", SYMBOL.sub("标的", q)
    ):
        slot = prior.index(codes[0])
    elif len(codes) == 1 and re.search("对照|基准|比较组|第[二2](?:组|只|个)", q):
        slot = 1
    elif len(codes) == 1 and re.search("处理组|研究对象|第[一1](?:组|只|个)", q):
        slot = 0
    else:
        return None
    pair = prior[:]
    pair[slot] = codes[-1]
    if pair[0] == pair[1]:
        raise ValueError("处理组和对照组不能相同，请指定另一个比较对象。")
    return pair


_OBSERVATION = re.compile(r"第(\d+|[一二两三四五六七八九十]{1,3})(?:个|次)?(?:交易日|收盘|日|天)")
_SESSION = r"个?(?:交易日|日|天)"
_SEPARATOR = r"[、和与及,/+]"


def post_windows(text):
    """Read ordered DID horizons, excluding observation dates, pre-periods and bandwidths."""
    safe = SYMBOL.sub("股", di.DAY.sub("日期", di.normalized(text)))
    safe = _OBSERVATION.sub("观察日", safe)
    safe = re.sub(r"([五十])(?=个?" + _SEPARATOR + ")", lambda m: str(di._number(m[1])), safe)
    safe = re.sub(
        r"(?:事前|事件前|单侧|带宽|最近|过去|前(?=20))(?:窗口)?(?:为|取|改为|改成)?\d+(?:" + _SESSION + ")?",
        "其他条件", safe,
    )
    pair = r"\d+" + _SEPARATOR + r"\d+"
    safe = re.sub(r"((?:窗口|事后)(?:选|取|为|改为|改成)?(?:" + pair + r"|\d+))(?=$|[,。])", r"\1日", safe)
    safe = re.sub(r"(" + pair + r")(?=(?:两个|两种|两个交易日)?窗口)", r"\1日", safe)
    safe = re.sub(r"\d+" + _SESSION + r"(?:窗口)?(?:改为|改成|换为|换成|延长至|缩短到)(?=\d)", "", safe)
    group = re.compile(
        r"(?<!\d)(?:\d+个?(?:交易日|日|天)?" + _SEPARATOR + r")*\d+" + _SESSION
    )
    return list(dict.fromkeys(int(n) for m in group.finditer(safe) for n in re.findall(r"\d+", m[0])))


def post_window(text):
    windows = post_windows(text)
    return windows[0] if windows else None


def observation_limit(text):
    """A date explicitly attached to a cutoff. Never infer it from the event itself."""
    q = di.normalized(text)
    match = re.search(
        r"(?:截至|截止|只到|观察至|观察到|继续到|不晚于|站在)(?:日期|日|时点)?(?:到|至|为|是|改成|改为)?[:：]?",
        q,
    )
    if match and (date_match := di.DAY.match(q, match.end())):
        return _dates(date_match[0])[0]
    return None


def event_outcome(text):
    # The last explicit measure edit wins; never let an earlier metric hide it.
    for clause in reversed(re.split("改成|改为|换成|改用|换为|换用", text)):
        if re.search("收益|涨跌|价格|回报", clause):
            return "return"
        if re.search("放量|成交量|交易量|量能", clause):
            return "volume"
    return None


def event_order(q, codes):
    """A named control or benchmark takes precedence over the order of mention."""
    first = SYMBOL.search(q)
    if first and len(codes) == 2 and (
        re.search(r"(?:对照组?|基准)(?:为|是|用|选|:)?$", q[:first.start()])
        or re.match(r"(?:作为|作|为)(?:对照|基准)", q[first.end():])
    ):
        return codes[::-1]
    return codes


def _symbols(q, hints, online):
    text = di.DAY.sub("", q)
    matches = [(m.start(), m[0]) for m in SYMBOL.finditer(text)]
    for word in hints.get("symbols", []):
        if macro.GENERAL.fullmatch(word) or word in (
            "中国股市",
            "国内股票市场",
            "A股市场",
            "国内市场",
            "上证大盘",
            "上海股市",
            "市场指数",
            "股票指数",
        ):
            continue
        if word in text and not any(i <= text.index(word) < i + len(name) for i, name in matches):
            matches.append((text.index(word), word))
    for m in di._ISSUER.finditer(text):
        word = di._LEAD.sub("", m[0])
        if not word or any(word in name or name in word for _, name in matches):
            continue
        if not re.search(
            "市场|政策|什么|信用|投资|美国|如何|分析|金融|人民银行|中央银行|世界银行",
            word,
        ):
            matches.append((m.start(), word))
    return list(
        dict.fromkeys(
            resolve_symbol(v, online) for _, v in sorted(matches) if not macro.GENERAL.fullmatch(v)
        )
    )


def _rolling_window(text):
    """Separate the rolling lookback from the requested analysis interval."""
    period = r"(\d+)个?(?:交易日|天|日)"
    for pattern in (
        r"(?:滚动(?:波动率|风险)?(?:的)?(?:窗口)?|窗口)(?:长度|期)?(?:设为|设成|为|取|用|改成|改为|=|:)?(\d+)(?:个?(?:交易日|天|日))?",
        r"(?:使用|采用|用|按|以)" + period + r"(?:为|作为)?(?:滚动)?窗口",
        r"(?<!\d)(?<!近)(?<!过去)" + period + r"(?:的)?滚动",
    ):
        m = re.search(pattern, text)
        if m:
            return int(m[1]), text[: m.start()] + text[m.end() :]
    return None, text


def _portfolio_weights(q, codes, previous):
    """Explicit weights must be fully resolved. Never silently normalize a bad sum."""
    text = SYMBOL.sub("股", di.DAY.sub("", q))
    text = di.YEAR.sub("", di.MONTH.sub("", text))
    text = re.sub(
        r"\d+个?(?:交易日|日|周|天|年)|95%(?=置信|VaR)|(?:VaR|置信度|置信水平)(?:为)?95%",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"无风险利率(?:取|为|是|按|=|:)?[-+]?\d+(?:\.\d+)?%?", "", text)
    numbers = r"(?:\d+(?:\.\d+)?|\.\d+)"
    pct = re.findall(r"([-+]?" + numbers + r")%", text)
    tenths = re.findall(r"([零一二两三四五六七八九十\d])成", text)
    ratio = re.search(r"(?<![\d.-])" + numbers + r"(?:(?:比|:|/)" + numbers + r")+", text)
    decimals = re.findall(r"(?<![\d.])[-+]?(?:0?\.\d+|1\.0+)(?![\d.%])", text)
    equal = bool(re.search("等权|各半|均分|平均分配", text))
    invalid = "请按标的顺序给出完整的非负组合权重，合计为 100%，例如“沪深300占60%，创业板指占40%”。"
    if re.search(
        r"不(?:要|按|是|用)?等权|市值加权|风险平价|最优权重|动态权重|不再平衡|买入持有|最小方差|优化权重|最优组合|按[周月季年]再平衡",
        text,
    ):
        raise ValueError("组合工具支持给定固定权重或等权、按日再平衡。请明确目标权重和再平衡方式。")
    units = re.search(
        r"(?:权重|比例|配比)(?:分别)?(?:为|是|=|:)?\[?(\d+(?:[,、和及]\d+)+)(?![\d.])",
        text,
    )
    if pct:
        weights = [float(x) / 100 for x in pct]
    elif tenths:
        weights = [(int(x) if x.isdigit() else di._number(x)) / 10 for x in tenths]
    elif ratio:
        parts = [float(x) for x in re.split(r"比|:|/", ratio[0])]
        if not sum(parts):
            raise ValueError(invalid)
        weights = [v / sum(parts) for v in parts]
    elif decimals:
        weights = [float(x) for x in decimals]
    elif units:
        weights = [int(x) for x in re.split("[,、和及]", units[1])]
        if sum(weights) == 100:
            weights = [w / 100 for w in weights]
    elif equal:
        return None
    elif re.search(
        r"权重|配比|比例|分配|几成|成仓|加权|配置|仓位|[一二三四六七八九五]{2}开|\d|百分之|六四|三七|七三|四六",
        text,
    ):
        raise ValueError(invalid)
    elif previous.get("weights"):
        old = dict(zip(previous["codes"], previous["weights"]))
        if set(old) != set(codes):
            raise ValueError(invalid)
        return [old[c] for c in codes]
    else:
        return None
    if (
        len(weights) != len(codes)
        or any(not 0 <= x <= 1 for x in weights)
        or not abs(sum(weights) - 1) <= 1e-8
        or equal
        and max(weights) - min(weights) > 1e-8
    ):
        raise ValueError(invalid)
    mentions = [resolve_symbol(m[0]) for m in SYMBOL.finditer(di.DAY.sub("", q))]
    if len(mentions) > len(codes):
        ordered = mentions[-len(codes) :]
        if set(ordered) != set(codes):
            raise ValueError(invalid)
        by_code = dict(zip(ordered, weights))
        return [by_code[c] for c in codes]
    return weights


def _factor_order(q, codes):
    """Return dependent asset first, explicit benchmark second."""
    if len(codes) != 2:
        raise ValueError("请给出两个标的，例如“以沪深300为基准估计创业板指近120日的 Beta”。")
    benchmarks, relative = set(), set()
    for m in re.finditer(SYMBOL.pattern + r"|大盘(?!股)", q, re.I):
        left, right = q[: m.start()], q[m.end() :]
        code = macro.PROXY if m[0] == "大盘" else resolve_symbol(m[0])
        if re.match(
            r"(?:指数)?(?:的?收益率)?(?:作[为]?|为|是|当作|当成|做)(?:市场指数|市场|比较|业绩)?(?:基准|自变量|解释变量)",
            right,
        ) or re.search(r"基准(?:指数)?(?:为|是|选|用|取|改成|改为|:|=)?$", left):
            benchmarks.add(code)
        elif re.search(r"(?:相对(?:于)?|相较(?:于)?)$", left) or (
            left.endswith("对") and not left.endswith("针对") and SYMBOL.search(left)
        ):
            relative.add(code)
    benchmarks = benchmarks or relative
    if len(benchmarks) > 1 or benchmarks - set(codes):
        raise ValueError("请明确唯一的回归基准。")
    if codes[0] in benchmarks:
        return codes[::-1]
    return codes


def event_stage(q):
    """Last observed close as a zero-based offset, shared by both planners."""
    if re.search("当天|当日|事件日收盘|只看首日|站在.{0,12}收盘|截至事件日|只看事件日", q):
        return 0
    match = re.search(r"第(\d+|[一二两三四五六七八九十]{1,3})个?(?:交易日|收盘)", q)
    if match:
        day = int(match[1]) if match[1].isdigit() else di._number(match[1])
        if not 1 <= day <= 20:
            raise ValueError("事件研究的观察日须介于第 1 至第 20 个交易日。")
        return day - 1
    return None


def prepare(q, previous, hint, frame, online):
    q = re.sub(
        r"([一二两三四五六七八九])百([零一二三四五六七八九十]{0,3})(?=个?(?:交易日|日|天))",
        lambda m: str(100 * di.DIGITS[m[1]] + (di._number(m[2]) if m[2] else 0)),
        q,
    )
    q = di.normalized(q).replace("交易量", "成交量")
    q = re.sub(r"(?<=\d)(?=20\d{2}(?:年|[-./]\d))", ",", q)
    q = re.sub(r"(?<=\d)(?=去年|今年|前年|上月|本月)", ",", q)

    def has(pat):
        return bool(re.search(pat, q, re.I))

    intention = hint.get("intent")
    factor, rolling = has(FACTOR), has(ROLLING)
    portfolio = (
        has(PORTFOLIO)
        or (has("组合") and (frame is not None or SYMBOL.search(q) is not None))
        or bool(
            re.search(
                r"按\d+(?:\.\d+)?[比:/]\d+|\d%.*\d%.*(?:回撤|波动|收益|风险)",
                di.DAY.sub("", q),
            )
        )
    )
    quant = factor or rolling or portfolio
    if not q:
        return _reply("clarify", "请写出要研究的金融问题。")
    if has(r"(?<!\d)19\d{2}(?:年|[-./])"):
        return _reply("unavailable", "本版自然语言日期支持 2000 年以后的研究。请核对样本区间。")
    if has(r"写.{0,12}(诗|小说|作文|笑话)|编.{0,10}(故事|笑话)|给我.{0,8}菜谱"):
        return _reply(
            "unrelated",
            "我只能帮助分析金融问题。例如，可以比较股指回撤或研究市场事件。",
        )
    if has("^(你好|您好|hi|hello|帮助|你是谁|你能做什么|使用说明|功能介绍|能做什么)$"):
        return _reply(
            "help",
            "我可以分析沪深证券行情、比较风险和联动、复盘市场事件，也能检查上传数据适合哪种因果研究方法。",
        )
    finance = has(
        r"股票|股市|股价|指数|收益|金融|股指|货币|债券|利率|证券|银行|投资|交易|财务|财报|政策|涨跌|量价|放量|回撤|仓位|基金|期货|估值|净利|损益|营收|信贷|信用|融资|贷款|股息|汇率|大盘|A股"
    )
    if (
        has(
            r"天气|气温|下雨|唐诗|写诗|首诗|菜谱|做菜|炒蛋|吃什么|好吃|小说|作文|世界杯|足球|旅游|编程|翻译|作业答案|笑话"
        )
        and not finance
    ):
        return _reply(
            "unrelated",
            "我只能帮助分析金融问题。例如，可以比较两个股指的回撤，或研究政策发布前后的成交量变化。",
        )
    if has("荐股|帮我买|给我下单|该不该买|能不能买|推荐买|值得买|保证收益"):
        return _reply("help", "我能提供历史数据和风险分析，不能代为交易或给出个性化买卖指令。")
    if (
        frame is None
        and not previous
        and has(r"^(帮我|请|请帮我|给我|想|我要)*(分析|研究|看看|算一下|复盘|比较|预测)(一下|下|看看)?$")
    ):
        return _reply(
            "clarify",
            "想分析哪个证券、哪个时期、什么指标？例如“比较沪深300和创业板指近60日回撤”。",
        )
    if (
        previous
        and previous.get("kind") != "macro"
        and has(
            r"^(为什么|为啥|解释一下|这是什么意思|说人话|什么意思|为什么呢|用人话解释|能解释一下吗|详细解释|解释上轮|怎么理解|解释一下结果|这个结果说明什么|总结一下|总结|解释上次结果)$"
        )
    ):
        return _reply("repeat", "")
    value = has("市盈率|市净率|换手率|估值分位|历史估值|估值水平|年末估值")
    financials = has("财报|披露.{0,5}(?:净利润|盈利|净资产收益率|ROE)")
    if (
        (value or financials)
        and frame is None
        and not has(
            "什么是|是什么意思|定义|如何计算|美股|港股|预测|因果|不要查|不看财报|避免联网|不查财报"
        )
    ):
        if not online:
            return _reply(
                "unavailable",
                "估值与已披露财报需要联网。请在金融数据 API 开启联网，选择自动或 BaoStock。",
            )
        symbols = _symbols(q, {}, online)
        if len(symbols) != 1 or not re.fullmatch(r"(?:sh|sz)\d{6}", symbols[0]):
            return _reply("clarify", "估值与财报查询需要一只沪深股票。请提供证券简称或交易所代码。")
        start, end = di.window(q, {})
        if not end:
            end = di._today().isoformat()
        if not start or (start == end and has("分位|当年|年内|截至|财报|披露")):
            start = end[:4] + "-01-01"
        steps = [name for name, need in (("valuation", value), ("statements", financials)) if need]
        return dict(kind="company", codes=symbols, steps=steps, bans=[], start=start, end=end)
    if has(
        r"(?<!美)港股|美股|比特币|以太坊|纳斯达克|英伟达|特斯拉|黄金|期权|期货|美元兑|分钟线|盘中实时|市盈率|市净率|北向资金|换手率|资金流向|分红|ETF|AAPL|TSLA|NVDA"
    ) and not has("什么是|是什么意思|定义|如何计算"):
        return _reply(
            "unavailable",
            "本版以沪深证券日线、研究原表和上传 CSV 为主，缺少该资产或指标的数据。请改用可用的日线指标或提供适配数据。",
        )
    if previous.get("kind") == "macro" and has(
        r"^(?:为什么|为啥|具体说说|详细说说|解释一下|总结一下|总结|什么意思|这个结果说明什么|怎么理解)$"
    ):
        return _reply("repeat", "")
    if frame is None and not quant and macro.requested(q, previous, hint):
        # A broad market label never goes to the security-name resolver. Keep the
        # data request grounded in explicitly named tickers and date phrases.
        securities = _symbols(q, {}, online)
        if not securities and hint.get("symbols"):
            candidates = [
                v
                for v in hint["symbols"]
                if not macro.GENERAL.fullmatch(v)
                and not re.search(
                    r"市场|指数$|宏观|股市|大盘|关税|央行|美联储|会议|政策|经济|政府|A股|中国|美国",
                    v,
                )
            ]
            if candidates and re.search("个股|公司|股票代码|股价", q):
                securities = _symbols(q, {"symbols": candidates}, online)
        return macro.make_plan(q, previous, securities, hint)
    if has(
        "哪种|哪个方法|什么方法|应该用|怎么选|如何选|适合用|怎么识别|如何识别|怎么判断|还是|适合做|研究设计|识别策略|能用.*吗"
    ) and has("因果|政策|影响|干预|效应|DID|RDD|IV|双差|断点|工具变量|内生|试点"):
        return _reply("explain", design_advice(q))
    if has(r"评分|资格线|分数线|达.{0,6}分|门槛.{0,5}分|资格阈值") and frame is None:
        return _reply("explain", RD_TEXT)
    if (quant and has("怎么计算|如何计算|怎么算|^(?:Beta|Alpha|CAPM|β|α|组合风险|滚动波动率)$")) or has(
        "什么是|怎么理解|如何理解|是什么(?!时候|时间|日期|原因|价格)|定义|原理|什么叫|解释一下|如何选择|如何选用|有哪些方法|^(DID|IV|RDD|RDiT|工具变量|双重差分|平行趋势|夏普比率)$"
    ):
        for pattern, text in CONCEPTS:
            if has(pattern):
                return _reply("explain", text)
        if intention == "explain" and hint.get("text") and finance:
            return _reply("explain", hint["text"])
        if has("因果|研究设计|政策效果"):
            return _reply(
                "explain",
                "先明确干预、结果和比较对象。有差异化暴露可评估 DID，有制度评分阈值考虑 RDD，有可信外部工具才评估 IV。仅有时间分界时可描述局部变化。",
            )
        if finance:
            return _reply(
                "unavailable",
                "本地词条暂未覆盖这个金融概念。可以切换模型补充解释，或询问收益率、回撤、波动率等指标。",
            )
    if (
        has("如何分析|怎么分析|如何检验|应该用|用什么方法|能用什么")
        and has("因果|政策|效应|影响|DID|RDD|工具变量")
        and frame is None
    ):
        return _reply("explain", design_advice(q))
    if (
        frame is not None
        and previous
        and previous.get("kind") == "upload"
        and has(r"只解释|不要重算|不重算|无需重算|别重算|勿重算")
    ):
        return _reply("repeat", "")
    signal_file = (
        frame is not None
        and "sp500" in {str(c).lower() for c in frame.columns}
        and (has(FORBID["iv"] + "|两阶段最小二乘") or "iv" in previous.get("steps", []))
    )
    if (
        frame is not None
        and not signal_file
        and not ({"date", "close"} <= set(frame.columns) or any(x in frame for x in ("收盘", "收盘价")))
    ):
        if has(NO + r"(?:工具变量|2SLS|IV|双重差分|双差|DID|断点|阈值|RDD|分析数据|分析这|分析该)"):
            return _reply("clarify", "已排除指定的分析。请说明希望用附件研究哪个结果。")
        methods = [
            k
            for k, pat in (
                ("rd", "断点|阈值|评分|RDD"),
                ("iv", r"工具变量|2SLS|IV"),
                ("did", "双重差分|双差|DID"),
            )
            if has(pat)
        ]
        if not methods:
            if (
                previous.get("kind") == "upload"
                and previous.get("steps")
                and not has(r"重新|新研究|新问题|换一份|另做|重新上传")
                and has(r"上轮|上一轮|刚才|其他条件不变|沿用|继续|仍然|还是|^把|^将")
            ):
                methods = [k for k in previous["steps"] if k in ("rd", "iv", "did")]
        if not methods:
            if quant or has("波动|风险|收益率|回撤|股价|相关性|走势图|涨跌|量比|异动|成交量|财务比率"):
                return _reply(
                    "clarify",
                    "当前附件缺少行情字段。请提供 date、code 和 close 列，或明确指定因果研究方法。",
                )
            if not has("因果|分析|估计|回归|干预|对照组|内生|上传|样本|政策|影响|选择方法|评估"):
                return _reply(
                    "clarify" if finance else "unrelated",
                    "我只能帮助分析金融问题。请说明附件中的干预、结果和想比较的对象。",
                )
            methods = [
                k
                for k, cols in (
                    ("rd", {"running", "y"}),
                    ("iv", {"x", "z", "y"}),
                    ("did", {"treated", "post", "y"}),
                )
                if cols <= set(frame.columns)
            ]
        if len(methods) != 1:
            return _reply(
                "clarify",
                "请指定本次要检查的设计（DID、RDD 或 IV），并按对应示例提供研究字段。",
            )
        return dict(kind="upload", steps=methods, codes=[], bans=[])
    if has("净利润|营业收入|销售净利率|净资产收益率|平均净资产|净利率|ROE|财务比率|净资产|财报分析"):
        return dict(kind="fundamentals", steps=["fundamentals"], codes=[], bans=[])
    dates = _dates(q)
    if len(dates) > 2:
        return _reply("clarify", "请明确一个事件日，或一对起止日期。")
    safe = di.DAY.sub("", q)
    if has(r"上证180|创业板50|沪深3000|中证2000|中证全指|沪深300ETF"):
        return _reply("clarify", "请补充该指数的准确交易所与六位代码，避免混用其他指数。")
    codes = _symbols(q, hint, online and frame is None)
    if (
        len(codes) == 1
        and codes[0] != macro.PROXY
        and has(
            "相对大盘|相对于大盘|与大盘|和大盘|以大盘为基准|大盘为市场基准|大盘相比|大盘作(?:为)?基准"
        )
        and (factor or has("异常收益|相关性|联动|比较|CAR|市场模型"))
    ):
        codes.append(macro.PROXY)
    if (
        not codes
        and macro.BROAD.search(q)
        and frame is None
        and not has("公司|股票代码|个股|某股|这只|这支|港股|美股|期权|期货|异常事件|异动|股市.*政策")
        and has(
            "风险|波动率|收益率|年化|回撤|走势|行情|涨|跌|收盘|表现|怎么样|如何|点位|多少点|看|复盘|分析|^大盘$|最近|去年|今年|近[0-9]"
        )
    ):
        codes = [macro.PROXY]
        if not has("风险|年化|波动率|收益率|回撤|行情|涨跌|涨幅|跌幅|收盘|走势|表现"):
            q += "行情"
    if has("四个指数|全部指数|四大指数|四个股指"):
        codes = list(LOCAL)
    explicit_codes = bool(codes)
    if frame is not None and not signal_file and (not codes or (factor and len(codes) == 1)):
        col = next((k for k in ("code", "代码", "股票代码", "证券代码") if k in frame), None)
        if not col:
            raise ValueError("日线 CSV 需要 code、date、close 列。")
        in_file = list(dict.fromkeys(frame_symbol(c) for c in frame[col].unique()[:9]))
        if not codes:
            if (
                previous.get("fingerprint")
                and has("^(改|再|继续|只|上轮|对调|沿用|窗口|权重|比例|基准|无风险利率)")
                and previous.get("codes")
            ):
                codes = previous["codes"][:]
            else:
                codes = in_file
        elif len(in_file) == 2 and codes[0] in in_file:
            codes.extend(c for c in in_file if c not in codes)
    follow = bool(
        previous
        and (
            has(
                r"^(比如说|比如|例如|那|改|换|再|只|继续|同样|还是|沿用|窗口|观察至|截至|截止|增加|去掉|加上|对调|前面|上次|刚才|把窗口|把区间|把日期|推进|用同一|不要|不做|也算)|呢$|这两只|这两个|这个结论|上轮|相同条件|也画|画出这段"
            )
            or hint.get("follow")
            and not codes
            and not dates
            or (
                set(previous.get("steps", [])) & QUANT.keys() and has("^(窗口|权重|比例|基准|无风险利率)")
            )
        )
    )
    if has("新问题|重新开始|新研究"):
        follow = False
    if (
        follow
        and has("换成|换为|改成")
        and len(codes) == 1
        and len(previous.get("codes", [])) == 2
        and not has("只看|替换第|只算|改看")
    ):
        return _reply("clarify", "上轮有两个标的，请明确新的比较组合，或说“只看”加证券名。")
    if follow and previous.get("fingerprint") and not explicit_codes and previous.get("codes"):
        codes = previous["codes"][:]
    if follow and not codes:
        codes = previous.get("codes", [])[:]
    if follow and has("对调|互换|反过来"):
        codes = codes[::-1]
    if follow and codes and previous.get("codes"):
        try:
            changed_codes = _replace_role(q, previous.get("codes", []), codes)
        except ValueError as exc:
            return _reply("clarify", str(exc))
        if changed_codes:
            codes = changed_codes
    codes = event_order(q, codes)
    banned = {k for k, v in FORBID.items() if has(NO + "(?:" + v + ")")}
    method_banned, method_only = method_controls(q)
    banned |= method_banned
    if follow:
        banned.update(k for k in previous.get("bans", []) if not has(FORBID.get(k, r"(?!)")))
    model_steps = [k for k in hint.get("steps", []) if k not in banned]
    if (
        intention == "unrelated"
        and not codes
        and not finance
        and not dates
        and not follow
        and not quant
        and not has("异常事件|异动|因果|双差|股市")
    ):
        return _reply(
            "unrelated",
            "我只能帮助分析金融问题。例如，你可以比较股指波动率，或复盘政策发布后的市场表现。",
        )
    window, range_text = None, SYMBOL.sub("股", safe) if quant else safe
    if rolling or (follow and "rolling" in previous.get("steps", [])):
        window, range_text = _rolling_window(range_text)
    range_text = di.SHORT_DAY.sub("", range_text)
    range_text = re.sub(r"(?:最大|最小|最高|最低|最厉害|最猛|最狠|最惨|最好|最差)的?1天", "", range_text)
    days_match = re.search(r"(?<!\d)(\d+)个?(?:交易日|日|天)", range_text)
    days = (
        int(days_match[1])
        if days_match
        else 250
        if has("近1年|过去1年|最近1年|近一年|过去一年")
        else None
    )
    if not days and not days_match:
        periods = re.search(r"(?:最近|过去|近)(\d+)个?(月|周|年)", safe)
        if periods:
            days = {"年": 250, "月": 21, "周": 5}[periods[2]] * int(periods[1])
        if has("近半年|最近半年|过去半年"):
            days = 125
    if days is not None and not 1 <= days <= 4000:
        return _reply("clarify", "交易日数量应在 1 到 4000 之间。")
    instant = has(r"当天|当日|事件日收盘|只看首日|站在.{0,12}收盘|截至事件日|只看事件日")
    start = end = event = None
    is_event = has(
        "九二四|924政策|金融委|春节复市|春节后复市|复盘|双差|双重差分|断点|DID|RDD|RDiT|安慰剂|政策|公告|累计异常收益|异常收益|事件研究|CAR|事后|事件日|时间断点|工具变量|原表|两阶段最小二乘|2SLS|(?<![a-z])IV(?![a-z])"
    )
    if (
        len(dates) == 1
        and di.DAY.search(q)
        and re.search(r"(?:到|至|~|—|-)(?:\d{1,2}月)?\d{1,2}[号日]", di.DAY.sub("", q))
    ):
        dates = list(di.window(q, {}))
        if not has("交易日"):
            days = None
    if (
        len(dates) == 1
        and has("至今|到现在|以来|到今天|到目前")
        and not has("双差|DID|断点|复盘|异常收益|CAR")
    ):
        start, end = dates[0], di._today().isoformat()
    elif len(dates) == 2:
        if is_event and has("截至|截止|只到|观察至"):
            event, end = dates
        else:
            start, end = dates
    elif dates:
        if (
            days
            and has(r"(?:起|以后|之后|后)(?:的|共|第|连续)?\d+个?(?:日|天|交易日)")
            and not has("双差|双重差分|DID|复盘|断点|异常收益|CAR|超额收益|政策|放量|安慰剂")
        ):
            return _reply(
                "clarify",
                "请明确事后窗口起止日期，或说明是否含事件当天。例如“2024-09-24 至 2024-09-30 沪深300的累计收益率”。",
            )
        if follow and previous.get("event") and has("截至|截止|只到|观察至|继续到"):
            event, end = previous["event"], dates[0]
        elif is_event or (has("当天|当日|次日|预测") and not days):
            event = dates[0]
        else:
            end = dates[0]
            if not days and not (quant and has("截至|截止|到这天")):
                start = end
    elif not days and (
        di.MONTH.search(q)
        or di.YEAR.search(q)
        or has("今年|去年|前年|上个月|上月|上周|本月|昨天|今天|第.季度|上半年|下半年")
    ):
        start, end = di.window(q, {})
        if not start or not end:
            return _reply("clarify", "请明确起止日期，如 2024-01-01 至 2024-12-31。")
        if has("以来|至今") and start <= di._today().isoformat():
            end = min(end, di._today().isoformat())
    cutoff_date = observation_limit(q)
    cutoff_only = bool(
        cutoff_date
        and len(dates) == 1
        and dates[0] == cutoff_date
        and not has("九二四|金融委|春节|事件|政策|复盘|CAR|异常收益|公告|新闻")
    )
    if cutoff_only:
        event = None
        start = None
        end = cutoff_date
    if start and start > end:
        return _reply("clarify", "起始日期不能晚于截止日期，请核对日期顺序。")
    if follow and not dates and not start:
        event = previous.get("event")
        end = previous.get("end")
        if days is None:
            start = previous.get("start")
            days = previous.get("days")
    p = dict(
        kind="",
        codes=codes,
        steps=[],
        days=days or 60,
        start=start,
        end=end,
        event=event,
        bans=sorted(banned),
    )
    iv_requested = has(FORBID["iv"] + "|两阶段最小二乘") or (
        follow and "iv" in previous.get("steps", []) and not has("DID|双差|断点|安慰剂")
    )
    if iv_requested and not ("iv" in banned):
        stage = event_stage(q)
        if stage is not None:
            p["stage"] = stage
        if signal_file and not codes and event in EVENTS.values():
            p["codes"] = codes = ["399006", "000300"]
    if (
        iv_requested
        and "iv" not in banned
        and (
            frame is not None
            or (event and event not in EVENTS.values())
            or codes
            and codes != ["399006", "000300"]
            or has("重新估计|重估|重算|重新计算|实时|联网")
            or (end and event)
            or "stage" in p
        )
    ):
        if not event or (len(codes) != 2 and not (not codes and event in EVENTS.values())):
            return _reply(
                "clarify",
                "项目 IV 诊断需要事件日和两只证券，或上传含 x、z、y 的研究表。",
            )
        return dict(p, kind="event", steps=["iv"], outcome="return")
    if (iv_requested or has("原表|原论文|三次事件|小组研究")) and frame is None:
        if has(NO + "(?:IV|工具变量|2SLS)"):
            return _reply("clarify", "已排除工具变量分析。请说明希望保留哪一项研究。")
        if not dates and not has("原表|论文|三次事件|小组研究") and not follow:
            return _reply(
                "clarify",
                "请上传含 x、z、y 的 CSV，或指定原表案例（九二四、金融委、春节复市）。IV 需有可信工具，不能只凭相关性选择。",
            )
        return dict(
            p,
            kind="paper",
            steps=["paper"],
            topic="iv" if iv_requested else "compare",
            wide=has("三次|三个|全部|所有") or not event,
        )
    if (
        has(
            r"(?:成交量|量能|放量|交易量|换手).{0,16}(?:导致|影响|引起|推动|带来|使得|造成|驱动|因果|带动|拉动).{0,12}(?:收益|股价|价格|上涨|涨跌|回报|市场|大涨)|量价因果|量对价|先有量|价量因果"
        )
        or intention == "mechanism"
    ):
        return dict(p, kind="mechanism", steps=["paper"] if event in EVENTS.values() else [])
    if has("RDD|阈值断点|断点回归") and not has("时间断点"):
        return _reply("explain", RD_TEXT)
    if (
        has("异常收益|CAR")
        or not factor
        and has("超额收益|市场模型")
        or (not quant and "event_study" in model_steps and has("超出|基准|跑赢|大盘|超额|超越"))
        or (follow and previous.get("steps") == ["event_study"] and has("窗口|天|日|改成|对调"))
    ):
        if has(r"[\[【(]\s*[-−+]?\d+\s*[,，:~至]|事件前\d+日到|事前\d+日"):
            return _reply(
                "clarify",
                "目前异常收益工具从事件当日开始累计，支持 1 到 60 个交易日。请给出含当日的天数。",
            )
        if cutoff_only and has("超额收益|相对收益|收益差") and len(codes) == 2 and days:
            return dict(
                p,
                kind="market",
                event=None,
                start=None,
                end=cutoff_date,
                days=days,
                steps=["factor_regression"],
            )
        if not event and dates and not cutoff_only:
            event = dates[0]
        if not event:
            return _reply("clarify", "请补充事件日期，例如 2024-09-24。")
        if has("以.+为基准") and len(codes) == 2:
            benchmark = _symbols(q.split("为基准")[0].split("以")[-1], {}, False)
            if benchmark and codes[0] == benchmark[0]:
                codes.reverse()
        if len(codes) != 2:
            return _reply(
                "clarify",
                "请说明研究标的和市场基准，例如“以沪深300为基准分析2024-09-24创业板指的累计异常收益”。",
            )
        return dict(
            p,
            kind="market",
            event=event,
            start=None,
            end=end if end != event else None,
            steps=["event_study"],
            post=1
            if instant
            else (int(days_match[1]) if days_match else previous.get("post", 5) if follow else 5),
        )
    if (
        has(
            "异常事件|异动|异常日|异常交易|发生了什么|新闻|大事|事件扫描|异常波动|有何异常|有哪些异常|哪些异常"
        )
        or intention == "scan"
        and not quant
        or (di.TOPIC.search(q) and not dates and not has("影响|因果|DID|双差"))
        or follow
        and previous.get("kind") == "scan"
        and not has("波动率|回撤|相关|双差|预测")
    ):
        if not codes and has(
            "公司|个股|股票|股份|股价|银行|科技|集团|汽[车車]|控股|能源|医药|证券|黄金|电力"
        ):
            return _reply("clarify", "请补充证券代码或精确简称，无法确定对象时不会自动改用指数。")
        return dict(p, kind="scan", steps=["scan"], days=days or 20)
    if (
        has(
            "政策.{0,16}导致|政策.{0,22}引起|政策.{0,20}造成|政策.{0,20}净效应|政策使|因果效应|因果影响|是否导致|是否影响|是否使|因果关系"
        )
        or intention == "causal"
    ):
        return dict(
            p,
            kind="causal",
            outcome="volume" if has("成交量|放量|量能") else "return",
            stage=0 if instant else 4,
            steps=["did"] if event and len(codes) == 2 and "did" not in banned else [],
        )
    if (
        has("预测|下一交易日|次日方向|明天会涨|明日涨跌")
        and "forecast" not in banned
        and not has("完整复盘|复盘并")
    ):
        if not codes:
            return _reply("clarify", "想检验哪个指数、站在哪天收盘做预测？")
        if (
            not (event or end)
            and has("明天|明日|今天|下周|明早|最新|实时")
            and di.calendar()[-1] < di._today().isoformat()
        ):
            return _reply(
                "unavailable",
                f"预测检验依赖本地指数历史，目前只到 {di.calendar()[-1]}。无法据此回答最新走势，请指定历史收盘日复盘。",
            )
        return dict(
            p,
            kind="event",
            event=event or end,
            steps=["forecast"],
            post=5,
            stage=0,
            bandwidth=15,
            outcome="return",
        )
    if has(
        "跌幅最大|涨幅最大|最大跌幅|最大涨幅|成交量最大|放量倍数最大|波动最大|跌得最|涨得最|绝对涨跌幅最大"
    ):
        metric = (
            "multiple"
            if has("放量倍数")
            else "volume"
            if has("成交量最大")
            else "abs"
            if has("绝对|波动最大")
            else "up"
            if has("涨幅|涨得")
            else "down"
        )
        return dict(
            p,
            kind="market",
            steps=["extreme"],
            days=days or 250,
            metric=metric,
            inspect=has("并分析|再分析|并复盘|再复盘|安慰剂|双差|DID"),
            outcome="volume" if has("成交量|放量") else "return",
        )
    event_request = has("双重差分|双差|DID|时间断点|RDiT|安慰剂|完整复盘|相对变化|稳健性|事后窗口") or (
        event and has("复盘|放量|成交量|分化|冲击|影响|比较|谁|政策|回放|九二四|金融委|复市")
    )
    one_day = (
        event
        and instant
        and len(codes) == 1
        and has("收益|涨跌|涨幅|跌幅|收盘")
        and not has("复盘|双差|双重差分|DID|时间断点|RDiT")
    )
    if one_day:
        p.update(event=None, start=event, end=event, days=1)
    if (
        event_request
        or (follow and previous.get("kind") == "event" and not quant)
        or intention == "event"
        and event
        and not start
    ) and not one_day:
        if not event:
            return dict(
                _reply("clarify", "请指明实际交易日或事件名称。双差还需要两个比较对象。"),
                missing="date",
            )
        pre_match = re.search(r"事前(?:窗口)?(?:为|取|改成|改为|是)?(\d+)", safe)
        if pre_match and int(pre_match[1]) != 20:
            return _reply(
                "clarify",
                "项目双差的事前基准固定为 20 个交易日，请确认是否按此口径计算。",
            )
        windows = [w for w in post_windows(safe) if w in (5, 10)]
        post_match = re.search(r"(?:事后|窗口|改成|改为|改用|换成|后)(\d+)个?(?:交易日|日|天)", safe)
        width = re.search(r"带宽(?:单侧|单边)?(?:为|取|改为|改成|是)?(\d+)", safe)
        post = windows[0] if windows else int(post_match[1]) if post_match else previous.get("post", 5) if follow else 5
        bw = int(width[1]) if width else previous.get("bandwidth", 15) if follow else 15
        stage = event_stage(safe)
        if stage is None:
            stage = previous.get("stage", bw - 1) if follow and not width and not dates else bw - 1
        changed_outcome = event_outcome(safe) if has("改成|改为|换成|改用|换用") else None
        outcome = changed_outcome or (
            "return"
            if has("收益|涨跌|价格")
            else "volume"
            if has("放量|成交量")
            else previous.get("outcome", "volume")
            if follow
            else "volume"
        )
        steps = []
        if has("完整复盘|全面复盘|综合复盘"):
            steps = ["radar", "baseline", "did", "rdit", "placebo", "forecast"]
        else:
            if has("双差|双重差分|DID|安慰剂|稳健|放量更多|分化|相对变化"):
                steps.append("did")
            if has("时间断点|RDiT|断点|带宽"):
                steps.append("rdit")
            if has("安慰剂|稳健"):
                steps.append("placebo")
            if has("基线|波动|回撤"):
                steps.append("baseline")
            if has("画图|走势|制图|曲线|图表"):
                steps.append("chart")
            if not steps or steps == ["chart"]:
                steps = (
                    previous["steps"]
                    if follow and previous.get("kind") == "event" and previous.get("steps")
                    else ["baseline", "did", "rdit", "placebo"]
                ) + steps
        if "did" in banned:
            banned.add("placebo")
        steps = [k for k in dict.fromkeys(steps) if k not in banned]
        if method_only:
            steps = [k for k in steps if k in method_only]
            if not steps:
                return _reply("clarify", "已按你的要求排除全部方法，请至少保留一种分析。")
        result = dict(
            p,
            kind="event",
            post=post,
            stage=stage,
            bandwidth=bw,
            outcome=outcome,
            steps=steps,
        )
        if len(windows) > 1:
            result["posts"] = windows
        if has("组差|组间差|组间差异|只看组差") and has("断点|RDD|RDiT|带宽|跳跃"):
            result["intent"] = "gap"
        return result
    if has("滚动") and factor and not rolling:
        return _reply(
            "clarify",
            "滚动工具支持年化波动率。Beta 目前按完整区间回归，请指定一个估计区间。",
        )
    if portfolio and has(r"组合的?(?:\d+日)?滚动|组合的?(?:Beta|贝塔|β)"):
        return _reply(
            "clarify",
            "组合工具可计算风险贡献和组合回撤。滚动波动率及 Beta 目前按单个标的估计，请明确希望分析的对象。",
        )
    steps = [
        k
        for k, use in (
            ("portfolio", portfolio),
            ("factor_regression", factor),
            ("rolling", rolling),
        )
        if use
    ]
    if (
        not (portfolio or rolling)
        and has("波动|风险|回撤|年化|夏普|VaR|标准差|偏度|峰度")
        and (not factor or has("波动|回撤|夏普|VaR|标准差|偏度|峰度|单独风险"))
    ):
        steps.append("risk")
    if has("相关|同步|联动|走得像|一起涨|同涨同跌|同向"):
        steps.append("correlation")
    if has("绘图|画|制图|走势图|曲线|走势|图表|作图|可视化") and not (portfolio or rolling):
        steps.append("chart")
    if has(
        "收盘|价格|价位|多少点|涨跌|涨幅|跌幅|行情|成交量|累计收益|区间收益|收益率|表现|日线|涨了|跌了|涨多少|跌多少|涨没涨|涨还是跌|走得如何|怎么样|涨得如何|点位"
    ) and (not steps or has("收盘|成交量|行情|价格|累计收益率")):
        steps.append("prices")
    if (
        follow
        and previous.get("kind") == "market"
        and (not steps or banned or has("再加|增加|也画|补上|改成|改为|换成|去掉"))
    ):
        steps = previous.get("steps", []) + steps
        if previous.get("metric"):
            p["metric"] = previous["metric"]
        if previous.get("post"):
            p["post"] = previous["post"]
    if intention == "market" and not one_day:
        steps += [
            s
            for s in model_steps
            if s in MARKET - {"event_study", "extreme"}
            and (
                not steps
                or s in steps
                or (s == "correlation" and len(codes) >= 2 and has("像|同|传导|联动"))
            )
        ]
    steps = [s for s in dict.fromkeys(steps) if s in MARKET and s not in banned]
    if (
        not steps
        and codes
        and not banned
        and (has("分析|看|比较|对比|复盘|研究|最近|最新|比如|例如") or SYMBOL.fullmatch(q))
    ):
        steps = ["prices", "risk"]
    if not steps and intention == "explain" and hint.get("text") and finance:
        return _reply("explain", hint["text"])
    if not steps and not (
        finance
        or codes
        or has(
            "波动率|股|回报|市场|因果|证券|A股|期权|投资|基金|期货|年化|量化|融资|利息|汇率|贷款|贴现|金融|交易日|债|估值|央行|降息"
        )
    ):
        return _reply(
            "unrelated",
            "我只能帮助分析金融问题。例如，可以比较股指回撤，或研究政策发布前后的成交量。",
        )
    if not codes:
        return dict(
            _reply(
                "clarify",
                "请提供要研究的准确证券简称或六位代码。要算相关性时，请给出至少两个标的。",
            ),
            missing="symbols" if steps else None,
        )
    if len(codes) < 2 and steps == ["correlation"]:
        return dict(
            _reply("clarify", "相关性需要至少两个标的。请再补充一个证券简称或代码。"),
            missing="symbols",
        )
    if not steps:
        return _reply("clarify", "请明确想看收盘价、区间风险、相关性，还是事件前后的变化。")
    prior = previous if follow else {}
    if "portfolio" in steps:
        if len(codes) < 2:
            return dict(
                _reply("clarify", "请给出组合中至少两个标的及其权重，未指定时等权。"),
                missing="symbols",
            )
        weights = _portfolio_weights(q, codes, prior)
        if weights is not None:
            p["weights"] = weights
    if "factor_regression" in steps:
        if len(codes) < 2:
            return dict(
                _reply("clarify", "请按研究标的、市场基准的顺序提供两个名称或证券代码。"),
                missing="symbols",
            )
        p["codes"] = _factor_order(q, codes)
        if p["codes"] != codes and "weights" in p:
            p["weights"].reverse()
        rate = re.search(r"无风险利率(?:取|为|是|按|=|:)?([-+]?\d+(?:\.\d+)?)(%?)", q)
        if rate:
            p["risk_free"] = float(rate[1]) / (100 if rate[2] else 1)
            if not -1 < p["risk_free"] <= 1:
                return _reply("clarify", "请明确年化无风险利率，例如 2% 或 0.02。")
        elif has("无风险利率"):
            return _reply("clarify", "请给出年化无风险利率，例如 2%。")
        elif "risk_free" in prior:
            p["risk_free"] = prior["risk_free"]
        lag = re.search(r"HAC(?:滞后)?(?:阶数)?(?:为|取|=|:)?(\d+)", q, re.I)
        if lag or "hac_lags" in prior:
            p["hac_lags"] = int(lag[1]) if lag else prior["hac_lags"]
    if "rolling" in steps:
        p["window"] = window if window is not None else prior.get("window", 20)
        if not 2 <= p["window"] <= 252:
            return _reply("clarify", "滚动窗口须为 2 至 252 个交易日。")
        if not days and not start:
            p["days"] = max(60, p["window"] * 2)
    if steps == ["prices"] and not days and not start and frame is None:
        p["days"] = 1
    if frame is not None and not days and not start:
        date_col = next((c for c in ("date", "日期", "交易日") if c in frame), None)
        if date_col:
            d = frame[date_col].dropna().astype(str)
            if len(d):
                p["start"] = str(d.min())
                if not end:
                    p["end"] = str(d.max())
    return dict(p, kind="market", steps=steps)
