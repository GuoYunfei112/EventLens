"""Validate the tools' actual outputs before publishing a report or Markdown."""

from __future__ import annotations

from collections import Counter
import html
import json
import math
import re
from time import monotonic


_FIELDS = set(
    "status question headline paragraphs risks suggestions plan pending incomplete study desk cards meta design "
    "engine memory notices warnings engine_notice model_note trace workflow model_label".split()
)
_STATUS = {
    "complete": "已完成",
    "partial": "部分完成",
    "unavailable": "条件不足",
    "clarify": "需补充条件",
    "unrelated": "服务范围",
    "explain": "研究说明",
    "chat": "通用对话",
    "error": "未完成",
}
_STATES = {"done": "完成", "pending": "待核实", "skipped": "跳过"}
_PRIVATE = re.compile(
    r"csv|upload|secret|token|password|credential|authorization|api[_-]?key|"
    r"^key$|^raw(?:_data)?$|^file(?:_content)?$",
    re.I,
)
_SECRET = re.compile(
    r"\bsk-[\w-]{6,}|\bBearer\s+[^\s,，。]+|"
    r"(?:api[_-]?key|token|password|密钥)\s*[:=：]\s*[^\s,，。&]+",
    re.I | re.ASCII,
)
_BAD_NUMBER = re.compile(r"[-+]?(?:nan|inf(?:inity)?|∞)%?", re.I)

# Only public operation metadata crosses this boundary. In particular the
# model's messages, proposed purpose, tool responses and file fields do not.
_UNSAFE = re.compile(
    r"[\x00-\x1f<>{}\\]|(?:https?|file|data):|www\.|(?:^|\s)/\w+/|\.\./|"
    r"\.(?:csv|tsv|xlsx?|jsonl?|log|py|txt|env|md|pdf)\b|"
    r"authorization|api[_ -]?key|password|bearer|credential|token|secret|sk-|"
    r"prompt|reasoning|chain.of.thought|system.message|raw.response|"
    r"口令|密钥|密码|提示词|系统提示|思维链|推理过程|原始响应|私钥",
    re.I,
)
_PARAMS = {
    "code",
    "codes",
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
    "cutoff",
    "stage",
    "provider",
}


def _visible(text, private, size=260):
    if not isinstance(text, str) or _UNSAFE.search(text) or any(v and v in text for v in private):
        return ""
    return text.strip()[:size]


def _parameters(args, private):
    """Reconstruct allowed argument types instead of copying nested model input."""
    if not isinstance(args, dict):
        return {}
    out = {}
    for key, value in args.items():
        if key not in _PARAMS:
            continue
        many = key in {"codes", "queries", "ids", "dates", "horizons", "weights"}
        if key == "weights" and isinstance(value, dict):
            if len(value) <= 8 and all(
                isinstance(k, str)
                and re.fullmatch(r"(?:sh|sz)?[0-9]{6}", k)
                and type(v) in (float, int)
                and 0 <= v <= 1
                for k, v in value.items()
            ):
                out[key] = dict(value)
            continue
        values = value if many else [value]
        if not isinstance(values, list) or not 1 <= len(values) <= 30:
            continue
        pattern = {
            "dates": r"\d{4}-\d\d-\d\d",
            "start": r"\d{4}-\d\d-\d\d",
            "end": r"\d{4}-\d\d-\d\d",
            "event": r"\d{4}-\d\d-\d\d",
            "id": r"S\d+",
            "ids": r"S\d+",
            "dataset": r"D\d+",
            "codes": r"[\w.*-]{1,24}",
            "code": r"[\w.*-]{1,24}",
            "query": r"[\w一-龥 \-·，、.《》()（）]{1,58}",
            "queries": r"[\w一-龥 \-·，、.《》()（）]{1,58}",
            "metric": r"up|down|abs|volume|multiple",
            "outcome": r"volume|return",
            "provider": r"local|auto|tencent|akshare|baostock|upload",
        }.get(key)
        if pattern:
            if not all(
                isinstance(v, str) and _visible(v, private) == v and re.fullmatch(pattern, v)
                for v in values
            ):
                continue
        elif not all(type(v) in (float, int) and -1e12 <= v <= 1e12 for v in values):
            continue
        out[key] = list(values) if many else value
    return out


def workflow_entry(item, private=()):
    """Use the same bounded schema for live progress and the final snapshot."""
    if not isinstance(item, dict):
        return None
    kind, ident, state = (item.get(k) for k in ("kind", "id", "state"))
    if (
        kind not in ("model", "tool")
        or not isinstance(ident, str)
        or not re.fullmatch(kind[0] + r"[1-9]\d{0,3}", ident)
        or state not in ("running", "done", "failed", "skipped")
        or type(item.get("round")) is not int
        or not 1 <= item["round"] <= 100
    ):
        return None
    entry = dict(id=ident, kind=kind, round=item["round"], state=state)
    for key, size in (("name", 90), ("title", 130), ("purpose", 150), ("detail", 300)):
        entry[key] = _visible(item.get(key), private, size)
    entry["params"] = _parameters(item.get("params"), private) if kind == "tool" else {}
    for k in ("start_ms", "duration_ms"):
        value = item.get(k)
        entry[k] = value if type(value) is int and value >= 0 else None
    return entry


class Workflow:
    """A per-request, append-only sequence of public operations, with paired updates."""

    def __init__(self, report, body, emit):
        self.rows = report.setdefault("workflow", [])
        self.emit = emit
        self.origin = monotonic()
        self.counters = Counter()
        self.private = tuple(body[k] for k in ("key", "base_url", "csv") if isinstance(body.get(k), str))
        engine = body.get("engine")
        label = body.get("model_label") or body.get("model") or engine
        self.model = _visible(label, self.private, 90) or _visible(engine, self.private, 32) or "研究模型"

    def text(self, value, fallback):
        return _visible(value, self.private) or fallback

    def _send(self, row):
        if self.emit:
            state = {"running": "pending", "failed": "skipped"}.get(row["state"], row["state"])
            self.emit(
                dict(
                    title=row["title"],
                    detail=row["detail"] or row["purpose"],
                    state=state,
                    workflow=workflow_entry(row, self.private),
                )
            )

    def begin(self, name, title, purpose, params=None, *, model=False, timed=False):
        kind = "model" if model else "tool"
        self.counters[kind] += 1
        row = workflow_entry(
            dict(
                id=f"{kind[0]}{self.counters[kind]}",
                kind=kind,
                round=max(1, self.counters["model"]),
                name=name,
                title=title,
                purpose=purpose,
                params=params,
                state="running",
                detail="",
                start_ms=int((monotonic() - self.origin) * 1000) if timed else None,
                duration_ms=None,
            ),
            self.private,
        )
        self.rows.append(row)
        self._send(row)
        return row

    def begin_model(self, purpose):
        label = "Qoder CLI" if self.model == "qoder" else self.model
        return self.begin(self.model, f"研究模型 · {label}", purpose, model=True, timed=True)

    def finish(self, row, detail, state="done"):
        if row["state"] != "running":
            return
        row.update(
            state=state,
            detail=self.text(detail, "已完成核对。" if state == "done" else "本项未完成。"),
        )
        if row["start_ms"] is not None:
            row["duration_ms"] = max(0, int((monotonic() - self.origin) * 1000) - row["start_ms"])
        self._send(row)

    def fail_open(self, detail):
        for row in self.rows:
            if row["state"] == "running":
                self.finish(row, detail, "failed")


def _public(value, *, card=False):
    """Copy JSON data, never exporting input files or planner credentials."""
    if isinstance(value, dict):
        return {
            str(k): _public(v)
            for k, v in value.items()
            if (card and k == "key") or not _PRIVATE.search(str(k))
        }
    if isinstance(value, (list, tuple)):
        return [_public(x) for x in value]
    if isinstance(value, str):
        return _SECRET.sub("【已隐藏】", value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _messages(value):
    return [value] if isinstance(value, str) and value else value if isinstance(value, list) else []


def _valid_numbers(value):
    if isinstance(value, dict):
        return all(_valid_numbers(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return all(_valid_numbers(v) for v in value)
    if isinstance(value, str):
        return not _BAD_NUMBER.fullmatch(value.strip())
    return value is None or isinstance(value, int) or isinstance(value, float) and math.isfinite(value)


def _card_error(card, snapshot):
    if not _valid_numbers(card):
        return "含非有限数值或无法导出的指标"
    if snapshot and card.get("snapshot_id") and snapshot != card["snapshot_id"]:
        return "数据快照与报告不一致"
    if not all(isinstance(card.get(k), str) and card[k].strip() for k in ("title", "summary")):
        return "缺少结果标题或摘要"
    columns, rows = card.get("columns"), card.get("rows")
    if (
        not isinstance(columns, list)
        or not isinstance(rows, list)
        or not all(isinstance(c, str) and c.strip() for c in columns)
        or (rows and not columns)
        or (columns and not rows and card["key"] != "scan")
        or any(
            not isinstance(row, list)
            or len(row) != len(columns)
            or any(isinstance(x, (dict, list, tuple)) for x in row)
            for row in rows
        )
    ):
        return "表格为空或行列不匹配"
    series = card.get("series")
    if not isinstance(card.get("metrics"), dict) or not (rows or series or card["metrics"]):
        return "没有可核对的结果"
    if series is not None:
        if not isinstance(series, dict):
            return "缺少图表数据"
        dates, lines = series.get("dates"), series.get("lines")
        if (
            not isinstance(dates, list)
            or not dates
            or not all(isinstance(d, str) and d for d in dates)
            or len(set(dates)) != len(dates)
            or not isinstance(lines, list)
            or not lines
        ):
            return "图表日期缺失、重复或缺少序列"
        for line in lines:
            if (
                not isinstance(line, dict)
                or not line.get("name")
                or not isinstance(line.get("values"), list)
                or len(line["values"]) != len(dates)
                or not all(type(v) in (int, float) for v in line["values"])
            ):
                return "图表序列与日期未对齐或含有缺失值"
    return ""


def _verify(report, raw_cards, required, bans):
    meta = report.get("meta") or {}
    gaps = _messages(report.get("incomplete")).copy() + _messages(meta.get("gaps")).copy()
    warnings = _messages(report.get("warnings")).copy()
    limited = False
    if report.get("pending") and not report.get("incomplete"):
        pending_steps = [
            p["title"] + "。" + p["detail"]
            for p in report.get("plan", [])
            if p.get("state") == "pending" and p.get("detail")
        ]
        gaps.extend(pending_steps or ["待完成的分析包括" + "、".join(report["pending"]) + "。"])
    if meta.get("partial") and not gaps:
        gaps.append("数据覆盖不完整，请核实实际样本与所需区间。")
    if meta.get("count") == 0 or (meta.get("missing_dates") or meta.get("invalid_returns")) and not gaps:
        gaps.append("样本为空或有缺失记录，需核实各项指标的有效样本。")

    keys = [c.get("key") if isinstance(c, dict) else None for c in raw_cards]
    counts = Counter(k for k in keys if isinstance(k, str))
    cards, rejected, rejected_titles = [], [], set()
    for card, key in zip(raw_cards, keys):
        if not isinstance(key, str) or not key.strip():
            rejected.append("有结果缺少工具标识，已移除。")
        elif key in bans:
            rejected.append(f"已移除本轮排除的工具 {key} 的结果。")
        elif counts[key] > 1:
            rejected.append(f"工具 {key} 返回重复结果，已全部移除，请重新核实。")
        elif reason := _card_error(card, meta.get("snapshot_id")):
            rejected.append(f"工具 {key} {reason}，已移除。")
        else:
            safe = _public(card, card=True)
            if "chart" in bans:
                safe.pop("series", None)
            cards.append(safe)
            if safe.get("partial") or safe.get("claim") == "insufficient":
                warnings.append(f"《{safe['title']}》仅完成部分分析，请核对该项的适用条件。")
                limited = True
            continue
        if isinstance(card, dict) and isinstance(card.get("title"), str):
            rejected_titles.add(card["title"])

    report["cards"] = cards
    present = {c["key"] for c in cards}
    missing = [key for key in dict.fromkeys(required) if key not in present and key not in bans]
    unexplained = [k for k in missing if k not in report.get("pending", [])]
    if unexplained:
        gaps.append("缺少本轮所需的结果（" + "、".join(unexplained) + "）。")
    if not cards:
        report.update(
            status="unavailable",
            headline=gaps[0] if gaps and not rejected else "本轮没有可核验的分析结果。",
            paragraphs=[],
        )
    elif gaps or rejected or report["status"] == "partial" or limited:
        report["status"] = "partial"
        if rejected or set(missing) - set(report.get("pending", [])):
            # A stale synthesis can quote an excluded or malformed card.
            report.update(
                headline=cards[0]["summary"],
                paragraphs=[c["summary"] for c in cards[1:]],
            )
    issues = list(dict.fromkeys(rejected + gaps))
    if report.get("status") != "complete" and not issues and not limited:
        issues = [
            p["detail"] for p in report.get("plan", []) if p.get("state") == "pending" and p.get("detail")
        ][-2:]
        if not issues:
            issues = ["已保留可复核的计算，现有证据不足以支持完整结论。"]
    if issues:
        report["incomplete"] = issues
    report["warnings"] = list(dict.fromkeys(warnings))
    report["risks"] = list(dict.fromkeys(_messages(report.get("risks")) + issues))
    passed = report["status"] == "complete"
    detail = (
        f"已核对 {len(cards)} 项结果，所需工具、表格和数值检查通过。"
        if passed
        else f"保留 {len(cards)} 项结果。" + "".join(issues)
    )
    plan = [
        p
        for p in report.get("plan", [])
        if p.get("title") != "结果核验"
        and not (p.get("title") in rejected_titles and p.get("state") == "done")
    ]
    report["plan"] = plan + [dict(title="结果核验", state="done" if passed else "pending", detail=detail)]


def _md(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, allow_nan=False)
    text = " ".join(str(value).split())
    text = html.escape(text, quote=False)
    text = re.sub(r"([\\\x60*_\[\]{}|#~!$])", r"\\\1", text)
    return re.sub(r"^([+=-](?=\s|[+=-])|\d+[.)](?=\s))", r"\\\1", text)


def _markdown(report):
    lines = [
        "# EventLens 金融分析报告",
        "",
        f"**{_STATUS[report['status']]}**",
        "",
        "**研究问题**　" + _md(report.get("question")),
        "",
        "## 主要结论",
        "",
        _md(report.get("headline")),
        "",
    ]

    def bullets(title, messages):
        if messages:
            lines.extend(["## " + title, ""])
            lines.extend("- " + _md(x) for x in messages)
            lines.append("")

    def fields(obj, labels):
        for k, label in labels.items():
            if obj.get(k) not in (None, "", [], {}):
                lines.append(f"- {label}　" + _md(obj[k]))

    for p in report.get("paragraphs", []):
        lines.extend([_md(p), ""])
    bullets("尚未完成", report.get("incomplete"))
    bullets("数据与范围说明", report.get("warnings"))
    if report.get("study"):
        lines.extend(["## 主分析口径", ""])
        fields(
            report["study"],
            {
                "method": "方法",
                "codes": "比较顺序",
                "title": "依据",
                "publication": "发布日期",
                "event": "首个反应日",
                "window": "交易日窗口",
            },
        )
        lines.append("")
    evidence = report.get("project_evidence")
    if evidence:
        lines.extend(["## " + _md(evidence["title"]), "", _md(evidence["summary"]), ""])
        lines.extend(["| 环节 | 本次依据与解释 |", "| --- | --- |"])
        for title, detail in evidence["rows"]:
            lines.append("| " + _md(title) + " | " + _md(detail) + " |")
        lines.extend(["", _md(evidence["note"]), ""])
        if evidence["sources"]:
            lines.extend(["原表来源　" + _md("、".join(evidence["sources"])), ""])
    design = report.get("design") or {}
    if design:
        lines.extend(["## 研究设计", ""])
        fields(design, {"method": "方法", "reason": "选择理由", "claim": "结论边界"})
        lines.extend("- 前提　" + _md(x) for x in _messages(design.get("assumptions")))
        lines.append("")
    meta = report.get("meta") or {}
    lines.extend(["## 数据与参数", ""])
    fields(report, {"engine": "规划引擎"})
    fields(
        meta,
        {
            "source": "来源",
            "provider": "数据渠道",
            "codes": "标的",
            "start": "实际起点",
            "end": "实际终点",
            "count": "样本数",
            "return_count": "有效收益数",
            "basis": "计算口径",
            "as_of": "截至",
            "base_date": "基准日",
            "volume_unit": "成交量单位",
            "snapshot_id": "数据快照",
            "fingerprint": "数据指纹",
            "params": "计算参数",
            "requested_start": "请求起点",
            "requested_end": "请求终点",
            "requested_days": "请求天数",
            "requested_post": "请求事件窗口",
            "event": "事件日",
        },
    )
    fields(
        report.get("memory") or {},
        {
            "steps": "分析工具",
            "bans": "排除工具",
            "codes": "请求标的",
            "event": "事件日期",
            "post": "事后期数",
            "bandwidth": "带宽",
            "cutoff": "阈值",
            "metric": "筛选条件",
            "outcome": "结果变量",
        },
    )
    lines.append("")
    for item in report.get("cards", []):
        lines.extend(["## " + _md(item["title"]), "", _md(item["summary"]), ""])
        if item["columns"]:

            def row(values):
                return "| " + " | ".join(map(_md, values)) + " |"

            lines.extend(
                [
                    row(item["columns"]),
                    "| " + " | ".join(["---"] * len(item["columns"])) + " |",
                ]
            )
            lines.extend(row(values) for values in item["rows"])
            lines.append("")
        if series := item.get("series"):
            dates = series["dates"]
            lines.extend(
                [
                    f"**图表说明**　{_md(dates[0])} 至 {_md(dates[-1])}，共 {len(dates)} 个观测。",
                    "",
                ]
            )
            for line in series["lines"]:
                values = line["values"]
                lines.append(
                    f"- {_md(line['name'])} 的首值为 {values[0]:.6g}%，末值为 {values[-1]:.6g}%。"
                )
            lines.append("")
        if item.get("note"):
            lines.extend([_md(item["note"]), ""])
        for source in item.get("sources", []):
            if isinstance(source, dict) and re.fullmatch(
                r"https?://[\w.-]+/[^\s<>()\\]*", str(source.get("url", ""))
            ):
                lines.append(f"- [{_md(source.get('title', '资料来源'))}]({source['url']})")
        if item.get("sources"):
            lines.append("")
        fields(
            {k: v for k, v in item.items() if k != "metrics" or item.get("key") != "macro"},
            {
                "key": "工具",
                "universe": "分析标的",
                "as_of": "本项观察截止日",
                "start": "区间起点",
                "end": "区间终点",
                "count": "记录数",
                "params": "参数",
                "reference": "原表索引",
                "metrics": "原始指标",
            },
        )
        lines.extend("- " + _md(x) for x in _messages(item.get("risks")))
        lines.append("")
    notices = [
        s
        for source in (report, meta)
        for k in ("gaps", "warnings", "risks", "notices", "engine_notice", "model_note")
        for s in _messages(source.get(k))
    ]
    bullets("风险与限制", list(dict.fromkeys(notices)))
    bullets("后续建议", report.get("suggestions"))
    bullets(
        "工具与参数",
        [
            f"{v['step']}. {v['tool']}　{json.dumps(v['params'], ensure_ascii=False)}　{'通过' if v['ok'] else '未完成'}"
            for v in report.get("trace", [])
        ],
    )
    bullets(
        "分析过程",
        [
            f"【{_STATES.get(p.get('state'), '待核实')}】{p.get('title', '')}　{p.get('detail', '')}"
            for p in report.get("plan", [])
        ],
    )
    return "\n".join(lines).rstrip() + "\n"


def finalize(report: dict, required: list[str], bans: list[str]) -> dict:
    """Leave the conversation and all caller-owned data untouched."""
    result = _public({k: v for k, v in report.items() if k in _FIELDS and k not in ("cards", "workflow")})
    if isinstance(report.get("workflow"), list):
        result["workflow"] = [v for item in report["workflow"] if (v := workflow_entry(item))]
    result["cards"] = []
    if result.get("status") not in ("complete", "partial") or (
        result.get("status") == "partial" and not report.get("cards") and not required
    ):
        result["markdown"] = ""
        return result
    cards = report.get("cards")
    _verify(result, cards if isinstance(cards, list) else [], required, bans)
    from . import project_evidence

    if data := project_evidence.build(result):
        result["project_evidence"] = data
    result["markdown"] = _markdown(result)
    return result
