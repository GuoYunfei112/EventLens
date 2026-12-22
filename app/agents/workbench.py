"""Create reviewed deep links only for samples that the original studio can load."""


def targets(report):
    from studio_api import calendar, CODES, DEFAULT, params

    meta, memory = report.get("meta", {}), report.get("memory", {})
    if not report.get("cards") or memory.get("fingerprint") or meta.get("provider") == "upload":
        return None
    days = calendar()
    options = []
    seen = set()

    def add(day, codes, data, label, view="work", window=False):
        if not day or day not in days or not isinstance(codes, list) or not 1 <= len(codes) <= 2:
            return
        if any(c not in CODES for c in codes) or len(set(codes)) != len(codes):
            return
        main = codes[0] if window else codes[-1]
        comparison = codes[1] if window and len(codes) == 2 else codes[0]
        if comparison == main:
            comparison = "399006" if main == "000300" else "000300"
        post, width = data.get("post", 5), data.get("bandwidth", 15)
        measure = data.get("outcome", "return")
        if post not in (5, 10) or width not in (10, 15, 20) or measure not in ("volume", "return"):
            return
        pos = days.index(day)
        if view == "work" and pos < 60:
            return
        if window:
            stage = data.get("stage", post - 1)
        elif data.get("as_of") in days:
            stage = days.index(data["as_of"]) - pos
        else:
            stage = max(post, width) - 1
        if view == "work" and (stage < 0 or stage > 19):
            return
        stage = min(stage, len(days) - 1 - pos) if view == "work" else 0
        try:
            request = params(
                {
                    **DEFAULT,
                    "event": day,
                    "control": main,
                    "treated": comparison,
                    "post": post,
                    "outcome": measure,
                    "bandwidth": width,
                    "stage": stage,
                    "view": view,
                }
            )
        except ValueError:
            return
        key = tuple(request.values())
        if key in seen:
            return
        seen.add(key)
        options.append(dict(params=request, label=f"{day} · {CODES[main]} · {label}"))

    for card in report["cards"]:
        key = card["key"]
        data = card.get("params") or {}
        codes = memory.get("codes") or meta.get("codes") or []
        date = data.get("event") or meta.get("event") or memory.get("event")
        if key == "event_windows":
            metrics = card.get("metrics", {})
            codes = [c for c in [metrics.get("asset"), metrics.get("benchmark")] if c]
            for row in metrics.get("windows", []):
                horizon = row.get("horizon")
                if not row.get("end") or horizon not in (1, 5, 10, 20):
                    continue
                if (
                    row["start"] not in days
                    or row["end"] not in days
                    or days.index(row["end"]) - days.index(row["start"]) + 1 != horizon
                ):
                    continue
                add(
                    row["start"],
                    codes,
                    dict(post=horizon if horizon in (5, 10) else 5, stage=horizon - 1),
                    f"{row['id']} · {horizon} 日观察",
                    window=True,
                )
        elif key in {"did", "rdit", "placebo", "baseline", "radar", "forecast"}:
            if data.get("control"):
                codes = [c for c in (data.get("treated"), data["control"]) if c]
            merged = {**memory, **data}
            if not merged.get("as_of") and meta.get("as_of"):
                merged["as_of"] = meta["as_of"]
            view = {"radar": "radar", "forecast": "predict"}.get(key, "work")
            add(date, codes, merged, card.get("title", key), view)
    if not options:
        return None
    note = "按本地交易日和指数在原工作台重新计算，仍可调整参数。"
    if any(c["key"] == "event_windows" for c in report["cards"]):
        note = "按选中事件的反应日和窗口打开本地指数工作台。窗口收益见本报告，工作台另算指数对照与检验。1 日和 20 日观察沿用工作台默认的 5 日双差窗口。"
    return dict(params=options[0]["params"], note=note, options=options)
