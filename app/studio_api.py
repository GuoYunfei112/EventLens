"""Local, date-aware research router shared by the interactive EventLens views."""

import csv
import json
import os
import re
from datetime import date
from functools import lru_cache
from time import perf_counter

from agents.data_agent import DATES, NAMES, ROOT
from agents.explore_agent import explore
from agents.forecast_agent import forecast
from agents.radar_agent import radar
from agents.report_agent import model_note
from flask import Response, jsonify, request, send_from_directory

from agents import dialogue
WEB = ROOT / "studio"
CODES = {k: NAMES[k] for k in ("000300", "399006", "000905", "000001")}
EVENTS = {
    "2024-09-24": "九二四政策发布会",
    "2022-03-16": "金融委专题会议",
    "2020-02-03": "春节后复市",
}
DEFAULT = dict(
    view="work",
    event="2024-09-24",
    control="000300",
    treated="399006",
    outcome="volume",
    post=5,
    bandwidth=15,
    stage=14,
    cutoff=6,
    direction="all",
)
INDEX_PATTERN = re.compile(
    r"创业板(?:指)?|沪深\s*300|中证\s*500|上证(?:综指|指数)|000300|399006|000905|000001"
)
ALIASES = {
    **{v: k for k, v in CODES.items()},
    "创业板": "399006",
    "上证指数": "000001",
    **{k: k for k in CODES},
}
DATES_PATTERN = re.compile(
    r"(20\d{2})[-./年](\d{1,2})[-./月](\d{1,2})日?|(?<!\d)(20\d{6})(?!\d)"
)


@lru_cache(maxsize=1)
def quotes():
    prices = {k: {} for k in CODES}
    with (ROOT / "data/index_daily.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["code"] in prices:
                prices[r["code"]][r["date"]] = float(r["close"])
    return prices


def calendar():
    return sorted(quotes()["000300"])


def params(raw):
    p = {k: raw.get(k, v) for k, v in DEFAULT.items()}
    for key, values in {
        "view": ["work", "radar", "predict"],
        "control": CODES,
        "treated": CODES,
        "outcome": ["volume", "return"],
        "post": [5, 10],
        "bandwidth": [10, 15, 20],
        "stage": range(20),
        "cutoff": [3, 6, 12],
        "direction": ["all", "up", "down"],
    }.items():
        if type(p[key]) is not type(DEFAULT[key]) or p[key] not in values:
            raise ValueError("请选择有效的研究参数。")
    if p["control"] == p["treated"]:
        raise ValueError("比较指数应与主指数不同。")
    if not isinstance(p["event"], str) or p["event"] not in calendar():
        raise ValueError("这一天没有交易记录。请选择缓存范围内的 A 股交易日。")
    return p


def interpret(question, raw):
    """Parse explicit slots only. Unsupported intents stay visible to the researcher."""
    if not isinstance(question, str):
        raise ValueError("请输入研究问题。")
    text = re.sub(r"\s+", "", question.strip())
    from agents import taskplan as _taskplan
    if not text or len(text) > 200:
        raise ValueError("请输入 1 至 200 字的研究问题。")
    p = params(raw)
    if "振幅" in text:
        raise ValueError("当前按收盘价计算波动，请使用“绝对涨跌幅最大”查询。")
    matches = list(DATES_PATTERN.finditer(text))
    from agents import market_data as _market
    if any(name in text for name in _market.STOCKS.values()) or re.search(
        r"(?<![0-9A-Za-z])(?:sh|sz)\d{6}(?![0-9A-Za-z])", text, re.I
    ):
        raise ValueError(
            "当前不支持个股行情，仅支持沪深300、创业板指、中证500、上证综指；"
            "单独 000001 指上证综指，平安银行需使用带交易所的代码 sz000001。"
        )
    codes = list(dict.fromkeys(ALIASES[m[0]] for m in INDEX_PATTERN.finditer(text)))
    codes = _taskplan.event_order(question, codes)
    if len(codes) > 2 or len(matches) > 1:
        raise ValueError("一次研究一个日期、最多两个指数，请拆开提问。")
    if re.search(
        "个股|茅台|比特币|美股|港股|黄金|基金|纳斯达克|标普|上证50|中证1000|深证成指|银行股|股票代码",
        text,
    ):
        raise ValueError(
            "当前支持沪深300、创业板指、中证500、上证综指。请指定其中一个或两个指数。"
        )
    if re.search("预测|明天|下一交易日|次日|涨的概率|上涨概率|明日|胜率|未来", text):
        p["view"] = "predict"
    elif re.search("雷达|扫描|筛选|异动|相似|相近|找出|大跌日|大涨日|预警", text):
        p["view"] = "radar"
    elif re.search(
        "比较|对比|差异|分化|回放|复盘|分析|成交量|收益|波动|断点|安慰剂|稳健|DID|RDD|冲击|影响",
        text,
        re.IGNORECASE,
    ):
        p["view"] = "work"
    elif not (
        codes
        or matches
        or re.search(
            "九二四|金融委|春节|最新|最近|首日|收盘|第.+日|门槛|近一年|跌幅|涨幅", text
        )
    ):
        raise ValueError(
            "请说明想分析的指数、交易日或任务，例如“扫描沪深300最近的大跌日”。"
        )
    if matches:
        m = matches[0]
        try:
            p["event"] = (
                date.fromisoformat(m[4]).isoformat()
                if m[4]
                else date(*map(int, m.groups()[:3])).isoformat()
            )
        except ValueError:
            raise ValueError("日期无效，请用 YYYY-MM-DD。") from None
    elif re.search("九二四|924政策|9月24日政策", text):
        p["event"] = "2024-09-24"
    elif "金融委" in text:
        p["event"] = "2022-03-16"
    elif "春节" in text:
        p["event"] = "2020-02-03"
    elif re.search("最近|最新|当前|今天", text):
        p["event"] = calendar()[-1]
    if len(codes) == 2:
        p["treated"], p["control"] = codes
    elif codes:
        p["control"] = codes[0]
        if p["treated"] == codes[0]:
            p["treated"] = "000300" if codes[0] != "000300" else "399006"
    if re.search(r"(?<!\d)\d{6}(?!\d)", INDEX_PATTERN.sub("", text)):
        raise ValueError("指数代码不在缓存中。可用 000300、399006、000905、000001。")
    changed_outcome = (
        _taskplan.event_outcome(text)
        if re.search("改成|改为|换成|改用|换用", text)
        else None
    )
    if changed_outcome:
        p["outcome"] = changed_outcome
    elif "成交量" in text or "放量" in text:
        p["outcome"] = "volume"
    elif re.search("收益|涨跌|涨幅|跌幅|价格", text):
        p["outcome"] = "return"
    pre_window = re.search(r"事前(?:窗口)?(?:为|取|改成|改为|是)?(\d+)", text)
    if re.search("双差|DID|双重差分", text, re.I) and pre_window and int(pre_window[1]) != 20:
        raise ValueError("项目双差的事前基准固定为 20 个交易日，请确认是否按此口径计算。")
    if "首日" in text or "当天" in text:
        p["stage"] = 0
    elif re.search(r"第?(十五|15)个?交易日|T\+14", text, re.IGNORECASE):
        p["stage"] = 14
    elif re.search(r"第(五|5)个?交易日|T\+4", text, re.IGNORECASE):
        p["stage"] = 4
    elif p["view"] == "work" and (matches or re.search("九二四|金融委|春节", text)):
        p["stage"] = 14
    window = re.search(
        r"(?:事后|窗口|后|DID)(5|10)(?:天|日|个交易日)", text, re.IGNORECASE
    )
    post_windows = [
        w
        for w in _taskplan.post_windows(text)
        if w in (5, 10)
    ] if re.search("双差|DID|事后|窗口|改成|改为|改用|换成|换用", text, re.I) else []
    if window:
        p["post"] = int(window[1])
    elif post_windows:
        p["post"] = post_windows[0]
    bandwidth = re.search(r"带宽(?:单侧|单边)?(?:为|取|改为|改成|是)?(10|15|20)", text)
    if bandwidth:
        p["bandwidth"] = int(bandwidth[1])
    threshold = re.search(r"前(12|3|6)名", text)
    if threshold:
        p["cutoff"] = int(threshold[1])
    if p["view"] == "radar":
        p["direction"] = (
            "down"
            if re.search("下跌|大跌|跌幅", text)
            else "up"
            if re.search("上涨|大涨|涨幅", text)
            else "all"
        )
    return params(p)


def plan(question, raw):
    """A search tool can choose an event first, then dispatch the requested analysis."""
    p = interpret(question, raw)
    text = re.sub(r"\s+", "", question)
    operation = None
    if re.search("波动最大|绝对涨跌幅最大", text):
        operation = "绝对涨跌幅最大"
    elif re.search(
        "跌幅最大|最大跌幅|跌得最多|跌得最狠|跌最多|跌幅第一|跌得最惨", text
    ):
        operation = "跌幅最大"
    elif re.search("涨幅最大|最大涨幅|涨得最多|涨幅第一|涨最多", text):
        operation = "涨幅最大"
    if not operation:
        return dict(params=p)
    anchor = p["event"] if DATES_PATTERN.search(text) else calendar()[-1]
    if anchor not in calendar():
        raise ValueError("搜索截止日没有行情，请选择交易日。")
    match = re.search(r"近(?:期)?(\d+)(?:个)?(?:交易日|日|天)", text)
    length = int(match[1]) if match else 250
    if not 1 <= length <= 2045:
        raise ValueError("搜索窗口需在 1 到 2045 个交易日之间。")
    days = [d for d in calendar() if d <= anchor][-length - 1 :]
    if len(days) < 2:
        raise ValueError("截止日前缺少收盘数据，请换一个日期。")
    values = quotes()[p["control"]]
    returns = {b: 100 * (values[b] / values[a] - 1) for a, b in zip(days, days[1:])}
    score = {"跌幅最大": lambda x: -x, "涨幅最大": lambda x: x, "绝对涨跌幅最大": abs}[
        operation
    ]
    day = max(returns, key=lambda d: score(returns[d]))
    if score(returns[day]) <= 0:
        raise ValueError("所选期间没有匹配该方向的涨跌，请扩大搜索范围。")
    p["event"] = day
    if p["view"] != "predict":
        p["view"] = "work"
        # Discovery sees the whole search period. Do not pass observations after the cutoff.
        available = days.index(anchor) - days.index(day)
        p["stage"] = max(
            k for k in (0, 4, 9, 14, 19) if k <= min(available, p["stage"])
        )
    return dict(
        params=p,
        selection=dict(
            start=days[1],
            end=anchor,
            count=len(returns),
            code=p["control"],
            method=operation,
            value=returns[day],
        ),
    )


def reveal(p):
    days = calendar()
    index = days.index(p["event"])
    prices = quotes()[p["control"]]
    actual = {}
    for horizon in (1, 5):
        if index + horizon < len(days):
            close_day = days[index + horizon]
            actual[str(horizon)] = dict(
                date=close_day, value=100 * (prices[close_day] / prices[p["event"]] - 1)
            )
    return actual


@lru_cache(maxsize=40)
def predict(code, anchor):
    return forecast(code, anchor)


@lru_cache(maxsize=64)
def scan(code, anchor, cutoff, direction):
    return radar(code, anchor, cutoff, direction)


def run_study(p):
    days = calendar()
    event, code = p["event"], p["control"]
    end = (
        days[min(days.index(event) + p["stage"], len(days) - 1)]
        if p["view"] == "work"
        else event
    )
    response = dict(params=p, as_of=end, log=[], errors={})

    def execute(key, title, fn):
        t0 = perf_counter()
        try:
            response[key] = fn()
            state = "完成"
        except ValueError as exc:
            state = str(exc)
            response["errors"][key] = state
        response["log"].append(
            dict(name=title, status=state, ms=round(1000 * (perf_counter() - t0)))
        )

    if p["view"] in ("work", "radar"):
        execute(
            "radar",
            "异动筛查与相似交易日",
            lambda: scan(code, event, p["cutoff"], p["direction"]),
        )
    if p["view"] == "work":
        execute(
            "research",
            "市场基线、双重差分、时间断点及安慰剂检验",
            lambda: explore(
                event, end, p["treated"], code, p["outcome"], p["post"], p["bandwidth"]
            ),
        )
    if p["view"] in ("work", "predict"):
        execute("forecast", "事件日收盘预测与滚动验证", lambda: predict(code, event))
    if all(k in response["errors"] for k in ("radar", "research", "forecast")):
        raise ValueError("数据不足，请选择较晚的交易日。")
    return response


def workbench_answer(study, intent, focus, old_gate):
    """Answer the submitted task with the same evidence already drawn on screen."""
    from agents.lead_agent import ROUTES
    from agents.synthesis import compose

    p = study["params"]
    if (
        not isinstance(intent, str)
        or intent not in ROUTES
        or focus not in (None, "accuracy", "scores", "range")
    ):
        raise ValueError("研究任务无效，请重新提问。")
    plan = {
        "intent": intent,
        "params": p,
        "selected": False,
        "forecast_focus": focus,
        "previous_cutoff": old_gate
        if old_gate in (3, 6, 12) and old_gate != p["cutoff"]
        else None,
    }
    research = study.get("research", {})
    evidence = {
        **research.get("analysis", {}),
        "radar": study.get("radar"),
        "forecast": study.get("forecast"),
    }
    results = {key: evidence[key] for key in ROUTES[intent] if evidence.get(key)}
    pending = {
        key: research.get("pending", {}).get(key)
        or study["errors"].get(key)
        or study["errors"].get("research", "数据不足。")
        for key in ROUTES[intent]
        if key not in results
    }
    extra = {"windows": research.get("windows", {}), "gap": research.get("gap_rdit")}
    answer = compose(plan, results, pending, extra)
    detail = answer["paragraphs"]
    if intent in ("did", "strength") and "did" in results and detail:
        answer["headline"], detail[0] = detail[0], answer["headline"]
    if intent == "signal" and plan["previous_cutoff"] and detail:
        answer["headline"], detail[0] = detail[0], answer["headline"]
    if intent == "scan" and "radar" in results:
        matches = results["radar"]["alerts"]
        if matches:
            latest = matches[0]
            answer["headline"] += (
                f"最近一次为 {latest['date']}，当日 {latest['return_pct']:+.2f}%。"
            )
        else:
            answer["headline"] += "没有符合条件的日期。"
    # Report the one-day move separately from the window-based estimate.
    if intent == "full" and research:
        rows = {row["t"]: row for row in research["path"]}
        field, label = (
            ("volume_raw", "成交量")
            if p["outcome"] == "volume"
            else ("close", "收盘价")
        )
        keys = ("treated_" + field, "control_" + field)
        if -1 in rows and 0 in rows and all(rows[-1][key] > 0 for key in keys):
            a, b = (rows[0][key] / rows[-1][key] - 1 for key in keys)
            detail.insert(0, answer["headline"])
            answer["headline"] = (
                f"与上一交易日（{rows[-1]['date']}）相比，{label}变化为"
                f" {CODES[p['treated']]} {a:+.2%}，{CODES[p['control']]} {b:+.2%}。"
            )
    return answer


def register(server):
    from agents.lead_agent import prepare, run_team
    from agents import model_api, team_research, conversation
    from launch import fingerprint
    from preflight import run_checks

    from agents import skill_engine, skill_registry
    from agents import public_web
    from flask import g
    public_web.install(server)
    build = fingerprint()

    @server.get("/api/site-id")
    def site_id():
        return Response(
            build, mimetype="text/plain", headers={"Cache-Control": "no-store"}
        )

    @server.get("/api/preflight")
    def preflight():
        response = jsonify(run_checks(server))
        response.headers["Cache-Control"] = "no-store"
        return response

    def local_sender():
        if public_web.hosted():
            return getattr(g,'visitor_ok',False)
        # No cross-origin calls or DNS aliases for requests that can spend API credits.
        return (
            request.host.partition(":")[0] in {"localhost", "127.0.0.1"}
            and request.headers.get("Origin", request.host_url.rstrip("/"))
            == request.host_url.rstrip("/")
            and request.headers.get("Sec-Fetch-Site") not in {"cross-site", "same-site"}
        )

    @server.post("/api/model-test")
    def model_test():
        if not local_sender():
            return jsonify(ok=False, message="请从本机打开工作台后重试。"), 403
        try:
            model = model_api.resolve({"lead": request.get_json(silent=True)})["lead"]
            model_api.ask(model, "连接测试。只回复 OK。", "OK", 32)
            return jsonify(ok=True, message="连接成功，已收到模型回复。")
        except (ValueError, model_api.ModelError) as exc:
            return jsonify(ok=False, message=str(exc)), 400
        except Exception:
            return jsonify(ok=False, message="未收到有效回复，请核对配置。"), 400

    @server.post("/api/chat")
    def chat():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("params", {}), dict):
            return jsonify(error="请检查研究问题和输入参数。"), 400

        if "skills" not in body and body.get("model") is not True and isinstance(body.get("question"),str):
            from agents.discovery_intent import relevant
            if len(body["question"])<=1200 and relevant(body["question"],body.get("discovery"),body.get("investigate") is True):
                body={**body,"skills":{"mode":"auto"}}
        if ("skills" in body or body.get("models") or body.get("model") is True or body.get("online")) and not local_sender():
            return jsonify(error="请从本机打开工作台后重试。"), 403
        try:
            configs = body.pop("models", {})
            models = g.visitor_models if public_web.hosted() else model_api.resolve(configs)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

        def events():
            try:
                skills = body.get("skills") if isinstance(body.get("skills"), dict) else {}
                if (
                    not body.get("manual")
                    and not body.get("csv")
                    and skills.get("mode") not in ("manual", "explain")
                ):
                    from agents import range_stats
                    if range_stats.matches(body.get("question")):
                        for item in range_stats.events(body):
                            yield json.dumps(item, allow_nan=False, ensure_ascii=False) + "\n"
                        return
                if body.get("freeChat") is True and models.get("lead"):
                    from agents.dialogue import chat as answer
                    q=body.get("question")
                    if not isinstance(q,str) or not 0<len(q.strip())<=1200:
                        yield json.dumps(dict(type="message",topic="error",answer="请输入 1 至 1200 字。"))+"\n"
                        return
                    yield json.dumps(dict(type="message",**answer(q,body.get("history"),models["lead"])),ensure_ascii=False)+"\n"
                    return
                if "skills" in body:
                    for item in skill_engine.stream(body, models):
                        yield json.dumps(item, allow_nan=False, ensure_ascii=False) + "\n"
                    return
                for item in run_team(
                    body.get("question"),
                    body.get("params", {}),
                    body.get("intent"),
                    not models and body.get("model") is True,
                    body.get("selected") is True,
                    models=models,
                    last_topic=body.get("topic"),
                    history=body.get("history"), free_chat=body.get("freeChat") is True,
                ):
                    yield json.dumps(item, allow_nan=False, ensure_ascii=False) + "\n"
            except Exception as exc:
                server.logger.error("Local research task failed (%s)", type(exc).__name__)
                yield (
                    json.dumps(
                        {
                            "type": "error",
                            "answer": "本次分析未能完成，请重试或更换日期。",
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )

        return Response(
            events(),
            mimetype="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    from agent_api import register as register_agent
    register_agent(server, local_sender)

    @server.get("/")
    def home():
        return send_from_directory(WEB, "index.html", max_age=0)

    @server.get("/studio/<path:filename>")
    def studio_asset(filename):
        return send_from_directory(
            WEB, filename, max_age=86400 if filename == "plotly.min.js" else 0
        )

    @server.get("/api/research")
    def research_book():
        try:
            return jsonify(team_research.book())
        except (OSError, ValueError, KeyError):
            return jsonify(
                error="未读到完整的小组研究表，请从分享包重新解压 results。"
            ), 400

    @lru_cache(maxsize=1)
    def event_charts():
        # Render selected historical cases only, ending at the event-day close.
        closes = {key: {} for key in ("000300", "399006")}
        with (ROOT / "data" / "index_daily.csv").open(encoding="utf-8-sig") as source:
            for row in csv.DictReader(source):
                if row["code"] in closes:
                    closes[row["code"]][row["date"]] = float(row["close"])
        days = calendar()
        result = {}
        for day in EVENTS:
            end = days.index(day) + 1
            dates = days[end-21:end]
            result[day] = {"dates": dates, **{
                key: [series[d] for d in dates] for key, series in closes.items()
            }}
        return result

    @server.get("/api/info")
    def info():
        return jsonify(
            dates=calendar(),
            names=CODES,
            events=EVENTS,
            defaults=DEFAULT,
            qwen=bool(os.getenv("DASHSCOPE_API_KEY", "").strip()),
            providers=model_api.providers(),
            local_chat=dialogue.AVAILABLE,
            charts=event_charts(),
            methods=team_research.METHODS,
            skills=skill_registry.catalog(),
        )

    @server.post("/api/<action>")
    def action_route(action):
        payload = request.get_json()
        if not isinstance(payload, dict) or not isinstance(payload.get("params"), dict):
            return jsonify(error="缺少研究参数。"), 400
        try:
            p = params(payload["params"])
            if action == "parse":
                # Workbench and conversational questions use one validated local planner.
                # This endpoint never invokes the optional external classifier.
                guidance = conversation.guide(payload.get("question"), p, "work")
                if guidance:
                    return jsonify(params=p, message=guidance, intent="help")
                task = prepare(payload.get("question", ""), p)
                return jsonify(
                    params=task["params"],
                    selection=task["selection"],
                    forecast_focus=task["forecast_focus"],
                    intent=task["intent"],
                    report=task.get("report"),
                )
            if action == "study":
                study = run_study(p)
                if payload.get("intent") is not None:
                    study["answer"] = workbench_answer(
                        study,
                        payload["intent"],
                        payload.get("focus"),
                        payload.get("oldGate"),
                    )
                return jsonify(study)
            if action == "reveal":
                return jsonify(reveal(p))
            if action == "note":
                if not local_sender():
                    return jsonify(error="请从本机打开工作台后重试。"), 403
                label = DATES.get(p["event"], p["event"] + " 自选交易日")
                note, status = model_note(
                    p["event"],
                    {
                        "event_name": label
                        + "，"
                        + CODES[p["treated"]]
                        + "与"
                        + CODES[p["control"]]
                    },
                )
                return jsonify(note=note, status=status)
            return jsonify(error="无此任务。"), 404
        except (ValueError, TypeError) as exc:
            return jsonify(error=str(exc)), 400
