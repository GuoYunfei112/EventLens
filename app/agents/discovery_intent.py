"""Determine scope from the user's words and prior scope, never from invented dates.

This layer has no network side effects. The data desk resolves securities and
events against its actual sources after it receives the bounded request.
"""
import calendar as cal
from datetime import date, datetime, timedelta, timezone
import re
import unicodedata

from studio_api import CODES, calendar
from .event_sources import exact_name
from .quote_source import _INDEXES


CUE = re.compile(
    r"异[常动样]|不同寻常|大事|不寻常|剧烈|大涨|大跌|跳水|暴[跌涨]|突发|有事|发生了?什[么麽]"
    r"|新闻|不平静|特别|哪几天|有什么事|大幅波动|不对劲|事件|风波|奇怪|怪事|反常|不正常"
    r"|信号|放量|显著波动|值得关注|动静|大波动|波动大|扫描|排查|筛查|回测|anomal|unusual|spike", re.I)
TOPIC = re.compile(
    r"关税|加息|降息|降准|会议|决议|财报|发布|冲突|战争|地震|制裁|选举|[爆暴]雷|新规"
    r"|退市|IPO|DeepSeek|央行|美联储|贸易战|疫情|熔断|复牌|补贴|禁令|谈判|签署|出台"
    r"|并购|停火|禁售|收购|开幕|上市|公告|反内卷|开工|落地|会谈|会晤|关停|实施|大选"
    r"|黑天鹅|黑色星期|国九条|两会|印花税|政策|议息|召开|降息|停牌|重组|暴雨|台风", re.I)
LEGACY = re.compile(
    r"九二四|924政策|9[.·]24政策|春节(?:后)?复市|金融委|原报告|原论文|小组研究|三[次个]事件"
    r"|涨幅最大|跌幅最大|成交量最大|绝对涨跌幅最大|波动最大|最大(?:涨幅|跌幅|回撤)|跌得最|涨得最"
    r"|极值|预测|平行趋势|时间断点|双重差分|双差|安慰剂|逻辑回归|相关系数|相关性|收益率相关"
    r"|回撤|夏普|波动率|工具变量|稳健性|反事实|分位数|异动雷达|盲测|\b(?:DID|RDiT)\b", re.I)
TEACH = re.compile(
    r"定义|怎么算|怎么计算|原理|什么叫|什么是|是什[么麽]意思|解释一下|为什么用|为何使用"
    r"|如何判断|如何识别|怎么判断|怎样判断|能做什么|能干什么|什么功能|介绍.{0,4}功能|介绍一下你")
EXPLICIT = re.compile(r"^(?:请问?|帮我|做个|做一次|做|运行|启动|开启|使用|进行)*(?:事件研究|研究事件)[:：]?")
FOLLOW = re.compile(r"^(?:那|也看|只看|只算|只查|只要|换|改|单独|继续|再|和上次|比较|回测|上次|其中|这[些个天月]|第[\d一二三四五六七八九十]|最早|最后|最强|同样|同一)|同期|呢$|前\d+[名位]|按同样")
SENSITIVE = re.compile(
    r"密钥|密码|口令|账号|手机号|身份证|家庭住址|我的地址|邮箱|验证码|token|bearer|api[_-]?key"
    r"|password|https?[:：]|www\.|[a-zA-Z0-9_]{20,}|@|sk-|1[3-9]\d{9}|\d{15,}", re.I)
DAY = re.compile(r"(?<!\d)(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})[日号]?(?!\d)|(?<!\d)(20\d{6})(?!\d)")
SHORT_DAY = re.compile(r"(?<!\d)(\d{1,2})月(\d{1,2})[日号]")
MONTH = re.compile(r"(?<!\d)(?:(20\d{2})[年./-])?(\d{1,2})月份?|(?<!\d)(20\d{2})[-/.](\d{1,2})(?![./\d-])")
YEAR = re.compile(r"(?<!\d)(20\d{2})(?:年|(?=[Qq]|第?\d季度|上半年|下半年|$))")
RECENT = re.compile(r"(?:最近|近|过去|过去的)(\d+|半)个?(交易日|天|日|月|年|周)")
REL = re.compile(r"上个?月|下个?月|本月|这个月|上周|这周|本周|昨天|前天|今天|昨日|今日|昨[天日]|前[天日]")
PERIOD = re.compile(r"季度|上半年|下半年|[Qq][1-4]|今年|去年|前年|上月|上个月|下个月|本月|上周|这周|本周|近日|最近|近期|最新|上次同期")
CODE = re.compile(r"(?<![a-z\d])(?:(sh|sz|bj))?(\d{6})(?:\.(sh|sz|bj))?(?![a-z\d])", re.I)
NAMES = {name: code for code, names in _INDEXES.items() for name in names}
INDEX = re.compile("|".join(map(re.escape, sorted(NAMES, key=len, reverse=True))))
DIGITS = {c: n for n, c in enumerate("零一二三四五六七八九")}
DIGITS.update(〇=0, 两=2)
CNUM = r"[零〇一二两三四五六七八九十]"


def _number(s):
    if "十" in s:
        a, _, b = s.partition("十")
        return 10 * DIGITS.get(a, 1) + DIGITS.get(b, 0)
    return int("".join(str(DIGITS[c]) for c in s))


def normalized(text):
    text = unicodedata.normalize("NFKC", text).strip(" ？?。！!，,")
    # Keep consecutive numeric fields apart ("2025-07 600519").
    text = re.sub(r"(?<=\d)\s+(?=\d)", ",", text)
    text = re.sub(r"\s+", "", text)
    return re.sub(CNUM + r"{1,4}(?=年|个?(?:交易日|月|周)|季度|[名位号日天条])",
                  lambda m: str(_number(m[0])), text)


def valid_day(s):
    try:
        return isinstance(s, str) and bool(re.fullmatch(r"20\d{2}-\d{2}-\d{2}", s)) and date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def span(y, m, months=1):
    start = date(y, m, 1)
    y2, m2 = divmod(y*12 + m + months - 2, 12)
    return start.isoformat(), date(y2, m2+1, cal.monthrange(y2, m2+1)[1]).isoformat()


def _today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def _days(q, base):
    dates = []
    for m in DAY.finditer(q):
        d = date.fromisoformat(m[4]) if m[4] else date(int(m[1]), int(m[2]), int(m[3]))
        dates.append((m, d))
    if not dates:
        for m in SHORT_DAY.finditer(q):
            dates.append((m, date(base.year, int(m[1]), int(m[2]))))
    if not dates:
        return None
    token, first = dates[0]
    if len(dates) == 2 and re.fullmatch(r"(?:到|至|~|—|-)", q[token.end():dates[1][0].start()]):
        return first.isoformat(), dates[1][1].isoformat()
    if len(dates) > 1:
        raise ValueError("请用「至」连接起止日期。")
    finish = re.match(r"(?:到|至|~|—|-)(?:(\d{1,2})月)?(\d{1,2})[号日]", q[token.end():])
    last = date(first.year, int(finish[1] or first.month), int(finish[2])) if finish else first
    return first.isoformat(), last.isoformat()


def window(q, old):
    today = _today()
    base = date.fromisoformat(old["start"]) if old.get("start") else today
    for word, offset in (("去年", -1), ("今年", 0), ("前年", -2)):
        q = q.replace(word, str(today.year+offset)+"年")
    dates = _days(q, base)
    if dates:
        return dates
    recent = RECENT.search(q)
    if recent:
        unit = dict(月=21, 年=250, 周=5).get(recent[2], 1)
        n = unit//2 if recent[1] == "半" else int(recent[1])*unit
        days = calendar()
        if not 1 <= n <= len(days):
            raise ValueError("超出可查样本。")
        return days[-n], days[-1]
    year = YEAR.search(q)
    y = int(year[1]) if year else base.year
    quarter = re.search(r"第?(\d)季度|[Qq](\d)", q)
    if quarter:
        return span(y, 3*int(quarter[1] or quarter[2])-2, 3)
    if re.search("上半年|下半年", q):
        return span(y, 7 if "下半年" in q else 1, 6)
    q = re.sub(r"(20\d{2}年)(\d{1,2})(?=(?:至|到|[-~—])\d{1,2}月)", r"\1\2月", q)
    months = list(MONTH.finditer(q))
    if months:
        if len(months)>2 or len(months)==2 and not re.fullmatch(r"(?:到|至|~|—|-)", q[months[0].end():months[1].start()]):
            raise ValueError("请用「至」连接起止月份。")
        for x in months:
            y, m = int(x[1] or x[3] or y), int(x[2] or x[4])
            a, end = span(y, m)
            if x is months[0]:
                start = a
        return start, end
    rel = REL.search(q)
    if rel:
        word = rel[0]
        if "周" in word:
            d = today - timedelta(days=today.weekday() + (7 if word=="上周" else 0))
            return d.isoformat(), (d+timedelta(days=6)).isoformat()
        if "月" not in word:
            d = today - timedelta(days={"昨":1, "前":2}.get(word[0], 0))
            return d.isoformat(), d.isoformat()
        z = base if old and word[0] in "上下" else today
        y, m = divmod(z.year*12+z.month-1+{"上":-1,"下":1}.get(word[0],0),12)
        return span(y,m+1)
    if year:
        return span(y,1,12)
    if old and re.search(r"第[\d一二三四五六七八九十]+[个天条]|最早|最后一?[个天条]|最强", q):
        dates = old.get("dates", [])
        m = re.search(r"第([\d一二三四五六七八九十]+)", q)
        k = (int(m[1]) if m[1].isdigit() else _number(m[1])) if m else len(dates) if "最后" in q else 1
        if not 1 <= k <= len(dates):
            raise ValueError("上轮没有这个序号的信号。")
        d = old.get("peak") or dates[k-1] if "最强" in q else dates[k-1]
        return d, d
    if old and re.search(r"同期", q):
        return old["start"], old["end"]
    return "", ""


def _periodless(q):
    q = DAY.sub("", q)
    for exp in (SHORT_DAY, RECENT, MONTH, YEAR, REL, PERIOD):
        q = exp.sub("", q)
    return re.sub(r"(?:到|至|~|—|-)?\d{1,2}日|第?[1-4]季|第?[1-4]季度|个交易日", "", q)


def topic_words(q):
    """A public event subject only. Suppress trailing instructions and questions."""
    text = _periodless(q)
    text = EXPLICIT.sub("", text)
    text = re.sub(r"^(?:请问?|帮我|帮忙|查一下|查找|查询|复盘|分析|研究|看一下|看看|关于|一下|追踪|搜索|找出|解读|一下|这次|在|当时|[,:：])+","", text)
    text = re.split(r"对(?:A股|市场|股市|上证|创业板|沪深|中证|的|指数|大盘)|对.{1,12}(?:的)?影响|之后|以后|前后|期间|造成|有何|有什么|有没有|发生了|的影响|如何影响|影响了|后A股|后市场|后股市|时A股|A股如何|A股表现|那天|下的|当天|怎么走|[,。！!？?;；:]", text, 1)[0]
    text = INDEX.sub("", CODE.sub("",text))
    text = re.sub(r"(?:事件|对|的|复盘|分析|影响|表现|市场|行情|股市|A股|怎么|如何|走势|研究|大盘|吗|呢|异常|异动|情况|有无|量价|之后|后)+$", "", text)
    text = text.strip("“”「」‘’《》\u0022'")
    if len(text)<2 or re.fullmatch(r"(?:看看|找出|查看|查查|当月|最近|有没有|有无|有什么|哪些|是否|出现|发生|过|什么|这次|有没有|扫描|筛查|信号|回测|重大|分析|请问|大事|新闻|当时|最新)+", text):
        return ""
    return text[:48]


def relevant(text, memory=None, force=False):
    """Preserve original point-in-time research and explanation skills."""
    q = normalized(text)
    if force:
        return True
    if TEACH.search(q):
        return False
    if EXPLICIT.match(q):
        return True
    if LEGACY.search(q) and not re.search(r"之外|还有哪些事件|其他事件", q):
        return False
    if re.search(r"异动筛查|筛查异动|雷达", q) and not MONTH.search(q) and not re.search("异常事件|事件扫描",q):
        return False
    if memory and (FOLLOW.search(q) or MONTH.search(q) or INDEX.fullmatch(q)):
        return True
    if TOPIC.search(q) or exact_name(topic_words(q)):
        return True
    interval = bool(MONTH.search(q) or YEAR.search(q) or RECENT.search(q) or PERIOD.search(q) or REL.search(q))
    if CUE.search(q) and (interval or DAY.search(q) or SHORT_DAY.search(q)):
        return True
    if interval and not DAY.search(q) and not SHORT_DAY.search(q):
        if not _periodless(q) or re.search(r"行情|市场|复盘|查查|怎么|看看|分析|表现|量价|情况|如何|走势", q):
            return True
    if any(m[2] not in CODES for m in CODE.finditer(q)) and (interval or DAY.search(q)):
        return True
    return bool(re.search(r"发生了?什么|重大事件|异常事件|事件扫描|[对给].{1,12}的?影响|(?:分析|研究|复盘).{1,24}(?:事件|冲击|影响)",q))


_SECURITY = re.compile(r"[一-龥a-zA-Z*][一-龥a-zA-Z0-9*·-]{1,15}")
_LEAD = re.compile(r"^(?:请问?|请帮忙|帮忙|帮我|分析|复盘|研究|查一下|查询|看看|看下|看一下|只看|改看|换成|换为|换到|换|那|一下|在|期间|[,:、])+")
_ISSUER = re.compile(r"(?:[一-龥A-Z]{1,8}(?:银行|证券|科技|能源|汽车|集团|股份|医药|电力|保险|电子|控股|石油|电信|化工|航空|黄金|材料|药业|电器|科技|通信|煤业|食品|平安|人寿|移动|联通|石化|建筑|水泥|白酒|稀土|金属|半导体)|贵州茅台|茅台|宁德时代|比亚迪|五粮液|隆基绿能|中芯国际|寒武纪|工业富联|海天味业|美的集团|万科A|紫金矿业)")
_GENERIC = re.compile(r"异常|异动|动静|情况|表现|市场|新闻|股市|股票|大盘|事件|研究|回测|期间|什么|哪些|第一|涨跌|怎么|发生|是否|信号|行情|成交量|有没有|股价|原因|看一下|最近|价格|指数|上个月|当时")


def _instruments(q, hints):
    clean = DAY.sub("", q)
    codes = []
    for hit in CODE.finditer(clean):
        prefix, code, suffix = hit.groups()
        exchange = (prefix or suffix or "").lower()
        if exchange == "sz" and code == "000001":
            code = "sz000001"
        elif exchange and code not in CODES:
            code = exchange + code
        codes.append(code)
    symbols = []
    for match in INDEX.finditer(clean):
        code = NAMES[match[0]]
        if code in CODES:
            codes.append(code)
        else:
            symbols.append(match[0])
    if "平安银行" in q:
        codes.append("sz000001")
    candidate = hints.get("symbol")
    if (not symbols and isinstance(candidate,str) and candidate in q and
            _SECURITY.fullmatch(candidate) and not _GENERIC.search(candidate) and not TOPIC.search(candidate)):
        symbols.append(candidate)
    text = _LEAD.sub("", _periodless(q)).lstrip(",:")
    # Only a subject with an explicit security role or a recognized issuer is a
    # symbol. Never send a remainder of arbitrary Chinese prose to quote lookup.
    role = re.match(r"(?:个股|股票|标的|上市公司|公司)[:：]?", text)
    if role:
        text = text[role.end():]
    subject = re.split(r"(?:有没有|是否|有[哪异什]|异常|异动|发生|表现|行情|出现|成交量|股价|放量|涨跌|涨幅|跌幅|的|在|期间|有什么|怎么|如何|呢|[,?。])",text,1)[0]
    named_role = re.fullmatch(r"(.{2,12}?)(?:的)?(?:股票|个股|股份代码|股价)",subject)
    if named_role:
        subject = named_role[1]
    if (not codes and not symbols and _SECURITY.fullmatch(subject) and not _GENERIC.search(subject)
            and (role or named_role or _ISSUER.fullmatch(subject))):
        symbols.append(subject)
    if not symbols and not codes and (role or re.search(r"个股|这只股票|该股|这支股票",q)):
        raise ValueError("请补充具体股票的证券简称或六位代码。")
    symbols = list(dict.fromkeys(symbols))
    if len(symbols)>1 or symbols and codes:
        raise ValueError("请分别查询证券简称，或直接给出多只证券的六位代码。")
    return list(dict.fromkeys(codes)), symbols[0] if symbols else ""


def _memory(data):
    if not isinstance(data, dict) or not (valid_day(data.get("start")) and valid_day(data.get("end"))):
        return {}
    old = {k:data[k] for k in ("start","end","peak","dates","metric","cutoff","codes","symbol") if k in data}
    if not isinstance(old.get("dates", []),list) or not all(valid_day(d) for d in old.get("dates",[])[:500]):
        return {}
    if not valid_day(old.get("peak")):
        old.pop("peak",None)
    return old


def request_scope(body, hints=None):
    hints = hints if isinstance(hints,dict) else {}
    raw = body.get("question")
    if not isinstance(raw,str) or not 0<len(raw.strip())<=1200:
        raise ValueError("请给出具体研究问题。")
    q = normalized(raw)
    if SENSITIVE.search(q):
        raise ValueError("研究检索不需要私人信息、网址或密钥，请只提供公开事件、日期和证券简称。")
    old = _memory(body.get("discovery"))
    explicit = body.get("investigate") is True or bool(EXPLICIT.match(q))
    try:
        start,end = window(q,old)
    except (ValueError,TypeError,OverflowError,IndexError):
        raise ValueError("请核对日期，支持如 2025年7月、2025年第三季度或 2025-07-01 至 2025-07-31。") from None
    # The model can identify a literal name but cannot add a date or trigger networking.
    codes, symbol = _instruments(q,hints)
    words = topic_words(q)
    topic = hints.get("topic")
    if not isinstance(topic,str) or topic not in q or len(topic)<2:
        topic = ""
    news = ""
    if TOPIC.search(q) or exact_name(words) or explicit or topic or re.search("对.{1,12}的?影响",q):
        news = topic_words(topic) if topic and not (CUE.search(topic) and not TOPIC.search(topic)) else words
        if not news and TOPIC.search(q):
            news = words
    if (not news and not start and not old and not CUE.search(q)) or (explicit and not start and not news):
        news = words
    carry = bool(old and not news and (FOLLOW.search(q) or not start or re.search(r"月[呢吗]?$",q)))
    if not start and carry:
        start,end = old["start"],old["end"]
    if re.search("全市场|四个指数|全部指数|四大指数",q):
        codes,symbol = list(CODES),""
    elif carry and not codes and not symbol:
        if isinstance(old.get("symbol"),str) and _SECURITY.fullmatch(old["symbol"]) and not SENSITIVE.search(old["symbol"]):
            symbol = old["symbol"]
        elif isinstance(old.get("codes"),list):
            codes = [k for k in old["codes"] if isinstance(k,str) and re.fullmatch(r"(?:sz|sh|bj)?\d{6}",k)]
    m = re.search(r"前(\d{1,2})(?:名|位|$)",q)
    cutoff = int(m[1]) if m else old.get("cutoff",6) if carry else 6
    if type(cutoff)!=int or not 1<=cutoff<=30:
        raise ValueError("请把排名门槛设在 1 到 30 名之间。")
    metric = old.get("metric","both") if carry else "both"
    volume = bool(re.search("放量|量比|成交量|量能",q))
    price = bool(re.search("涨跌|价格|跌幅|涨幅|股价|跳水|暴跌|大涨|大跌",q))
    if volume or price:
        metric = "both" if volume and price else "volume" if volume else "price"
    if re.search("量价|价量|一起|都看",q) or metric not in ("price","volume","both"):
        metric = "both"
    if not start and not news and re.search("最近|近期|最新|这段时间|现在",q):
        start,end = calendar()[-21],calendar()[-1]
    if start and (not valid_day(start) or not valid_day(end) or start>end):
        raise ValueError("起始日期不能晚于截止日，请调整时间范围。")
    if start and (date.fromisoformat(end)-date.fromisoformat(start)).days>730:
        raise ValueError("单次最多扫描两年，请缩短日期范围。")
    if len(codes)>6:
        raise ValueError("单次最多比较六个标的。")
    if not start and not news:
        raise ValueError("请告诉我时间范围或具体事件名称，例如「2025年7月有没有异常事件」或「分析美国对等关税」。")
    return dict(query=news, start=start, end=end, codes=codes or ([] if symbol else list(CODES)),
                symbol=symbol, metric=metric, cutoff=cutoff, online=body.get("online") is True,
                named=bool(news))
