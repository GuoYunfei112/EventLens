"""Bounded, read-only search over live official sources. No event corpus on disk."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html import unescape
import json
import re
from time import monotonic
from urllib.parse import urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
import requests

_CN = timezone(timedelta(hours=8))
_EASTMONEY = frozenset(
    f"{section}.eastmoney.com"
    for section in (
        "finance",
        "forex",
        "stock",
        "insurance",
        "fund",
        "bank",
        "bond",
        "money",
        "hk",
        "global",
        "futures",
    )
)
_CHINA_NEWS = {"www.chinanews.com.cn", "www.chinanews.com"}
_SINA = {"cj.sina.com.cn", "finance.sina.com.cn", "news.sina.com.cn"}
_MEDIA = _EASTMONEY | _SINA | _CHINA_NEWS
_SERVERS = {
    "www.gov.cn": "中国政府网",
    "sousuo.www.gov.cn": "中国政府网政策检索",
    "www.stats.gov.cn": "国家统计局",
    "www.ndrc.gov.cn": "国家发展改革委",
    "www.pbc.gov.cn": "中国人民银行",
    "pbc.gov.cn": "中国人民银行",
    "www.mof.gov.cn": "财政部",
    "gss.mof.gov.cn": "财政部关税司",
    "www.csrc.gov.cn": "中国证监会",
    "www.mofcom.gov.cn": "商务部",
    "www.sse.com.cn": "上海证券交易所",
    "www.szse.cn": "深圳证券交易所",
    "www.safe.gov.cn": "国家外汇管理局",
    "www.scio.gov.cn": "国务院新闻办公室",
    "www.nfra.gov.cn": "金融监管总局",
    "www.news.cn": "新华网",
    "www.samr.gov.cn": "市场监管总局",
    "www.nda.gov.cn": "国家数据局",
    "www.federalreserve.gov": "美联储",
    **dict.fromkeys(_EASTMONEY, "东方财富网"),
    **dict.fromkeys(_CHINA_NEWS, "中国新闻网"),
    **dict.fromkeys(_SINA, "新浪财经"),
    "news.sina.com.cn": "新浪新闻",
}
_GOV = "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json"
_NEWS = "https://www.gov.cn/yaowen/liebiao/YAOWENLIEBIAO.json"
_API = "https://sousuo.www.gov.cn/search-gov/data"
# Average days per archive page are navigation hints. Actual page dates control inclusion.
_ARCHIVES = {
    "中国人民银行": ("https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/", 19),
    "国家统计局": ("https://www.stats.gov.cn/sj/zxfb/", 27),
    "国家发展改革委": ("https://www.ndrc.gov.cn/xwdt/xwfb/", 80),
    "财政部关税司": ("https://gss.mof.gov.cn/gzdt/zhengcefabu/", 155),
}
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="official-news")
_MAX_BYTES = 1_800_000
_STAMP = re.compile(
    r"(?<!\d)(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?(?!\d)"
    r"(?:[\sT-]+([01]?\d|2[0-3])[:：]([0-5]\d))?"
)


def _valid(url, internal=False):
    """Only canonical HTTPS article paths, or internal index URLs constructed below."""
    if not isinstance(url, str) or len(url) > 640 or not url.isascii():
        return False
    if not re.fullmatch(r"https://[A-Za-z0-9./_-]+(?:\?[A-Za-z0-9._%&=+-]+)?", url):
        return False
    try:
        p = urlsplit(url)
    except ValueError:
        return False
    if p.netloc not in _SERVERS or "//" in p.path or any(x in (".", "..") for x in p.path.split("/")):
        return False
    if p.netloc == "sousuo.www.gov.cn":
        return bool(internal and p.path == "/search-gov/data" and p.query)
    if p.query:
        return False
    if internal and (url in (_GOV, _NEWS) or any(url.startswith(root) for root, _ in _ARCHIVES.values())):
        return True
    if p.netloc in _CHINA_NEWS:
        return bool(re.fullmatch(r"/[a-z]{1,12}/\d{4}/\d{2}-\d{2}/\d{5,12}\.shtml", p.path))
    if p.netloc in _SINA:
        from .sina_search import allowed_article

        return allowed_article(url)
    if p.netloc in _EASTMONEY:
        return bool(re.fullmatch(r"/a/\d{18}\.html", p.path))
    if p.netloc == "www.federalreserve.gov":
        if internal and re.fullmatch(r"/monetarypolicy/fomc(?:calendars|historical\d{4})\.htm", p.path):
            return True
        return bool(re.fullmatch(r"/newsevents/pressreleases/monetary\d{8}[a-z]\.htm", p.path))
    return bool(re.search(r"\d{4,}", p.path) and re.search(r"\.s?html?$", p.path))


def allowed_article(url):
    return _valid(url)


def _url(parent, value):
    if not isinstance(value, str) or not value or value.startswith("//") or re.search(r"[\s\\]", value):
        return ""
    link = urljoin(parent, value)
    if link.startswith("http://"):
        link = "https://" + link[7:]
    return link if _valid(link) else ""


@lru_cache(maxsize=48)
def _fetch(url, internal, freshness):
    """Cache successful official responses for a short time in this process only."""
    deadline = monotonic() + 7
    with requests.Session() as http:
        http.trust_env = False
        for _ in range(3):
            if not _valid(url, internal):
                raise ValueError("来源或跳转不在许可范围。")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ValueError("官方来源超时。")
            with http.get(
                url, stream=True, allow_redirects=False, timeout=(min(3.5, remaining), min(4, remaining))
            ) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    target = urljoin(url, r.headers.get("Location", ""))
                    if not _valid(target, internal) or urlsplit(target).netloc != urlsplit(url).netloc:
                        raise ValueError("未通过重定向来源校验。")
                    url = target
                    continue
                if r.status_code != 200:
                    raise ValueError("来源暂不可用。")
                data = bytearray()
                for chunk in r.iter_content(16384):
                    if monotonic() > deadline or len(data) + len(chunk) > _MAX_BYTES:
                        raise ValueError("来源超时或正文过大。")
                    data.extend(chunk)
                try:
                    return url, data.decode("utf-8-sig")
                except UnicodeDecodeError:
                    return url, data.decode("gb18030")
    raise ValueError("来源跳转次数过多。")


def _get(url, internal=False):
    freshness = int(monotonic() // 600)
    try:
        return _fetch(url, internal, freshness)
    except requests.ConnectionError:
        if not internal:
            raise
        # Retry an interrupted index once. Never retry refused HTTP responses.
        return _fetch(url, internal, freshness)


def _clean(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]{1,300}>", "", str(text or "")))).strip()


def _stamp(text):
    m = _STAMP.search(str(text))
    if m:
        try:
            d = date(int(m[1]), int(m[2]), int(m[3]))
            return d, f"{int(m[4]):02}:{m[5]}" if m[4] else ""
        except ValueError:
            pass
    return None, ""


def _item(title, day, clock, url, snippet="", *, listed=False):
    if not day or not title or not _valid(url):
        return None
    source = _SERVERS[urlsplit(url).netloc]
    session = day
    origin = "官方目录" if listed else "原文"
    if not clock:
        why = f"{origin}仅标日期，保守从下一工作日观察"
        session += timedelta(days=1)
    else:
        why = f"{origin}显示北京时间 {clock}"
        if clock >= "15:00":
            session += timedelta(days=1)
            why += "，收盘时或收盘后发布"
        elif "09:15" <= clock:
            why += "，当日收益还包括披露前的价格变化"
        else:
            why += "，开盘前发布"
    while session.weekday() >= 5:
        session += timedelta(days=1)
    return dict(
        title=_clean(title)[:220],
        date=day.isoformat(),
        session=session.isoformat(),
        source=source,
        url=url,
        snippet=_clean(snippet)[:1500],
        timing=why + "，休市顺延至可交易日。",
        verified=True,
    )


def _article(url, raw):
    soup = BeautifulSoup(raw, "html.parser")
    fields = {m["name"].lower(): m["content"] for m in soup.select("meta[name][content]")}
    for node in soup.select("script, style, nav, noscript, iframe, form"):
        node.decompose()
    host = urlsplit(url).netloc
    if host in _MEDIA:
        # The article header is the only clock. In-text dates can be payouts or effective dates.
        if host in _CHINA_NEWS:
            stamp = soup.select_one(".content_left_time, .left-t")
            article = soup.select_one(".left_zw")
        elif host in _SINA:
            stamp = soup.select_one(".date-source .date, .date-source")
            article = soup.select_one("#artibody")
        else:
            stamp = soup.select_one(".infos .item")
            article = soup.select_one(".txtinfos, #ContentBody")
        title = soup.select_one("h1") or soup.title
        if not stamp or not article or not title:
            return None
        day, clock = _stamp(stamp.get_text(" ", strip=True))
        text = " ".join(p.get_text("", strip=True) for p in article.select("p:not(.em_media)"))
        if (
            not day
            or day > datetime.now(_CN).date()
            or len(text) < 20
            or (day == datetime.now(_CN).date() and clock > datetime.now(_CN).strftime("%H:%M"))
        ):
            return None
        item = _item(title.get_text(" ", strip=True).split(" _ ")[0], day, clock, url, text)
        if item:
            item["timing"] = "媒体报道时间，须与事件首次披露区分。" + item["timing"]
        return item
    h = soup.select_one("h1") or soup.title
    title = _clean(fields.get("articletitle") or (h.get_text(" ", strip=True) if h else ""))
    body = soup.select_one(
        "#UCAP-CONTENT, #zoom, .txt-content, .TRS_Editor, .TRS_UEDITOR, "
        "#detail, .article-content, .article_con, .article_content, "
        ".mainContent, .content_detail, .pages_content, .article-body, "
        ".articleCont, #content, article, .col-xs-12.col-sm-8.col-md-8"
    )
    plain = soup.get_text(" ", strip=True)
    day, clock = _stamp(fields.get("firstpublishedtime") or fields.get("pubdate"))
    # A date in the narrative can be an implementation deadline, not a release time.
    # Prefer publisher metadata or a visibly timestamped article header.
    header = plain[:4200]
    if body and (body.get("id") in ("UCAP-CONTENT", "zoom") or "txt-content" in body.get("class", [])):
        first_words = body.get_text(" ", strip=True)[:80]
        if first_words:
            header = header.partition(first_words)[0]
    for stamp in _STAMP.finditer(header):
        d, t = _stamp(stamp[0])
        if not d or day and d != day:
            continue
        if t and not clock:
            day, clock = d, t
        if clock:
            break
    if day is None:
        marked = soup.select_one("time[datetime], time, .pubdate, .publish-time, .pubtime")
        if marked:
            day, clock = _stamp(marked.get("datetime") or marked.get_text(" ", strip=True))
        else:
            stamp = re.search(
                r"(?:发布日期|发布时间|发布时间为|发稿时间)[：:\s]*([0-9][^\s]{7,15})", header
            )
            if stamp:
                day, clock = _stamp(stamp[1])
    if urlsplit(url).netloc == "www.federalreserve.gov":
        match = re.search(r"For release at (\d{1,2}):(\d\d) ([ap])\.m\. (EDT|EST)", plain, re.I)
        published = re.search(r"([A-Z][a-z]+ \d{1,2}, \d{4}) Federal Reserve issues", plain)
        if not match or not published:
            return None
        eastern = timezone(timedelta(hours=-4 if match[4] == "EDT" else -5))
        stamp = (
            datetime.strptime(published[1], "%B %d, %Y")
            .replace(
                hour=int(match[1]) % 12 + 12 * int(match[3].lower() == "p"),
                minute=int(match[2]),
                tzinfo=eastern,
            )
            .astimezone(_CN)
        )
        day, clock = stamp.date(), stamp.strftime("%H:%M")
        title = _clean(soup.title.get_text(" ", strip=True)) if soup.title else title
    if body:
        snippet = body.get_text(" ", strip=True)
    else:
        snippet = " ".join(
            x.get_text(" ", strip=True) for x in soup.select("p") if len(x.get_text(strip=True)) > 18
        )
    if urlsplit(url).netloc == "www.federalreserve.gov":
        decision = re.search(
            r"(?:the )?Committee (?:has )?decided to (?:lower|raise|maintain) the target range",
            snippet,
            re.I,
        )
        if decision:
            snippet = snippet[decision.start() :]
            direction = next(
                (
                    cn
                    for en, cn in (("lower", "下调"), ("raise", "上调"), ("maintain", "维持"))
                    if en in decision[0].lower()
                ),
                None,
            )
            if direction:
                title = f"美联储 FOMC 声明 · {direction}联邦基金利率目标区间"
    if len(snippet) < 20 or not title or not day or day > datetime.now(_CN).date():
        return None
    return _item(title, day, clock, url, snippet)


def read(url: str) -> dict:
    """Fetch an original publication. Failure never returns untrusted HTML or a guessed date."""
    if _valid(url):
        try:
            final, raw = _get(url)
            result = _article(final, raw)
            if result:
                return result
        except (ValueError, TypeError, KeyError, requests.RequestException, OSError):
            pass
        reason = "未取得可核实的正文或发布日期，请换用其他来源。"
    else:
        reason = "仅支持许可范围内的 HTTPS 公告与新闻详情页。"
    return dict(
        title="", date="", session="", source="", url="", snippet="", timing=reason, verified=False
    )


def _government(path):
    url, raw = _get(path, True)
    data = json.loads(raw)
    if isinstance(data, list):
        entries = data
    else:
        categories = data["searchVO"]["catMap"]
        entries = [x for group in categories.values() for x in group.get("listVO") or []]
    items = []
    for row in entries:
        link = _url(url, row.get("URL") or row.get("url"))
        published, clock = _stamp(row.get("DOCRELPUBTIME") or row.get("pubtimeStr"))
        if not published or not link:
            continue
        if isinstance(row.get("pubtime"), int) and 0 < row["pubtime"] < 10**13:
            dt = datetime.fromtimestamp(row["pubtime"] / 1000, _CN)
            if dt.date() == published and (dt.hour or dt.minute):
                clock = dt.strftime("%H:%M")
        item = _item(
            row.get("TITLE") or row.get("title"),
            published,
            clock,
            link,
            _clean(row.get("summary"))[:420],
            listed=True,
        )
        if item:
            items.append(item)
    return items


def _archive(source, page):
    root, _ = _ARCHIVES[source]
    central_bank = source == "中国人民银行"
    suffix = (
        ("index.html" if not page else f"11040-{page + 1}.html")
        if central_bank
        else (f"index_{page}.html" if page else "")
    )
    if source == "财政部关税司" and page:
        suffix = f"index_{page}.htm"
    url, raw = _get(root + suffix, True)
    soup = BeautifulSoup(raw, "html.parser")
    items = {}
    for node in soup.select("a[istitle][href]" if central_bank else "li a[href]"):
        link = _url(url, node["href"])
        if not link.startswith(root) or link in items:
            continue
        row = node.find_parent("td" if central_bank else "li")
        if not row:
            continue
        stamp = row.select_one("span")
        published, clock = _stamp(stamp.get_text(" ", strip=True) if stamp else "")
        if not published:
            matches = _STAMP.findall(row.get_text(" ", strip=True))
            if matches:
                published, clock = _stamp("-".join(matches[-1][:3]))
        item = _item(node.get("title") or node.get_text(strip=True), published, clock, link, listed=True)
        if item:
            items[link] = item
    if not items:
        raise ValueError("目录未返回公开文章。")
    return list(items.values())


# Search vocabulary describes concepts only. Dates, titles and facts must come from a live result.
_MONEY = (
    "货币政策",
    "存款准备金",
    "政策利率",
    "利率调整",
    "再贷款",
    "降息",
    "降准",
    "逆回购",
    "流动性",
    "贷款市场报价利率",
    "金融统计",
    "社会融资规模",
    "公开市场操作",
)
_FISCAL = (
    "财政政策",
    "财政贴息",
    "扩大内需",
    "提振消费",
    "特别国债",
    "专项债券",
    "减税",
    "财政支出",
    "以旧换新",
    "财政金融",
    "促消费",
    "稳增长",
)
_ECON = (
    "国民经济",
    "国内生产总值",
    "经济运行",
    "宏观经济",
    "社会消费品零售",
    "工业增加值",
    "进出口",
    "居民消费价格",
    "采购经理指数",
    "固定资产投资",
)
_POLICY = (
    "宏观政策",
    "宏观调控",
    "经济工作",
    "政府工作报告",
    "资本市场",
    "稳定外贸",
    "稳外贸",
    "房地产市场",
    "稳就业",
    "金融支持",
    "经济发展",
    "民营经济",
)
_TOPICS = {
    "宏观政策": _POLICY + _MONEY[:6] + _FISCAL + _ECON[:3] + ("加征关税",),
    "货币政策": _MONEY,
    "宏观经济": _ECON + _POLICY[:4] + _MONEY[:4] + _FISCAL[:4],
    "财政政策": _FISCAL,
    "央行": _MONEY,
    "经济政策": _POLICY + _FISCAL + _MONEY[:4],
    "宏观": _ECON + _POLICY + _MONEY[:5] + _FISCAL,
    "降准": ("存款准备金率",),
    "降息": (
        "下调利率",
        "政策利率",
        "逆回购操作利率",
        "贷款市场报价利率",
        "再贴现利率",
        "再贷款利率",
        "下调再贷款",
    ),
    "加息": ("上调利率", "上调政策利率", "上调再贷款", "上调逆回购"),
    "关税": ("关税", "中美经贸", "贸易摩擦"),
    "贸易政策": ("外贸", "关税", "进出口"),
    "GDP": ("国内生产总值", "国民经济", "经济运行"),
    "CPI": ("居民消费价格",),
    "PPI": ("工业生产者出厂价格",),
    "PMI": ("采购经理指数",),
    "LPR": ("贷款市场报价利率",),
    "A股": ("股票市场", "证券市场", "资本市场"),
    "股市": ("资本市场", "股票市场"),
    "房地产": ("房地产", "住房", "房贷"),
    "美联储": ("美国联邦储备", "联邦基金利率"),
    "政治局会议": ("中央政治局召开会议",),
}


def _topic(query):
    query = re.sub(r"(?<!\d)\d{4}年?", " ", query.strip())
    query = re.sub(
        r"请帮我|请分析|分析一下|查找|搜索|重要事件|重大事件|大事件|相关新闻|"
        r"对A股的影响|对股市的影响|哪些|有哪些|梳理|盘点",
        " ",
        query,
    )
    words = [w for w in re.findall(r"[a-zA-Z0-9\u3400-\u9fff]{2,25}", query) if not w.isdigit()]
    if not words:
        return "", ()
    key = next(
        (
            k
            for k in ("美联储", "降息", "降准", "加息", *sorted(_TOPICS, key=len, reverse=True))
            if any(k in w.upper() for w in words)
        ),
        words[0].upper(),
    )
    if key == "宏观" and "政策" in query:
        key = "宏观政策"
    terms = list(dict.fromkeys([key, *_TOPICS.get(key, ()), *words]))
    return key, tuple(terms)


def _select(items, terms, start, end, limit):
    """Select on publication evidence alone, balancing date, theme and source coverage."""
    unique = {}
    for item in items:
        if not start <= item["date"] <= end:
            continue
        title = item["title"].upper()
        snippet = item["snippet"].upper()
        exact = terms[0] in title
        hits = sum(t.upper() in title for t in terms)
        # Rate decisions often insert the instrument name between verb and rate.
        direction = {"降息": "下调|降低|调降", "加息": "上调|提高|调升", "降准": "下调|降低|调降"}.get(
            terms[0]
        )
        if direction:
            field = "存款准备金率" if terms[0] == "降准" else "利率|LPR"
            if re.search(
                f"(?:{direction}).{{0,35}}(?:{field})|(?:{field}).{{0,15}}(?:{direction})", title
            ):
                hits += 3
                exact = True
        if not hits and not any(t.upper() in snippet for t in terms):
            continue
        score = 6 * bool(hits) + 3 * exact + min(3, hits)
        if re.search("解读|答记者问|答问|问答|专访|图解|会议纪要|时评|见面会|座谈会|研讨会", title):
            score -= 2
        if re.search(
            "决定.{0,18}[上下]调|存款准备金率|国民经济|国内生产总值|政策委员会|加征关税|通知|实施方案|发布会",
            title,
        ):
            score += 2
        if re.search(
            "征求意见|表彰|招聘|培训|通报批评|纪检|公示|学术|讲座|大事记|出席|主持召开|双边|高级别会议",
            title,
        ):
            score -= 4
        if not hits and (len(terms) > 3 or score < 0):
            continue
        key = item["url"]
        old = unique.get(key)
        if not old or (score, len(snippet)) > (old[0], len(old[1]["snippet"])):
            unique[key] = (score, item)
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    candidates = []
    for score, item in unique.values():
        # Distinguish repeatedly issued releases from independent policy announcements.
        theme = re.sub(r"[0-9年月日份至第—\-一二三四五六七八九十上中下季度\s]+", "", item["title"])
        offset = (date.fromisoformat(item["date"]) - date.fromisoformat(start)).days
        candidates.append((score, item, theme, offset * limit // span))
    selected, themes, buckets, sources, days = [], Counter(), Counter(), Counter(), Counter()

    def rank(row):
        score, item, theme, bucket = row
        penalty = (
            6 * buckets[bucket]
            + 4 * themes[theme]
            + sources[item["source"]] * 0.6
            + days[item["date"]] * 5
        )
        return score - penalty, item["date"], item["title"]

    while candidates and len(selected) < limit:
        row = max(candidates, key=rank)
        candidates.remove(row)
        _, item, theme, bucket = row
        if not themes[theme] or len(terms) <= 3 or themes[theme] < 2:
            selected.append(item)
            themes[theme] += 1
            buckets[bucket] += 1
            sources[item["source"]] += 1
            days[item["date"]] += 1
    return selected


def _enrich(items, deadline):
    """Prefer original publication times, retaining dated listings on failure."""
    remaining = deadline - monotonic()
    if not items or remaining < 0.2:
        return
    jobs = {_POOL.submit(read, item["url"]): item for item in items[:12]}
    done, pending = wait(jobs, timeout=min(3, remaining))
    for job in pending:
        job.cancel()
    for job in done:
        item = jobs[job]
        if job.exception():
            continue
        full = job.result()
        if not full["verified"] or full["url"] != item["url"]:
            continue
        if full["date"] != item["date"]:
            item.update(verified=False, timing="官方目录与正文标注的发布日期冲突，暂不计算市场反应。")
            continue
        if "北京时间" in full["timing"]:
            item.update(session=full["session"], timing=full["timing"])
        item["snippet"] = full["snippet"][:400]


def search(query: str, start: str, end: str, limit: int = 10) -> dict:
    """Search official publication dates; calendar alignment happens in the research engine."""
    try:
        left, right = date.fromisoformat(start), date.fromisoformat(end)
    except (ValueError, TypeError):
        return dict(items=[], notes=["检索日期请使用 YYYY-MM-DD。"])
    today = datetime.now(_CN).date()
    if (
        left > right
        or left > today
        or type(limit) is not int
        or not 1 <= limit <= 30
        or not isinstance(query, str)
        or not 1 <= len(query.strip()) <= 100
        or re.search(r"密钥|账号|密码|token|authorization|key|https?:|@|\d{7}", query, re.I)
    ):
        return dict(items=[], notes=["请指定已发生的日期范围和公开财经主题，最多取30条。"])
    key, terms = _topic(query)
    if not key:
        return dict(items=[], notes=["请提供公开财经主题词。"])
    right = min(today, right)
    start, end = left.isoformat(), right.isoformat()
    params = dict(t="zhengce", q=key, n=20, p=0, timetype="timezd", mintime=start, maxtime=end)
    deadline = monotonic() + 12
    jobs = {}
    entries, failed, seen = [], set(), set()
    ranges = {source: [] for source in _ARCHIVES}

    def submit_page(source, page):
        if not 0 <= page <= 600 or (source, page) in seen:
            return
        seen.add((source, page))
        jobs[_POOL.submit(_archive, source, page)] = (source, page)

    def collect(seconds):
        if not jobs:
            return
        done, _ = wait(list(jobs), timeout=max(0, seconds))
        for task in done:
            source, page = jobs.pop(task)
            try:
                batch = task.result()
                entries.extend(batch)
                if page is not None:
                    dates = [date.fromisoformat(item["date"]) for item in batch]
                    ranges[source].append((page, min(dates), max(dates)))
            except (ValueError, OSError, AttributeError, TypeError, KeyError, requests.RequestException):
                failed.add(source)

    for name, url in [("中国政府网政策目录", _GOV), ("中国政府网检索", _API + "?" + urlencode(params))]:
        jobs[_POOL.submit(_government, url)] = (name, None)
    if (today - right).days <= 35:
        jobs[_POOL.submit(_government, _NEWS)] = ("中国政府网要闻", None)
    # Request a small sample of pages spread over the interval. Correct navigation below
    # using the dates returned by each portal (archive page numbers move with new issues).
    span = (right - left).days
    for source, (_, cadence) in _ARCHIVES.items():
        if source == "财政部关税司" and not re.search("关税|贸易|进出口|对美|反制|宏观政策", query):
            continue
        if key in ("CPI", "GDP", "PPI", "PMI") and source != "国家统计局":
            continue
        if key in ("央行", "货币政策", "降准", "降息", "LPR") and source != "中国人民银行":
            continue
        focus = (source == "中国人民银行" and key in ("央行", "货币政策", "降准", "降息", "LPR")) or (
            source == "国家统计局" and key in ("CPI", "GDP", "PPI", "PMI")
        )
        count = min(8 if focus else 4 if source == "中国人民银行" else 3, span // cadence + 1)
        for i in range(count):
            target = left + timedelta(days=round((i + 0.5) * span / count))
            submit_page(source, max(0, (today - target).days // cadence))
        if source == "财政部关税司" and count == 1:
            submit_page(source, (today - left).days // cadence + 1)
    collect(min(6.0, deadline - monotonic()))
    for source, pages in ranges.items():
        if not pages:
            continue
        cadence = _ARCHIVES[source][1]
        for target in (left, right):
            page, first, last = min(
                pages, key=lambda x: min(abs((x[1] - target).days), abs((x[2] - target).days))
            )
            if first <= target <= last:
                continue
            distance = ((first if target < first else last) - target).days
            step = (1 if distance > 0 else -1) * (1 + (abs(distance) - 1) // cadence)
            expected = max(0, page + step)
            submit_page(source, expected)
            if span < 50:
                submit_page(source, expected + 1)
                submit_page(source, expected - 1)
        # Fill holes between sampled pages for narrowly specified release series.
        if (source == "中国人民银行" and key in ("降准", "降息", "LPR", "货币政策", "央行")) or (
            source == "国家统计局" and key in ("CPI", "GDP", "PPI", "PMI")
        ):
            first_page, last_page = min(p[0] for p in pages), max(p[0] for p in pages)
            if last_page - first_page <= 21:
                for page in range(max(0, first_page - 1), last_page + 4):
                    submit_page(source, page)
    collect(deadline - monotonic())
    for job, (source, _) in jobs.items():
        job.cancel()
        failed.add(source)
    items = _select(entries, terms, start, end, limit)
    _enrich(items, deadline)
    notes = ["按官方发布目录及检索结果抽样，按主题和时间分布筛选，无法保证穷尽所有消息。"]
    if failed:
        notes.append("、".join(sorted(failed)) + "的部分请求超时或暂不可用。")
    if not items:
        notes.append("本次没有找到日期和主题均可核对的公开资料，不能据此判断区间内没有相关事件。")
    return dict(items=items, notes=notes)
