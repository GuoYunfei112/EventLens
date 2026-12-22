"""Rank one local index's daily returns inside an explicit historical window."""

import re

from . import finance_tools, market_data, reporting, taskplan


_RANK = re.compile(r"(上涨|下跌)前(\d+)名")
_LENGTH = re.compile(r"(\d+)个?(?:交易日|日|天)")
_END = re.compile(r"(?:截至|截止(?:到|日)?|观察至)(?:为|:)?$")


def matches(q):
    if not isinstance(q, str):
        return False
    text = taskplan.di.normalized(q)
    return bool(_RANK.search(text) and ("异动" in text or taskplan.SYMBOL.search(text)))


def _scope(q):
    text = taskplan.di.normalized(q)
    ranks = _RANK.findall(text)
    if (not matches(q) or len(ranks) != 1 or len(re.findall("上涨|下跌", text)) != 1
            or re.search(r"不要|排除|不看|不算|成[份分]股|个股|板块|行业|量比|成交量|阈值|超过|低于|至少|新闻|公告|原因|预测|%|[<>]", text)):
        raise ValueError("此处仅支持一个指数按单日涨跌幅筛选，请明确上涨或下跌前几名。")
    side, number = ranks[0]
    dates = list(taskplan.di.DAY.finditer(text))
    if len(dates) != 1 or not _END.search(text[:dates[0].start()]):
        raise ValueError("请给出一个明确的观察截止日期，例如“截至2024-09-30”。")
    try:
        end = taskplan._dates(dates[0][0])[0]
    except ValueError:
        raise ValueError("请核对观察截止日期。") from None
    codes = taskplan._symbols(text, {}, False)
    if len(codes) != 1 or codes[0] not in market_data.LOCAL:
        raise ValueError("请明确一个内置指数，可选沪深300、创业板指、中证500或上证指数。")
    span = taskplan.SYMBOL.sub("标的", taskplan.di.DAY.sub("日期", text))
    periods = _LENGTH.findall(span)
    if (len(periods) != 1 or not 1 <= int(periods[0]) <= 4000
            or re.search(r"\d+个?(?:和|与|及|、|,|/)\d+个?(?:交易日|日|天)", span)):
        raise ValueError("请明确回看多少个交易日，支持 1 至 4000 日。")
    if not 1 <= int(number) <= 4000:
        raise ValueError("请指定 1 至 4000 之间的排名数量。")
    return codes[0], int(periods[0]), end, side, int(number)


def ordered_returns(items, direction):
    """Use the same direction filter and stable tie rule for the radar and the chat."""
    if direction not in ("down", "up", "all"):
        raise ValueError("请选择上涨、下跌或全部。")
    return sorted(((d, float(v)) for d, v in items if direction == "all"
                   or (v < 0 if direction == "down" else v > 0)),
                  key=lambda pair: (-abs(pair[1]), pair[0]))


def respond(body, emit=None, cancel=None):
    q = body.get("question")
    r = dict(status="clarify", question="", headline="", engine="rules", cards=[], memory={},
             paragraphs=[], suggestions=[], plan=[], pending=[], meta={}, design={}, risks=[])
    workflow = reporting.Workflow(r, body, emit)
    try:
        if (not isinstance(q, str) or len(q) > 1200 or taskplan.di.SENSITIVE.search(q)
                or re.search(r"sk-[a-z0-9_-]{7,}", q, re.I) or not isinstance(body.get("key", ""), str)
                or (body.get("key") and body["key"] in q)):
            raise ValueError("请移除敏感内容后再提问。")
        r["question"] = q
        if (body.get("csv") or body.get("manual") or body.get("mode") == "explain"
                or body.get("provider", "auto") not in ("local", "auto")):
            raise ValueError("此排名只使用本地指数日线，请先移除附件并选择本地行情，再使用自动或深度研究。")
        code, days, end, side, limit = _scope(q)
        args = dict(codes=[code], days=days, end=end, provider="local")
        row = workflow.begin("market", "读取本地行情", "按指定截止日取交易日及前收盘。", args)
        r["status"] = "unavailable"
        snapshot = market_data.get_market(**args, online=False)
        meta = r["meta"] = snapshot["meta"]
        label = snapshot["names"][code]
        facts = f"{label}，{meta['start']} 至 {meta['end']} 共 {meta['count']} 个交易日。"
        workflow.finish(row, facts)
        r["plan"].append(dict(title="读取本地行情", detail=facts, state="done"))
        metric = "down" if side == "下跌" else "up"
        row = workflow.begin("daily_rank", "按单日涨跌幅排名", "先筛方向，再按幅度取前几名。",
                             dict(args, metric=metric, limit=limit))
        daily = finance_tools._daily(snapshot)[code]
        ranked = ordered_returns(daily.items(), metric)
        selected = ranked[:limit]
        count = len(selected)
        detail = f"有效日收益 {len(daily)} 条，其中{side} {len(ranked)} 日，列出 {count} 日。"
        workflow.finish(row, detail)
        r["plan"].append(dict(title="按单日涨跌幅排名", detail=detail, state="done"))
        gaps = list(meta["gaps"])
        if count < limit:
            gaps.append(f"要求{side}前 {limit} 名，只有 {count} 个符合方向的交易日，未用其他日期补足。")
        method = (f"日涨跌幅为当日收盘除以前收盘减一，仅取严格{side}日，按幅度从大到小排序。"
                  "同幅度取日期较早者，平盘不计。未另设涨跌幅或成交量门槛。")
        headline = facts + detail
        if selected:
            headline += f"{side}幅度最大的一天是 {selected[0][0]}，当日涨跌幅 {selected[0][1]:+.4%}。"
        r.update(status="partial" if gaps else "complete", headline=headline,
                 design=dict(method="单指数日涨跌幅排名", reason=method, claim="描述性筛查"),
                 incomplete=gaps, risks=meta["warnings"] + ["仅按价格表现排序，不能说明异动原因。"])
        r["cards"].append(dict(
            key="scan", title=f"{label} · {side}前 {limit} 名", summary=detail, note=method,
            columns=["日期", "标的", "日涨跌幅", "名次"],
            rows=[[day, label, f"{value:+.4%}", i] for i, (day, value) in enumerate(selected, 1)],
            metrics=dict(direction=metric, limit=limit, eligible=len(ranked), count=count,
                         returns=[dict(date=d, value=v) for d, v in selected]),
            snapshot_id=meta["snapshot_id"], source=meta["source"], count=count,
            start=meta["start"], end=meta["end"], claim="descriptive", partial=bool(gaps),
        ))
    except ValueError as exc:
        workflow.fail_open(str(exc))
        r["headline"] = str(exc)
    result = reporting.finalize(r, ["scan"], [])
    result["answer_mode"] = "deep" if body.get("mode") == "deep" else "research"
    return result
