"""Local classroom smoke checks, shared by the launcher and the running site."""

import json
import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from agents.data_agent import DATES

ROOT = Path(__file__).resolve().parent
EQUITIES = {"000001", "000300", "000905", "399006"}
SOURCE = "期中真实行情缓存"
PUBLIC_HEADERS = {
    "Origin": "https://eventlens.site",
    "Sec-Fetch-Site": "same-origin",
}


def _assets(client):
    with client.get("/") as home:
        html = home.get_data(as_text=True)
        if home.status_code != 200 or "EventLens" not in html:
            raise ValueError
    paths = set(re.findall(r'(?:src|href)="(/studio/[^"]+)"', html))
    if not {"/studio/app.js", "/studio/chat.js"} <= paths:
        raise ValueError
    paths.add("/studio/plotly.min.js")
    paths.update(f"/examples/{k}.csv" for k in ("did", "iv", "rd"))
    for path in paths:
        with client.get(path) as response:
            if response.status_code != 200 or not response.content_length:
                raise ValueError
    return f"首页和 {len(paths)} 个本地资源可用，含 Plotly 图表库。"


def _agent(client):
    info = client.get("/api/agent/info").get_json()
    if not info.get("engine") or not info.get("as_of"):
        raise ValueError
    response = client.post(
        "/api/agent",
        base_url="https://eventlens.site",
        headers=PUBLIC_HEADERS,
        json={
            "question": "比较最近60个交易日沪深300和创业板指的波动率和相关性，再画图",
            "engine": "rules",
            "online": False,
            "provider": "local",
        },
    )
    report = response.get_json()
    if (
        response.status_code != 200
        or report["status"] != "complete"
        or not report.get("markdown")
        or not report.get("plan")
    ):
        raise ValueError
    cards = {c["key"]: c for c in report["cards"]}
    if not {"risk", "correlation", "chart"} <= cards.keys():
        raise ValueError
    if not cards["chart"]["series"]["lines"]:
        raise ValueError
    return "离线规则已完成 60 日风险比较、相关性分析、图表与报告。"


def _quotes(client):
    frame = pd.read_csv(ROOT / "data/index_daily.csv", dtype={"code": str})
    with duckdb.connect(str(ROOT / "group_finance.duckdb"), read_only=True) as con:
        if con.execute("SELECT source FROM provenance").fetchall() != [(SOURCE,)]:
            raise ValueError
        db = con.execute("SELECT code, date::DATE::VARCHAR AS date, close, volume FROM daily_index").df()

    def prices(table):
        subset = table.loc[table.code.isin(EQUITIES)]
        indexed = subset.set_index(["date", "code"], verify_integrity=True)
        return indexed[["close", "volume"]].astype(float).sort_index()

    csv = prices(frame)
    if not csv.equals(prices(db)):
        raise ValueError
    days = csv.index.get_level_values("date").unique()
    if (
        len(csv) != len(days) * len(EQUITIES)
        or not np.isfinite(csv).all().all()
        or (csv <= 0).any().any()
    ):
        raise ValueError
    if client.get("/api/info").get_json()["dates"] != days.tolist():
        raise ValueError
    return f"四个指数各 {len(days):,} 日，{days[0]} 至 {days[-1]}，量价逐条一致。"


def _study(client):
    data = client.post("/api/study", json={"params": {}}).get_json()
    research = data["research"]
    did = research["analysis"]["did"]["metrics"]["coef"]
    probability = data["forecast"]["metrics"]["up_probability"] * 100
    if data["errors"] or research["data_info"]["source"] != SOURCE:
        raise ValueError
    if round(did, 2) != -22.88 or round(probability, 2) != 49.45:
        raise ValueError
    return f"九二四成交量双差 {did:.2f} 个对数点，沪深 300 次日上涨概率 {probability:.2f}%。"


def _chat(client):
    request = {"question": "完整复盘九二四的成交量", "model": False}
    response = client.post(
        "/api/chat",
        base_url="https://eventlens.site",
        headers=PUBLIC_HEADERS,
        json=request,
    )
    events = [json.loads(line) for line in response.data.splitlines()]
    expected = {"radar", "baseline", "did", "rdit", "placebo", "forecast"}
    plan, answer = events[1], events[-1]
    if plan["mode"] != "Fallback" or set(plan["tasks"]) != expected:
        raise ValueError
    for key in expected:
        states = [v["state"] for v in events if v.get("key") == key]
        if states != ["start", "done"]:
            raise ValueError
    if answer["type"] != "answer" or not answer["headline"] or answer["extra"]["source"] != SOURCE:
        raise ValueError
    return f"主 Agent 已收到 {len(plan['tasks'])} 个成员的结果，并在本地生成答复。"


def _classic(client):
    layout = client.get("/classic/_dash-layout").get_json()
    if not all(key in str(layout) for key in ("replay-stage", "replay-cutoff", "run", "approve")):
        raise ValueError
    folder = ROOT / "results/event_monitor"
    replay = pd.read_csv(folder / "replay.csv")
    screens = pd.read_csv(folder / "screening.csv")
    for table, key, values in [
        (replay, "stage_k", [0, 4, 14]),
        (screens, "cutoff_rank", [3, 6]),
    ]:
        pairs = pd.MultiIndex.from_frame(table[["event", key]])
        if not pairs.is_unique or set(pairs) != set(pd.MultiIndex.from_product([DATES, values])):
            raise ValueError
    base = ["event_return_pct", "event_volume_multiple", "abs_return_exceedances"]
    if replay.date.isna().any() or not np.isfinite(replay[base]).all().all():
        raise ValueError
    for method, stage in [("did", 4), ("rd", 14)]:
        fields = [
            f"{method}_{kind}{suffix}" for kind in ("return", "volume") for suffix in ("", "_lo", "_hi")
        ]
        if method == "did":
            fields.extend(["pretrend_return_p", "pretrend_volume_p"])
        if not np.isfinite(replay.loc[replay.stage_k >= stage, fields]).all().all():
            raise ValueError
    fields = [
        "price_rank",
        "volume_rank",
        "prior_days",
        "price_review_days",
        "price_and_volume_days",
    ]
    if screens.isna().any().any() or not np.isfinite(screens[fields]).all().all():
        raise ValueError
    return f"原版看板可用，包含 {len(replay)} 个回放时点和 {len(screens)} 组门槛记录。"


def run_checks(server):
    """Exercise the in-process Flask app without a listening port or model credentials."""
    checks = []
    for name, probe, hint in [
        ("页面与图表", _assets, "请检查 studio 目录和 Plotly 是否完整。"),
        (
            "真实行情",
            _quotes,
            "请核对 index_daily.csv 和 group_finance.duckdb 是否来自同一份真实缓存。",
        ),
        ("研究与预测", _study, "请检查行情及模型依赖，复核九二四默认结果。"),
        ("自主研究工具", _agent, "请检查研究循环、行情计算及报告组件。"),
        ("本地 Agent 协作", _chat, "请核对 agents 目录和缓存，重试完整复盘九二四。"),
        (
            "原版看板与回放",
            _classic,
            "请检查原版布局和 results/event_monitor 下的两张回放表。",
        ),
    ]:
        try:
            if probe in (_study, _chat) and not (ROOT / "data/index_daily.csv").is_file():
                raise ValueError  # Never exercise the simulation fallback during classroom checks.
            detail = probe(server.test_client())
            checks.append({"name": name, "ok": True, "detail": detail})
        except Exception:  # noqa: BLE001 - Isolate failures and keep local paths out of the UI.
            checks.append({"name": name, "ok": False, "detail": hint})
    return {"ok": all(check["ok"] for check in checks), "checks": checks}
