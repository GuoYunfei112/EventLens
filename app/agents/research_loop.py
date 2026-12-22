"""Bounded observe → act → check → answer loop. The model chooses its next call.

Only typed financial operations are executable. Source IDs, market datasets and
intermediate observations are issued per conversation by the server.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from time import monotonic
import json
import re
from urllib.parse import urlsplit

from . import (
    discovery_intent as di,
    engines,
    finance_tools,
    market_data,
    quant_research,
    taskplan,
)
from . import web_research, research_recovery as recovery
from .reporting import Workflow, finalize
from studio_api import calendar


TOOLS = {
    "search": "检索公开资料",
    "web_search": "扩展网页搜索",
    "read": "核对原文",
    "market": "获取并清洗行情",
    "prices": "行情及收益",
    "risk": "收益与风险",
    "chart": "收益曲线",
    "correlation": "收益相关性",
    "extreme": "极值筛选",
    "event_study": "市场模型与异常收益",
    "specialist": "专项分析",
    "valuation": "个股历史估值",
    "statements": "上市公司财报",
    "did": "双重差分",
    "iv": "工具变量诊断",
    "rdit": "时间断点",
    "placebo": "安慰剂检验",
    **quant_research.TITLES,
}
NET = {"search", "web_search", "read", "valuation", "statements"}
INPUTS = {
    "market": {"codes", "days", "start", "end", "dataset"},
    "factor_regression": {"risk_free", "hac_lags"},
    "portfolio": {"weights"},
    "rolling": {"window"},
    "event_windows": {"ids", "horizons", "dates"},
    "event_study": {"event", "id", "post"},
    "extreme": {"metric"},
}
BUDGET = 8
MAX_CALLS = 20
MAX_SECONDS = 265
PERCENT = re.compile(r"(?<![\d.])[-+−]?\d+(?:\.\d+)?\s*[%％]")


def _iso(day):
    if not di.valid_day(day):
        raise ValueError("日期请使用 YYYY-MM-DD。")
    return day


def _strings(values, n=6, length=500):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list):
        return []
    return [v.strip()[:length] for v in values[:n] if isinstance(v, str) and v.strip()]


def _term(q):
    if (
        not isinstance(q, str)
        or not 1 <= len(q.strip()) <= 58
        or di.SENSITIVE.search(q)
        or not re.fullmatch(r"[\w一-龥 \-·，、.《》()（）]+", q)
    ):
        raise ValueError("请提供简短的公开检索主题，勿含文件、网址或敏感信息。")
    return q.strip()


def _safe_url(url):
    try:
        u = urlsplit(url)
        return (
            u.scheme in ("http", "https")
            and bool(re.fullmatch(r"(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}", u.netloc))
            and not re.search(r'[\s<>"\\]', url)
        )
    except (ValueError, TypeError):
        return False


def _brief(o, limit):
    raw = json.dumps(o, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return o if len(raw) <= limit else raw[:limit] + "…"


def _keyvals(args):
    return {
        k: v
        for k, v in args.items()
        if k
        in {
            "codes",
            "code",
            "days",
            "start",
            "end",
            "event",
            "post",
            "id",
            "ids",
            "horizons",
            "dates",
            "queries",
            "query",
            "risk_free",
            "hac_lags",
            "weights",
            "window",
            "metric",
            "dataset",
            "limit",
            "outcome",
            "bandwidth",
            "stage",
        }
    }


def _compact_card(card):
    if card["key"].startswith("event_windows"):
        # Remove repeated article titles, keep every event and horizon visible together.
        grouped = {}
        for row in card["rows"]:
            k = row[0].split(" · ")[0]
            item = grouped.setdefault(k, dict(id=k, first_trading_day=row[2], returns={}))
            item["returns"][row[3]] = row[5:-1] if row[4] != "—" else None
        return dict(
            tool=card["key"],
            summary=card["summary"],
            columns=card["columns"][5:-1],
            events=list(grouped.values()),
            partial=bool(card.get("partial")),
        )
    return dict(
        tool=card["key"],
        title=card["title"],
        summary=card.get("summary", "")[:590],
        columns=card.get("columns", []),
        rows=card.get("rows", [])[:16],
        note=card.get("note", "")[:360],
        partial=bool(card.get("partial")),
    )


def _window(q, prev=None):
    # Constrain explicit years and calendar periods without deciding which tools to run.
    text = di.normalized(q)
    text = re.sub(r"(?<=\d)(?=20\d\d年|今年|去年|前年)", ",", text)
    try:
        if (
            di.YEAR.search(text)
            or di.MONTH.search(text)
            or re.search("今年|去年|前年|上个月|上月|本月", text)
        ):
            if not di.DAY.search(text) and not di.RECENT.search(text):
                years = di.YEAR.findall(text)
                if len(years) > 1:
                    if not di.MONTH.search(text):
                        return min(years) + "-01-01", min(max(years) + "-12-31", di._today().isoformat())
                    return None, None
                start, end = di.window(text, prev or {})
                if start and end:
                    return start, min(end, di._today().isoformat())
    except ValueError:
        pass
    return None, None


class Research:
    def __init__(self, body, q, prev, report, source, emit, cancel, specialist):
        from .limits import validate

        self.limits = validate(body.get("limits", {}))
        self.body = body
        self.q = q
        self.prev = prev
        self.r = report
        self.config = source
        self.engine = body["engine"]
        self.today = di._today().isoformat()
        self.online = source["online"] and not re.search(
            r"禁止联网|不能联网|不要联网|仅离线|只用本地|不联网|无需联网", q
        )
        self.config = dict(source, online=self.online)
        self.available = [k for k in TOOLS if self.online or k not in NET]
        self.last_search = None
        if re.search(
            "不要(?:搜|查)新闻|只(?:允许|使用|查|看|搜|从|用)(?:政府|国内)?官方(?:公告|资料|网站|渠道|目录|来源)",
            q,
        ):
            self.available = [k for k in self.available if k != "web_search"]
        self.emit = emit or (lambda *_: None)
        self.workflow = report.get("_workflow") or Workflow(report, body, emit)
        self.cancel = cancel or (lambda: False)
        self.specialist = specialist
        self.start = monotonic()
        self.history = []
        self.sources = {}
        self.issued = {}
        self.datasets = {}
        self.used = set()
        self.attempted = set()
        self.keys = set()
        self.failures = []
        self.bans = {
            k
            for k, v in taskplan.FORBID.items()
            if re.search(taskplan.NO + "(?:" + v + ")", di.normalized(q), re.I)
        }
        self.period = _window(q)
        self.required = recovery.required(q, self.bans)
        self.final_only = self.compact = False
        self.stopped = ""
        self.experiment = {}
        self.samples = {}
        self.completed_plans = set()
        self.r["incomplete"] = []
        self.r["trace"] = []
        self.explicit_macro = bool(
            re.search("宏观|大事记|财经大事|重大事件|哪些.{0,10}(事件|新闻|政策)", q)
            and re.search("影响|大盘|股市|行情|指数|A股|市场|表现|涨跌|回报|收益", q, re.I)
            and not re.search("什么是|如何分析|怎么研究|应该用|如何研究|定义", q)
        )
        if self.required & recovery.METHODS:
            self.explicit_macro = False
        if self.explicit_macro and not re.search(
            "不看行情|不算收益|只列|仅列|只需列|不要计算|仅定性|只定性", q
        ):
            self.required.add("event_windows")
        self.needs_news = bool(
            (
                self.explicit_macro
                or re.search(
                    "降息|加息|降准|加征关税|央行公告|政策发布|宏观事件|新闻|重大事件|检索.{0,10}公告|联网(?:搜索|查询|查找|检索)|网页搜索",
                    q,
                )
            )
            and not re.search(
                "定义|什么是|如何分析|机制是什么|怎么研究|应该用|如何研究|研究设计|不查新闻",
                q,
            )
        )
        if (
            self.required & recovery.METHODS
            and taskplan._dates(di.normalized(q))
            and not recovery.RATE.search(q)
        ):
            self.needs_news = False
        if re.search("风险贡献|组合波动|投资组合风险", q):
            self.required.add("portfolio")
        if re.search("估计.{0,12}贝塔|贝塔系数|计算.{0,16}Beta|回归.{0,18}Beta", q, re.I):
            self.required.add("factor_regression")
        if re.search("画图|画出|绘图|走势图", q) and "chart" not in self.bans:
            self.required.add("chart")
        if re.search(
            r"什么是|怎么理解|如何计算|计算公式|怎么计算|如何解读|定义|原理|如何选择|如何解释",
            q,
        ):
            self.required.clear()
        self.observed_start = None
        self.observed_end = None
        self.reuse = False
        if (
            prev.get("kind") in ("research", "market", "event")
            and not re.search("新话题|新问题|重新开始|重新搜索", q)
            and (
                re.search(
                    "^(再|那|上|只|比如|例如|换|也|继续|改|沿用|窗口|观察至|截至|截止|详细|为什么|具体|对比|去掉|还有|其中|同样|请把|它|这些|第|能否|能不能)|呢[？?。]?$|这几|上述|刚才|前面|对调|你说的|上次|这两个|这两只|这两家|这两支|这对|它们|二者|刚刚|前者|后者|这批|同一",
                    q,
                )
                or (len(q) < 46 and (di.INDEX.search(q) or di.MONTH.search(q)) and not di.YEAR.search(q))
            )
        ):
            self.reuse = True
            self.period = _window(q, prev)
            if (
                prev.get("event")
                and not self.required
                and re.search(
                    "窗口|换成|改为|改成|对调|互换|沿用|^再算|换为|^只看|截至|截止|继续到|观察至", q
                )
                and not re.search("宏观|新事件|风险|相关性|估值|解释", q)
            ):
                self.required.update(
                    k for k in prev.get("steps", []) if k in recovery.METHODS and k not in self.bans
                )
                if "did" in self.required:
                    self.required = {"did"}
            if "event_windows" in prev.get("steps", []) and self.period[0] and len(q) < 23:
                self.needs_news = True
            if (
                not self.period[0]
                and not (self.required & recovery.METHODS or prev.get("event") or recovery.RATE.search(q))
                and prev.get("start")
                and prev.get("end")
                and not di.RECENT.search(q)
                and not di.DAY.search(q)
            ):
                self.period = (prev["start"], prev["end"])
            if self.online and not recovery.RATE.search(q):
                for v in prev.get("evidence", []):
                    if (
                        isinstance(v, dict)
                        and _safe_url(v.get("url", ""))
                        and (not self.period[0] or self.period[0] <= v["date"] <= self.period[1])
                    ):
                        self.sources[v["id"]] = dict(v)
        self._check_stop()

    def _check_stop(self):
        if self.cancel():
            raise InterruptedError("本轮研究已取消。")
        if monotonic() - self.start > self.limits["seconds"]:
            raise TimeoutError("研究已达到本轮时间上限。")

    def note(self, title, detail, state="done"):
        entry = dict(title=title, detail=detail, state=state)
        self.r["plan"].append(entry)
        self.emit(dict(entry, detail=self.workflow.text(detail, "已记录核对结果。")))

    def _observe(self, call, result):
        self.history.append(dict(call=call, observation=_brief(result, 4400)))

    def _limits(self):
        # A productive comparison or a multi-stage study gets extra calls.
        extended = (
            len(self.r["cards"]) >= 3 or bool(self.sources and self.required) or len(self.required) > 1
        )
        rounds, calls = (BUDGET, MAX_CALLS) if extended else (6, 13)
        return min(rounds, self.limits["rounds"]), min(calls, self.limits["calls"])

    def _remaining(self):
        return int(self.limits["seconds"] - (monotonic() - self.start))

    def _state(self, turn):
        recent = []
        budget = 1350 if self.compact else 8300
        for h in reversed(self.history):
            v = _brief(h, min(4400, budget))
            recent.insert(0, v)
            budget -= len(json.dumps(v, ensure_ascii=False))
            if budget < 380:
                break
        packet = dict(
            today=self.today,
            online=self.online,
            market_provider=self.config["provider"],
            available=[] if self.final_only else [k for k in self.available if k not in self.bans],
            turn=turn,
            last_round=self.final_only,
            remaining_calls=0 if self.final_only else max(0, self._limits()[1] - len(self.r["trace"])),
            remaining_seconds=max(1, self._remaining()),
            observations=recent,
            already_computed=sorted(self.keys),
            missing=sorted(self.required - self.keys),
        )
        if "web_search" in packet["available"]:
            packet["search_channels"] = web_research.channels()
        if not self.online or self.config["provider"] == "local":
            packet["local_through"] = calendar()[-1]
        if self.period[0]:
            packet["explicit_period"] = self.period
        if self.sources:
            packet["source_index_fields"] = ["id", "date", "title", "verified"]
            packet["source_index"] = [
                (k, v["date"], v["title"][:58], v["verified"]) for k, v in self.sources.items()
            ]
        if matches := recovery.policy_matches(self.q, self.sources):
            packet["policy_candidates"] = self._source_info(matches[:3], 220)
            packet["policy_instruction"] = (
                "当前可核实的调整公告按发布时间排序。优先读最新的相关决策原文，并用同一个 id 完成指定方法。须指出调整的具体工具和口径，不能证明检索穷尽。"
            )
        if self.experiment:
            packet["primary_experiment"] = _keyvals(self.experiment)
        if self.reuse:
            packet["prior_findings"] = dict(
                question=self.prev.get("request", "")[:260],
                headline=self.prev.get("headline", "")[:320],
                summary=[v[:210] for v in self.prev.get("summary", [])[:2]],
                prior_parameters=self.prev.get("last_params", {}),
                focus_codes=self.prev.get("focus_codes") or recovery.focus(self.prev.get("codes", [])),
                tools=self.prev.get("steps", [])[:9],
            )
        if self.keys:
            # Later searches must not evict the results required to write the report.
            packet["computed_results"] = []
            remaining = 6100
            for c in self.r["cards"]:
                if not self.final_only and any(
                    isinstance(h, dict) and h.get("call") == c["key"] for h in recent
                ):
                    continue
                card = _compact_card(c)
                limit = max(
                    230,
                    remaining // max(1, len(self.r["cards"]) - len(packet["computed_results"])),
                )
                if self.compact:
                    limit = min(limit, 680)
                value = _brief(card, min(limit, 2100))
                packet["computed_results"].append(value)
                remaining -= len(json.dumps(value, ensure_ascii=False))
            if self.failures:
                packet["failed_attempts"] = self.failures[-3:]
        return packet

    def _ask(self, turn):
        self._check_stop()
        msg = (
            "理解问题并选择第一步"
            if turn == 1
            else ("结合证据撰写结论" if self.final_only else "阅读工具结果，判断还需什么证据")
        )
        previous = (
            taskplan.clean_memory(self.prev) if self.reuse or self.prev.get("kind") != "research" else {}
        )
        packet = self._state(turn)
        row = self.workflow.begin_model(msg)
        try:
            decision = engines.propose(
                self.q,
                self.engine,
                previous,
                self.body.get("key", ""),
                self.body.get("model", ""),
                research=packet,
                **({"limits": self.limits} if "limits" in self.body else {}),
                base_url=self.body.get("base_url", ""),
            )
            if not isinstance(decision, dict):
                raise ValueError("本轮模型操作无效。")
        except Exception as exc:
            detail = "本轮模型调用未取得可用结果。"
            if "超时" in str(exc):
                detail = ("模型总结" if self.final_only or self.keys else "研究决策") + "超时。"
            self.workflow.finish(row, detail, "failed")
            raise
        # Summarize the public action only. Drafts and rejected conclusions stay private.
        action = decision.get("action")
        labels = {
            "clarify": "提出补充条件的请求。",
            "unrelated": "完成服务范围判断。",
            "finish": "已提交报告草稿，交由本地程序核验。",
            "explain": "已提交金融概念说明。",
        }
        if action == "tools":
            calls = decision.get("calls")
            n = len(calls) if isinstance(calls, list) else 0
            self.workflow.finish(
                row,
                f"提出 {n} 项工具调用。" if n else "未提供有效的工具清单。",
                "done" if n else "failed",
            )
        elif "intent" in decision:
            self.workflow.finish(row, "已提交分析方案，交由本地规则核对。")
        elif isinstance(action, str) and action in labels:
            self.workflow.finish(row, labels[action])
        else:
            self.workflow.finish(row, "未取得可识别的模型操作。", "failed")
        self._check_stop()
        self.r["engine"] = self.engine
        return decision

    def _add(self, key, card):
        unique = key
        count = 1
        while any(v["key"] == unique for v in self.r["cards"]):
            count += 1
            unique = f"{key}_{count}"
        card = dict(card, key=unique)
        card.setdefault("metrics", {})
        self.r["cards"].append(card)
        self.keys.add(key)
        if card.get("partial"):
            self.r["status"] = "partial"
        self.r["risks"].extend(card.get("risks", []))
        return _compact_card(card)

    def _ids(self, args, max_n):
        ids = args.get("ids")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= max_n
            or not all(isinstance(k, str) and k in self.sources for k in ids)
        ):
            raise ValueError(f"仅可使用本轮搜索已返回的 1 至 {max_n} 个 S 编号。")
        return list(dict.fromkeys(ids))

    def _register(self, v):
        if not isinstance(v, dict) or not _safe_url(v.get("url", "")) or not di.valid_day(v.get("date")):
            return None
        if not v.get("title") or not v.get("source"):
            return None
        seen = next((k for k, item in self.sources.items() if item["url"] == v["url"]), None)
        if seen:
            # A first-party listing can confirm a URL discovered earlier via a news index.
            old = self.sources[seen]
            if old["verified"] or not v.get("verified") or old.get("read"):
                return seen
        if not seen and len(self.sources) >= 36:
            return None
        index = 1
        while f"S{index}" in self.sources:
            index += 1
        key = seen or f"S{index}"
        item = {
            field: str(v.get(field, "")).strip()[:size]
            for field, size in (
                ("title", 150),
                ("snippet", 1500),
                ("source", 85),
                ("timing", 160),
                ("url", 1200),
                ("date", 10),
                ("session", 10),
            )
        }
        item.update(
            id=key,
            verified=v.get("verified") is True
            and di.valid_day(item["session"])
            and item["session"] >= item["date"],
        )
        if v.get("channel"):
            item.update(channel=v["channel"], readable=bool(v.get("readable")), bounds=v.get("bounds"))
        self.sources[key] = item
        return key

    def _source_info(self, ids, limit):
        return [
            dict(
                id=k,
                date=v["date"],
                title=v["title"],
                publisher=v["source"],
                readable=v.get("readable", True),
                snippet=v["snippet"][:limit],
                session_from=v["session"],
                verified=v["verified"],
                timing=v["timing"][:86],
            )
            for k in ids
            if (v := self.sources[k])
        ]

    def _bounds(self, a):
        first, last = self.period
        start = _iso(
            a.get("start") or first or (date.fromisoformat(self.today) - timedelta(days=365)).isoformat()
        )
        end = min(self.today, _iso(a.get("end") or last or self.today))
        if first and not (first <= end and last >= start):
            raise ValueError("检索范围偏离用户指定的研究期间。")
        if first:
            start = max(first, start)
        if last:
            end = min(end, last)
        if end < start:
            raise ValueError("没有已发生的有效研究日期。")
        return start, end

    def _search(self, name, a):
        from . import live_search

        start, end = self._bounds(a)
        qs = a.get("queries") or [a.get("query")]
        if not isinstance(qs, list) or not 1 <= len(qs) <= 3:
            raise ValueError("每次可检索 1 至 3 个主题。")
        queries = list(dict.fromkeys(_term(q) for q in qs))
        limit = a.get("limit", 10)
        if type(limit) != int:
            raise ValueError("条数须为整数。")
        limit = max(1, min(12, limit))
        if any(not self.workflow.text(q, "") for q in queries):
            raise ValueError("请将检索词缩短为公开财经主题。")
        if name == "web_search":
            if len(queries) != 1:
                raise ValueError("扩展搜索每次使用一个公开主题，请把不同主题拆为多次调用。")
        elif recovery.RATE.search(self.q) and not re.search("美联储|美国|欧洲", self.q):
            topic = re.search("降息|降准|加息", self.q)[0]
            queries = list(dict.fromkeys([topic, *queries]))[:3]
        self.search_params = dict(queries=queries, start=start, end=end, limit=limit)
        if name == "search":
            self.last_search = dict(query=queries[0], start=start, end=end, limit=limit)

        def fetch(q):
            try:
                return live_search.search(q, start, end, limit)
            except Exception:
                return dict(items=[], notes=["公开检索暂未成功，请尝试另一来源或检索词。"])

        if name == "web_search":
            self.search_params = dict(query=queries[0], start=start, end=end, limit=limit)
            replies = [web_research.search(queries[0], start, end, limit)]
        else:
            with ThreadPoolExecutor(max_workers=len(queries)) as pool:
                replies = list(pool.map(fetch, queries))
        ids = []
        for i in range(limit):
            for result in replies:
                if i >= len(result["items"]):
                    continue
                row = result["items"][i]
                if not start <= row.get("date", "") <= end:
                    continue
                if name == "web_search":
                    row = dict(
                        row,
                        verified=False,
                        session="",
                        bounds=[start, end],
                        channel=row.get("channel") or "扩展搜索",
                    )
                k = self._register(row)
                if k and k not in ids:
                    ids.append(k)
                if len(ids) == limit:
                    break
            if len(ids) == limit:
                break
        notes = list(dict.fromkeys(msg for r in replies for msg in _strings(r.get("notes", []), 3, 180)))
        if not ids:
            if name == "web_search":
                raise ValueError("扩展检索未取得时段内有明确日期的资料。请尝试更短的关键词或官方目录。")
            raise ValueError("无匹配项，请调整检索词、日期范围或改用 web_search。")
        ids.sort(key=lambda k: self.sources[k]["date"])
        if ids:
            self.observed_start = min(start, self.observed_start or start)
            self.observed_end = max(end, self.observed_end or end)
        title = "、".join(queries)
        channels = replies[0].get("channels", []) if name == "web_search" else ["官方目录"]
        return dict(
            items=self._source_info(ids, 90), channels=channels, notes=notes[:4]
        ), f"{start} 至 {end} · {'、'.join(channels)} · {title} · 找到 {len(ids)} 条资料"

    def _read(self, a):
        from . import live_search

        ids = self._ids(a, 4)

        def read(k):
            try:
                original = self.sources[k]
                page = live_search.read(original["url"])
                if not page.get("snippet"):
                    return None
                if original.get("channel") and (
                    not page.get("verified")
                    or page.get("url") != original["url"]
                    or not di.valid_day(page.get("date"))
                    or not di.valid_day(page.get("session"))
                    or page["session"] < page["date"]
                    or (
                        original.get("bounds")
                        and not original["bounds"][0] <= page["date"] <= original["bounds"][1]
                    )
                ):
                    return None
                if page.get("date") and not di.valid_day(page["date"]):
                    return None
                if page.get("date") and page["date"] > self.today:
                    return None
                return page
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=len(ids)) as pool:
            pages = list(pool.map(read, ids))
        failed = []
        for k, page in zip(ids, pages):
            if not page:
                failed.append(k)
                continue
            row = self.sources[k]
            if (
                page.get("date")
                and self.period[0]
                and not self.period[0] <= page["date"] <= self.period[1]
            ):
                failed.append(k)
                row["verified"] = False
                continue
            if k in self.used and (
                page.get("date") not in (None, "", row["date"])
                or page.get("session") not in (None, "", row["session"])
            ):
                self.r["status"] = "partial"
                self.r["risks"].append(
                    f"{k} 的原文与先前公布时点不一致。已保留原有计算口径，该资料需进一步核对。"
                )
                failed.append(k)
                continue
            if page.get("date") and page["date"] != row["date"] and not page.get("verified"):
                row["verified"] = False
            for field in ("title", "date", "session", "timing", "snippet", "source"):
                if isinstance(page.get(field), str) and page[field]:
                    row[field] = page[field][: 1500 if field == "snippet" else 180]
            if not di.valid_day(row["session"]) or row["session"] < row["date"]:
                row["verified"] = False
            elif page.get("verified"):
                row["verified"] = True
            row["read"] = True
            row["readable"] = True
        if len(failed) == len(ids):
            raise ValueError("原文均未能读取或日期不符，请检查来源或换用其他公告。")
        return (
            dict(
                pages=self._source_info([k for k in ids if k not in failed], 590),
                unreadable=failed,
            ),
            f"读取 {len(ids) - len(failed)} 份原文，编号 {'、'.join(k for k in ids if k not in failed)}"
            + (f"。另有 {len(failed)} 份未核实。" if failed else ""),
        )

    def _codes(self, values):
        if not isinstance(values, list) or not 1 <= len(values) <= 8:
            raise ValueError("codes 应为 1 至 8 个标的组成的数组。")
        codes = []
        for v in values:
            if not isinstance(v, str) or len(v) > 24 or di.SENSITIVE.search(v):
                raise ValueError("请核实证券标识。")
            if v in ("大盘", "A股", "A股市场", "上证综合指数"):
                v = "000001"
            code = market_data.resolve_symbol(v, self.online and self.config["provider"] != "local")
            if code not in codes:
                codes.append(code)
        if (
            re.search("美股|港股|纳斯达克|道琼斯|标普500|恒生指数|日经225", self.q, re.I)
            and not re.search("A股|上证|国内|沪深|创业板|中证|内地|中国股市", self.q, re.I)
            and not taskplan.SYMBOL.search(self.q)
        ):
            raise ValueError(
                "行情工具目前覆盖受支持的沪深指数与A股，不能替代指定境外标的。可分析公开资料并说明行情缺口。"
            )
        return codes

    def _dataset(self, a, event=None):
        ref = a.get("dataset")
        if ref:
            if not isinstance(ref, str) or ref not in self.datasets:
                raise ValueError("请使用有效的 D 编号。")
            if set(a) & {"codes", "start", "end", "days"}:
                raise ValueError("选择 D 编号后无需重复提供代码与日期。")
            return ref, self.datasets[ref]
        codes = self._codes(a.get("codes") or (self.prev.get("codes") if self.reuse else None))
        end = _iso(a["end"]) if a.get("end") else None
        start = _iso(a["start"]) if a.get("start") else None
        days = a.get("days", 60)
        if type(days) != int or not 1 <= days <= 4000:
            raise ValueError("days 应为 1 至 4000 交易日。")
        if start and a.get("days"):
            raise ValueError("起止日期和最近交易日数量请二选一。")
        if self.period[0] and not event:
            end = min(end or self.period[1], self.period[1])
            if not start and not a.get("days"):
                start = self.period[0]
            if end < self.period[0]:
                raise ValueError("行情区间与用户要求不一致。")
            if start and start < self.period[0]:
                start = self.period[0]
        if self.reuse and not start and not end and not event:
            end = self.prev.get("end")
            if not a.get("days"):
                start = self.prev.get("start")
        if not event and not start and not end and not a.get("days") and self.datasets:
            matches = [k for k, s in self.datasets.items() if s["meta"]["codes"] == codes]
            if matches:
                return matches[-1], self.datasets[matches[-1]]
        args = dict(start=start, end=end, days=days)
        if event:
            args.update(start=None, event=event, post=a.get("post", 5))
        cache_key = json.dumps(
            [
                codes,
                {k: v for k, v in args.items() if k != "days" or not (start or event)},
            ],
            sort_keys=True,
        )
        if cache_key in self.issued:
            ref = self.issued[cache_key]
            return ref, self.datasets[ref]
        # Each call can fetch at most one snapshot. MAX_CALLS bounds the total.
        # Two event dates can each require a different pre-event fitting period.
        snap = market_data.get_market(codes, **args, **self.config)
        ref = f"D{len(self.datasets) + 1}"
        self.datasets[ref] = snap
        self.issued[cache_key] = ref
        m = snap["meta"]
        self.note(
            "核对行情",
            f"{ref} · {m['source']} · {'、'.join(snap['names'].values())} · {m['start']} 至 {m['end']} · {m['count']} 日",
        )
        self.r["risks"].extend(m["warnings"] + m["gaps"])
        if m["gaps"]:
            self.r["status"] = "partial"
        if not self.r["meta"]:
            self.r["meta"] = dict(m)
        return ref, snap

    def _event_date(self, a):
        user_dates = taskplan._dates(di.normalized(self.q))
        if "id" in a:
            k = a["id"]
            if not isinstance(k, str) or k not in self.sources or not self.sources[k]["verified"]:
                raise ValueError("请用已核实的 S 编号。")
            row = self.sources[k]
            if recovery.RATE.search(self.q) and self.required & recovery.METHODS:
                matches = recovery.policy_matches(self.q, self.sources)
                if not matches or k not in matches:
                    raise ValueError(
                        "此来源未核实所问的利率或准备金率调整。请读决策原文并核对调整工具和方向。"
                    )
                if row["date"] < self.sources[matches[0]]["date"]:
                    raise ValueError(f"检索中有日期更近的调整公告 {matches[0]}，请先核对其口径。")
            day = row["session"]
            dates = calendar()
            aligned = next((v for v in dates if v >= day), day) if dates and day >= dates[0] else day
            if (
                user_dates
                and user_dates[0] != recovery.cutoff(self.q)
                and user_dates[0] not in (row["date"], day, aligned)
            ):
                raise ValueError("所选来源与用户指定事件日不符，请核实原公告。")
            self.used.add(k)
            return aligned
        prior = self.prev.get("event") if self.reuse and not recovery.RATE.search(self.q) else None
        if prior and len(user_dates) == 1 and user_dates[0] == recovery.cutoff(self.q):
            user_dates = []
            a = dict(a, event=prior)
        if user_dates and user_dates[-1] == recovery.cutoff(self.q):
            user_dates = user_dates[:-1]
        event = _iso(a.get("event") or (user_dates[0] if user_dates else prior))
        if event not in user_dates:
            if event == prior:
                source = self.prev.get("last_params", {}).get("id")
                if source:
                    return self._event_date({"id": source})
            else:
                raise ValueError("事件日须来自用户明确指定的日期或经核实的 S 编号。")
        return event

    def _experiment(self, name, a):
        if (
            not a.get("id")
            and not taskplan._dates(di.normalized(self.q))
            and (not self.reuse or recovery.RATE.search(self.q))
        ):
            matches = recovery.policy_matches(self.q, self.sources)
            if len(matches) == 1 and a.get("event") in (
                None,
                self.sources[matches[0]]["date"],
                self.sources[matches[0]]["session"],
            ):
                a["id"] = matches[0]
        day = self._event_date(a)
        prev = self.prev if self.reuse else {}
        if self.experiment and recovery.RATE.search(self.q) and day != self.experiment["event"]:
            raise ValueError("本轮按已选政策时点估计，其他日期不能用作同一事件的稳健性检验。")
        if (
            prev.get("event")
            and not recovery.RATE.search(self.q)
            and not taskplan._dates(di.normalized(self.q))
            and re.search("窗口|对调|互换|沿用|条件不变", self.q)
            and day != prev["event"]
        ):
            raise ValueError("本轮只改变估计条件，请沿用上次主分析的事件时点。")
        values = recovery.targets(self.q, prev, a.get("codes"), name)
        codes = self._codes(values)
        if len(codes) != (1 if name == "rdit" else 2):
            raise ValueError("时间断点选一只证券，双差、安慰剂和工具变量诊断需按顺序提供两只不同证券。")
        post = a.get("post", prev.get("post", 5))
        width = a.get("bandwidth", prev.get("bandwidth", 15))
        outcome = a.get("outcome", prev.get("outcome", "return"))
        clean = di.normalized(self.q)
        if match := re.search(
            r"(?:窗口|事后|改成|改为|改用|换成|后)(?:改为|为|改成)?(\d+)个?(?:交易日|日|天)",
            clean,
        ):
            post = int(match[1])
        if match := re.search(r"带宽(?:为|取|改为|改成)?(\d+)", clean):
            width = int(match[1])
        if re.search("收益|涨跌|回报", clean) and not re.search("成交量|量能|放量", clean):
            outcome = "return"
        elif re.search("成交量|量能|放量", clean) and not re.search("收益|涨跌|回报", clean):
            outcome = "volume"
        if post not in (5, 10) or width not in (10, 15, 20) or outcome not in ("volume", "return"):
            raise ValueError("双差窗口选5或10，时间断点带宽选10、15或20，指标选volume或return。")
        cap = recovery.cutoff(self.q) or (prev.get("asof_limit") if day == prev.get("event") else None)
        end = min(
            _iso(a.get("end") or self.today),
            self.period[1] or self.today,
            cap or self.today,
            self.today,
        )
        if day > end:
            raise ValueError("事件日晚于本次研究的观察上限。")
        plan = dict(
            kind="event",
            event=day,
            codes=codes,
            steps=[name],
            post=int(post),
            bandwidth=int(width),
            outcome=outcome,
            end=end,
        )
        stage = taskplan.event_stage(clean)
        if stage is None and prev.get("event") == day and not recovery.cutoff(self.q):
            stage = prev.get("stage")
        if stage is not None:
            plan["stage"] = stage
        return plan

    def _quant(self, name, a):
        extra = set(a) - INPUTS["market"] - INPUTS.get(name, set())
        if extra:
            raise ValueError("参数不匹配，请核对工具说明。")
        a = dict(a)
        event = None
        kwargs = {k: a[k] for k in INPUTS.get(name, set()) - INPUTS["market"] if k in a}
        if name == "event_windows" and "dates" in a:
            from .user_windows import specification

            if "ids" in a or a.get("dataset"):
                raise ValueError("自选日期和公告编号分开计算，自选日期请明确证券代码。")
            spec = specification(
                self.q,
                a["dates"],
                a.get("horizons", [1, 5, 20]),
                not self.online or self.config["provider"] == "local",
            )
            kwargs = dict(events=spec["events"], horizons=spec["horizons"], before=spec["before"])
            a.update(start=spec["start"], end=min(_iso(a.get("end") or spec["end"]), spec["end"]))
            a.pop("days", None)
            self.r["risks"].append("U 编号代表用户指定的观察日，未核验当日新闻或具体披露时间。")
        elif name == "event_windows":
            ids = self._ids(a, 16)
            rows = [self.sources[k] for k in ids if self.sources[k]["verified"]]
            if not rows:
                raise ValueError("未核对任何事件的发布时间，请先 read 原文或换用官方来源。")
            if len(rows) < len(ids):
                self.r["risks"].append("部分线索尚未核实时点，未用于窗口计算。")
                self.r["status"] = "partial"
            self.used.update(v["id"] for v in rows)
            kwargs = dict(
                events=[{k: v[k] for k in ("id", "session", "title")} for v in rows],
                horizons=a.get("horizons", [1, 5, 20]),
            )
            if not a.get("dataset"):
                a.setdefault("codes", ["000001"])
                # A later baseline, risk or chart query may reuse this same D id.
                # Include the entire requested period, even before its first event.
                a["start"] = self.period[0] or self.observed_start or min(row["session"] for row in rows)
                a["end"] = a.get("end") or self.period[1] or self.observed_end or self.today
                a.pop("days", None)
        if name == "event_study":
            event = self._event_date(a)
            if self.period[1] and not a.get("dataset"):
                a["end"] = min(_iso(a.get("end") or self.today), self.period[1])
            kwargs = dict(event=event, post=a.get("post", 5))
        ref, s = self._dataset(a, event)
        m = s["meta"]
        obs = dict(
            dataset=ref,
            codes=m["codes"],
            names=s["names"],
            source=m["source"],
            start=m["start"],
            end=m["end"],
            count=m["count"],
            gaps=m["gaps"][:3],
            basis=m["basis"],
        )
        if name == "market":
            return obs, f"{ref} 可用于后续分析，共 {m['count']} 个共同交易日"
        card = (quant_research.run if name in quant_research.TITLES else finance_tools.run)(
            name, s, **kwargs
        )
        obs["result"] = self._add(name, card)
        return obs, card["summary"][:190]

    def _tool(self, name, args):
        if name not in self.available or name in self.bans:
            raise ValueError("该操作未开放、已关闭联网或被本轮明确排除。")
        if name in ("search", "web_search"):
            return self._search(name, args)
        if name == "read":
            return self._read(args)
        if name == "specialist" or name in recovery.METHODS:
            plan = self._experiment(name, args) if name != "specialist" else None
            if plan:
                signature = json.dumps(plan, sort_keys=True)
                if signature in self.completed_plans:
                    raise ValueError("同一事件和规格已有计算结果，请直接引用。")
            result = self.specialist(plan) if plan else self.specialist()
            actual = [v for v in result.get("cards", []) if v["key"] not in self.bans]
            if not actual or (plan and name not in [v["key"] for v in actual]):
                raise ValueError(result.get("headline") or "没有产生所需估计，请核实事件和样本。")
            cards = [self._add(v["key"], v) for v in actual]
            meta = result["meta"]
            self.r["meta"] = meta
            self.samples[f"E{len(self.samples) + 1}"] = meta
            if not self.experiment or (
                name in self.required and not self.required.intersection(self.experiment.get("steps", []))
            ):
                self.r["design"] = result["design"]
            self.r["risks"].extend(result["risks"])
            if plan:
                self.completed_plans.add(signature)
                if not self.experiment or (
                    name in self.required
                    and not self.required.intersection(self.experiment.get("steps", []))
                ):
                    self.experiment = dict(plan)
                    source_id = args.get("id") or (
                        self.prev.get("last_params", {}).get("id")
                        if self.reuse and self.prev.get("event") == plan["event"]
                        else None
                    )
                    if source_id and source_id in self.sources:
                        self.experiment["id"] = source_id
                self.executed_params = dict(_keyvals(plan))
                if args.get("id"):
                    self.executed_params["id"] = args["id"]
                if recovery.RATE.search(self.q):
                    self.r["risks"].append(
                        "以选定来源的披露时点界定冲击。检索无法保证覆盖全部政策工具，不能据此断言是最近一次调整。"
                    )
                if len(plan["codes"]) == 2 and name != "iv":
                    self.r["risks"].append(
                        "比较顺序为"
                        + " 相对 ".join(plan["codes"])
                        + "。两者可能同时受到冲击，组别顺序本身不能确立处理暴露差异。"
                    )
            if result["status"] != "complete":
                self.r["status"] = "partial"
                self.r["incomplete"].extend(result.get("incomplete", []))
            return dict(answer=result["headline"], tools=cards, limits=result["risks"][:4]), result[
                "headline"
            ][:160]
        if name in ("valuation", "statements"):
            if self.config["provider"] not in ("auto", "baostock"):
                raise ValueError("估值与财报工具需要使用 BaoStock，当前来源不匹配。")
            from . import company_research

            code = self._codes([args.get("code")])[0]
            start, end = self._bounds(args)
            card = company_research.run(name, code, start, end)
            self.r["meta"] = self.r["meta"] or dict(
                source=card.get("source", "BaoStock"),
                codes=[code],
                requested_start=start,
                requested_end=end,
                basis=card.get("note", "")[:140],
            )
            return self._add(name, card), card["summary"][:180]
        return self._quant(name, args)

    def execute_call(self, call):
        self._check_stop()
        if not isinstance(call, dict):
            call = {}
        name = call.get("tool")
        if not isinstance(name, str) or name not in TOOLS:
            name = "invalid"
        args = call.get("args", {})
        if not isinstance(args, dict) or len(str(args)) > 1600:
            args = {}
        title = TOOLS.get(name, "工具检查")
        purpose = {
            "search": "查找研究区间内的公开资料。",
            "web_search": "扩展公开资料的检索范围。",
            "read": "核实来源日期和可用的公开信息。",
            "market": "核对标的、交易日和数据口径。",
            "specialist": "执行本地专项分析。",
            "invalid": "检查工具是否可用。",
        }.get(name, f"执行{title}，核对样本及指标。")
        if name in recovery.METHODS:
            args = dict(
                args,
                codes=recovery.targets(self.q, self.prev if self.reuse else {}, args.get("codes"), name),
            )
        row = self.workflow.begin(name, title, purpose, _keyvals(args), timed=True)
        skipped = name not in self.available or name in self.bans
        try:
            # An attempted calculation can become valid once the same S ids have been verified.
            evidence = []
            if name in recovery.METHODS or name in {"event_windows", "event_study"}:
                ids = args.get("ids") if name == "event_windows" else [args.get("id")]
                if isinstance(ids, list):
                    evidence = [
                        (k, item["date"], item["session"])
                        for k in ids
                        if isinstance(k, str) and (item := self.sources.get(k)) and item["verified"]
                    ]
            signature = json.dumps([name, args, evidence], sort_keys=True, allow_nan=False)
            if signature in self.attempted:
                skipped = True
                raise ValueError("该调用已执行，请使用上轮结果或调整参数。")
            self.attempted.add(signature)
            output, detail = self._tool(name, args)
            if name in recovery.METHODS:
                row["params"].update(self.executed_params)
            if name in {"search", "web_search"}:
                row["params"] = self.search_params
            ok = True
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            ArithmeticError,
            RuntimeError,
            OSError,
        ) as exc:
            detail = (
                str(exc)[:230]
                if isinstance(exc, ValueError)
                else "输入不可用或工具暂时不可用，请更换方法或参数。"
            )
            if di.SENSITIVE.search(detail) or not self.workflow.text(detail, ""):
                detail = "请核实工具参数，敏感内容不展示。"
            output = dict(error=detail)
            ok = False
            self.failures.append((title, detail))
        detail = self.workflow.text(detail, "工具返回了分析结果。" if ok else "工具未取得可用结果。")
        self.workflow.finish(row, detail, "done" if ok else "skipped" if skipped else "failed")
        self._observe(name, output)
        self.r["plan"].append(dict(title=title, detail=detail, state="done" if ok else "skipped"))
        params = row["params"] if ok else {}
        self.r["trace"].append(
            dict(
                step=len(self.r["trace"]) + 1,
                tool=name,
                params=params,
                ok=ok,
                detail=detail,
            )
        )

    def _recover_search(self):
        # Some CLI models confuse their disabled native tools with the separate
        # Python dispatcher. Supply a genuine observation before asking again.
        from .macro import topic

        start, end = self.period
        queries = [topic(self.q)] if topic(self.q) else ["宏观政策", "经济运行", "货币政策"]
        a = dict(queries=queries)
        if start and end:
            a.update(start=start, end=end)
        self.execute_call(
            dict(
                tool="search",
                args=a,
                purpose="先核对公开发布记录，再按证据选择分析方法",
            )
        )

    def _recover_evidence(self):
        """One bounded escalation after an empty search or an unread indexed lead."""
        if (
            not self.online
            or not self.needs_news
            or self.final_only
            or self._remaining() < 55
            or len(self.r["trace"]) >= self._limits()[1]
        ):
            return False
        tried = {step["tool"] for step in self.r["trace"]}
        if (
            not self.sources
            and self.last_search
            and "web_search" not in tried
            and "web_search" in self.available
        ):
            self.execute_call(dict(tool="web_search", args=self.last_search))
            return True
        if "read" not in tried and self.sources and not any(s["verified"] for s in self.sources.values()):
            ids = [k for k, s in self.sources.items() if s.get("channel") and s.get("readable")]
            if ids:
                self.execute_call(dict(tool="read", args={"ids": ids[:4]}))
                return True
        return False

    def _review(self, d):
        text = " ".join(
            _strings(d.get("headline"), 1)
            + _strings(d.get("paragraphs"), 9, 900)
            + _strings(d.get("risks"))
        )
        if not text.strip() or not _strings(d.get("headline"), 1):
            return "请直接回答问题，写明可用证据和局限。"
        if d.get("action") == "finish" and not self.keys and not self.sources:
            return "没有工具结果，请说明实际缺口。"
        if self.needs_news and not self.sources and d.get("action") not in ("unrelated", "clarify"):
            return "没有取得可核实的报道，请勿用记忆补全具体事件。"
        if self.sources and re.search("工具.{0,6}(未连接|不可用|不支持|未接通)|工具清单为空", text):
            return "宿主已有真实检索结果，直接根据 observations 选择操作。"
        if re.search(r"https?://|www\.|javascript:|data:text/|\[S[^\d]", text, re.I):
            return "来源只能引用 [S编号]，请去掉链接或非标准标记。"
        ids = set(re.findall(r"(?<![A-Za-z0-9])S[0-9]+(?![A-Za-z0-9])", text)) | set(
            _strings(d.get("sources"), 20)
        )
        if ids - self.sources.keys():
            return "存在未经检索的来源编号，请仅引用实际返回的编号。"
        if (
            "event_windows" in self.keys
            and not self.keys & {"factor_regression", "did", "rdit"}
            and re.search(
                "不具统计显著性|具有统计显著性|通过.{0,5}显著性检验|显著高于|显著低于",
                text,
            )
        ):
            return "窗口比较只算了描述性指标，未检验统计显著性，不能推断显著或不显著。"
        if (
            self.experiment
            and recovery.RATE.search(self.q)
            and re.search(
                r"(?:最近一次|最后一次|最新一次).{0,8}(?:降息|加息|降准)(?:是|为|发生在|于|在)|(?:就是|即为|确认是|确为)(?:最近|最新)",
                text,
            )
        ):
            return "只能说明检索范围内选用的公告及政策类型，不能认定这就是最近一次。"
        if self.experiment and self.experiment["steps"] == ["did"]:
            if re.search(
                "证明.{0,6}平行趋势|(?:双差|双重差分|DID).{0,8}(?:为|等于|是)?[+−-]?\\d+\\.\\d+[%％]",
                text,
                re.I,
            ):
                return "请按双差的原始对数点单位表述，事前检验不能证明平行趋势。"
        if self.keys & {
            "event_windows",
            "event_study",
            "did",
            "rdit",
            "iv",
        } and re.search("证明了?.{0,18}导致|直接导致|确定是.{0,16}所致|证实了因果", text):
            return "窗口表现不能确认事件的因果效应，请改为描述观察并讨论其他解释。"
        if (
            self.period[1]
            and self.period[1][5:] != "12-31"
            and re.search(r"全年(?:累计|收[益盘]|回报|涨|跌|下跌|上涨|表现|呈|回撤)", text)
        ):
            end = self.period[1] or "未知"
            start = self.period[0] or "未知"
            return f"观察数据未满全年（实际区间 {start} 至 {end}），须按表中实际起止日描述。"
        if self.history or d.get("action") == "finish":
            facts = json.dumps(
                [
                    [{k: c.get(k) for k in ("rows", "summary", "note")} for c in self.r["cards"]],
                    self.prev.get("computed_percentages", []) if self.reuse else [],
                    list(self.sources.values()),
                    self.q,
                ],
                ensure_ascii=False,
            )

            def numbers(s):
                return {
                    abs(float(n[:-1].replace("−", "-"))) for n in PERCENT.findall(s.replace("–", " "))
                }

            unknown = numbers(text) - numbers(facts)
            if unknown:
                values = "、".join(f"{v:g}%" for v in sorted(unknown)[:5])
                return (
                    f"有百分数未在结果中出现（{values}），请严格使用表格原值和单位，删除自行推算的数字。"
                )
            if self.keys & {
                "event_windows",
                "risk",
                "prices",
                "portfolio",
                "factor_regression",
            }:
                signed = {float(v[:-1].replace("−", "-")) for v in PERCENT.findall(facts)}
                for match in re.finditer(
                    r"(上涨|下跌|下降|涨幅为|跌幅为|[+−-])\s*(\d+(?:\.\d+)?)%", text
                ):
                    direction = -1 if match[1] in ("下跌", "下降", "跌幅为", "−", "-") else 1
                    if direction * float(match[2]) not in signed:
                        return "涨跌方向与工具原值不符，请检查正负号或删除未核实的表述。"
        return ""

    def _deliver(self, d):
        r = self.r
        head = (_strings(d.get("headline"), 1) or [""])[0]
        paragraphs = _strings(d.get("paragraphs"), 9, 900)
        cites = set(_strings(d.get("sources"), 20)) | set(
            re.findall(
                r"(?<![A-Za-z0-9])S\d+(?![A-Za-z0-9])",
                " ".join([head] + paragraphs + _strings(d.get("risks"))),
            )
        )
        ids = [k for k in self.sources if k in cites | self.used]
        if not ids and self.observed_start and (self.needs_news or not r["cards"] or not d):
            ids = list(self.sources)[:8]
        if ids:
            picked = [self.sources[k] for k in ids]
            self._add(
                "sources",
                dict(
                    title="公开资料与时间依据",
                    summary=f"选取 {len(ids)} 份公开资料，点击编号可查原文。",
                    columns=["编号", "发布日期", "公开资料", "日期依据"],
                    rows=[
                        [
                            v["id"],
                            v["date"],
                            (v["source"] + " · " if v.get("channel") else "") + v["title"],
                            v["timing"] if v["verified"] else "检索线索，时点待核",
                        ]
                        for v in picked
                    ],
                    sources=[
                        dict(id=v["id"], title=v["id"] + " · " + v["title"], url=v["url"]) for v in picked
                    ],
                    note="按问题实时检索和筛选，覆盖范围受检索渠道及可访问性限制。没有精确发布时间时按保守时点对齐。",
                ),
            )
            if not r["meta"]:
                r["meta"] = dict(source="公开资料检索", count=len(ids))
        data = {k: s["meta"] for k, s in self.datasets.items()} | self.samples
        if len(data) > 1 or (
            data
            and any(
                c.get("snapshot_id") and c["snapshot_id"] != r["meta"].get("snapshot_id")
                for c in r["cards"]
            )
        ):
            r["meta"] = dict(
                source=" / ".join(dict.fromkeys(m["source"] for m in data.values())),
                codes=list(dict.fromkeys(c for m in data.values() for c in m.get("codes", []))),
                datasets=data,
                basis="各项分析分别使用对应数据集，取数区间见分析过程。",
            )
        missing = self.required - self.keys
        if missing:
            for k in sorted(missing):
                title = TOOLS[k]
                r["pending"].append(title)
                detail = next(
                    (msg for tool, msg in reversed(self.failures) if tool == title),
                    "没有得到该方法的有效结果。",
                )
                r["incomplete"].append(title + "未完成。" + detail)
        if self.stopped:
            r["incomplete"].append(self.stopped)
        if self.experiment:
            exp = self.experiment
            src = self.sources.get(exp.get("id"))
            first = next((c for c in r["cards"] if c["key"] in exp["steps"]), {})
            session = (first.get("params") or {}).get("event", exp["event"])
            r["study"] = dict(
                method=TOOLS[exp["steps"][0]],
                codes=exp["codes"],
                event=session,
                publication=src["date"] if src else "",
                source_id=exp.get("id"),
                title=src["title"] if src else "",
                window=(
                    "事前 20 日，事后 " + str(exp["post"]) + " 日"
                    if exp["steps"][0] in ("did", "placebo")
                    else "两侧各 " + str(exp["bandwidth"]) + " 日"
                    if "rdit" in exp["steps"]
                    else "事前 20 日，事后 20 日"
                ),
            )
        if missing & recovery.METHODS:
            head, paragraphs = recovery.fallback(r["cards"], missing, TOOLS)
            if not r["cards"] and r["incomplete"]:
                paragraphs = r["incomplete"][:1]

        if "event_windows" in self.keys and not self.keys & recovery.METHODS:
            r["design"] = dict(
                method="事件窗口收益比较",
                reason="按可交易日对齐各事件，比较短期和后续市场表现。",
                claim="同期还有其他信息，不能单凭窗口涨跌识别因果关系。",
            )
        if r["cards"]:
            if not head:
                head, paragraphs = recovery.fallback(r["cards"], missing, TOOLS)
            if missing or not d:
                r["status"] = "partial"
        else:
            status = d.get("action")
            r["status"] = status if status in ("clarify", "unrelated", "explain") else "unavailable"
            if self.failures:
                r["risks"].append(self.failures[-1][1])
            if not head:
                head = "未能取得足以回答本题的可靠资料。" + (
                    "请查看下方执行记录。"
                    if self.online
                    else "当前已关闭联网取数，可改用本地行情或开启联网后重试。"
                )
        if r["status"] == "unrelated":
            head = "我可以帮助你研究金融市场、公司财务和投资风险。"
            paragraphs = ["例如，可以比较两只指数的风险，或查找一项政策发布后市场如何变化。"]
        r.update(
            headline=head,
            paragraphs=paragraphs,
            suggestions=_strings(d.get("suggestions"), 3, 110),
        )
        r["risks"].extend(_strings(d.get("risks"), 5, 340))
        if r["status"] not in ("unrelated", "unavailable"):
            m = r["meta"]
            primary = self.experiment.get("codes") or recovery.focus(m.get("codes", []))
            if not self.experiment:
                pair = next(
                    (
                        s["meta"]["codes"]
                        for s in self.datasets.values()
                        if len(s["meta"]["codes"]) == 2
                        and not any(x in market_data.INDEXES for x in s["meta"]["codes"])
                    ),
                    None,
                )
                primary = pair or primary or (self.prev.get("codes", []) if self.reuse else [])
            r["memory"] = dict(
                kind="research",
                request=self.q[:500],
                headline=head[:380],
                summary=paragraphs[:3],
                computed_percentages=list(
                    dict.fromkeys(
                        p
                        for c in r["cards"]
                        if c["key"] != "sources"
                        for p in PERCENT.findall(
                            json.dumps([c.get("summary"), c.get("rows")], ensure_ascii=False)
                        )
                    )
                )[:180],
                limits=r["risks"][:4],
                design=r["design"],
                steps=[p["tool"] for p in r["trace"] if p["ok"]],
                codes=primary,
                focus_codes=primary,
                event=self.experiment.get("event"),
                asof_limit=recovery.cutoff(self.q)
                or (
                    self.prev.get("asof_limit")
                    if self.reuse and self.prev.get("event") == self.experiment.get("event")
                    else None
                ),
                **{
                    k: v
                    for k, v in self.experiment.items()
                    if k in ("post", "bandwidth", "outcome", "stage")
                },
                # A model may search several narrower periods. Follow-ups inherit
                # the user's scope, not just the months covered by those calls.
                start=self.period[0] or self.observed_start or m.get("start"),
                end=self.period[1] or self.observed_end or m.get("end"),
                last_params=_keyvals(self.experiment)
                or next((p["params"] for p in reversed(r["trace"]) if p["ok"]), {}),
                evidence=[
                    dict(self.sources[k], snippet=self.sources[k]["snippet"][:240])
                    for k in sorted(ids, key=lambda i: i != self.experiment.get("id"))[:12]
                ],
            )
        result = finalize(r, [], sorted(self.bans))
        if len(result["cards"]) != len(r["cards"]):
            result["memory"] = {}
        return result

    def _complete_method(self):
        """Repair a missing explicit calculation only with user or verified parameters."""
        remaining = self.required - self.keys
        if len(remaining) != 1 or not remaining <= recovery.METHODS or self._remaining() < 35:
            return False
        method = next(iter(remaining))
        if self.experiment or any(t["tool"] == method for t in self.r["trace"]):
            return False
        prev = self.prev if self.reuse else {}
        codes = recovery.targets(self.q, prev, None, method)
        if not codes or len(codes) != (1 if method == "rdit" else 2):
            return False
        args = dict(codes=codes)
        dates = taskplan._dates(di.normalized(self.q))
        candidates = recovery.policy_matches(self.q, self.sources)
        if dates and dates[0] != recovery.cutoff(self.q):
            args["event"] = dates[0]
        elif len(candidates) == 1:
            args["id"] = candidates[0]
        elif prev.get("event") and not self.needs_news:
            args["event"] = prev["event"]
        elif not self.needs_news and len(self.used) == 1:
            args["id"] = next(iter(self.used))
        else:
            return False
        if len(self.r["trace"]) >= self._limits()[1]:
            return False
        self.execute_call(dict(tool=method, args=args))
        return True

    def run(self):
        answer = {}
        revised = False
        evidence_fixes = 0
        for turn in range(1, self.limits["rounds"] + 1):
            try:
                rounds, cap = self._limits()
                if turn >= rounds or len(self.r["trace"]) >= cap or self._remaining() < 70:
                    self.final_only = True
                if self.final_only and not self.compact:
                    self._complete_method()
                d = self._ask(turn)
                if turn == 1 and "intent" in d:
                    return d
                action = d.get("action")
                if action == "tools" and not self.final_only:
                    calls = d.get("calls")
                    if not isinstance(calls, list) or not calls:
                        self._observe("review", {"error": "请提供非空的 calls 数组。"})
                        continue
                    for call in calls[:4]:
                        if len(self.r["trace"]) >= self._limits()[1] or self._remaining() < 55:
                            self.final_only = True
                            break
                        self.execute_call(call)
                        if (
                            self.required & recovery.METHODS
                            and recovery.RATE.search(self.q)
                            and isinstance(call, dict)
                            and call.get("tool") == "read"
                        ):
                            candidates = recovery.policy_matches(self.q, self.sources)
                            if len(candidates) == 1 and self.sources[candidates[0]].get("read"):
                                self._complete_method()
                        if (
                            self.experiment
                            and self.required & recovery.METHODS
                            and not self.required - self.keys
                            and recovery.RATE.search(self.q)
                            and not re.search("分别|多个窗口|同时|稳健|比较不同", self.q)
                        ):
                            self.final_only = True
                            break
                    if (
                        self.reuse
                        and self.experiment
                        and not self.required - self.keys
                        and re.search("事后窗口|窗口改|改用.{0,5}交易日|条件不变", self.q)
                    ):
                        self.final_only = True
                    continue
                if action == "tools":
                    if (
                        turn < self.limits["rounds"]
                        and self.keys
                        and not self.compact
                        and self._remaining() > 12
                    ):
                        self.compact = True
                        self._observe("review", dict(error="取证阶段已结束，请直接 finish。"))
                        continue
                    self.stopped = "取证预算已用完，模型仍要求继续调用工具。已按现有证据整理结果。"
                    break
                if action != "unrelated" and self._recover_evidence():
                    continue
                missing = self.required - self.keys
                if missing and not self.final_only and action != "unrelated" and self._complete_method():
                    self.final_only = not bool(self.required - self.keys)
                    continue
                if (
                    not self.final_only
                    and self.needs_news
                    and self.online
                    and not self.attempted
                    and not self.sources
                    and action != "unrelated"
                ):
                    self._recover_search()
                    continue
                if (
                    not self.final_only
                    and not revised
                    and (missing or (action == "finish" and not self.keys and not self.sources))
                ):
                    if (
                        not missing or (self.online or not self.explicit_macro)
                    ) and action != "unrelated":
                        self._observe(
                            "review",
                            {
                                "error": "请核对 missing，调用相应工具。双差可直接传股票代码与已核实的来源 id，窗口收益不能替代双差。若仍缺数据请如实说明。"
                            },
                        )
                        revised = True
                        continue
                if issue := self._review(d):
                    if (
                        turn < self.limits["rounds"]
                        and self._remaining() > 12
                        and evidence_fixes < 2
                    ):
                        self._observe("review", dict(error=issue))
                        evidence_fixes += 1
                        continue
                    self.stopped = "模型总结未通过证据核验，已保留原始工具结果。" + issue
                    break
                answer = d
                break
            except InterruptedError:
                raise
            except (ValueError, TimeoutError) as exc:
                if turn == 1 and not self.history:
                    raise ValueError(str(exc)) from None
                if (
                    not self.compact
                    and (self.keys or self.sources)
                    and self._remaining() > 12
                    and turn < self.limits["rounds"]
                ):
                    self.final_only = self.compact = True
                    self.note(
                        "重新整理证据",
                        "模型本轮未返回可用总结，保留计算结果并用精简证据重试。",
                        "pending",
                    )
                    self._observe(
                        "review",
                        dict(message="请直接 finish，结合已有计算写简短结论。"),
                    )
                    continue
                message = self.workflow.text(str(exc), "模型总结暂时不可用。")
                self.stopped = "未完成模型归纳。" + message
                self.note("模型总结", message, "skipped")
                break
        return self._deliver(answer)
