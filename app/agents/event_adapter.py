"""Route a dated financial experiment by coverage and the requested source."""

from bisect import bisect_left

from studio_api import calendar
from . import market_data, taskplan

DYNAMIC = {"did", "baseline", "rdit", "placebo", "iv"}


def needs_data(plan, source):
    steps = set(plan["steps"])
    if not steps & DYNAMIC:
        return False
    if "iv" in steps or source.get("frame") is not None or source["provider"] not in ("local", "auto"):
        return True
    if not set(plan["codes"]) <= set(market_data.LOCAL):
        return True
    days, day = calendar(), plan.get("event")
    if day not in days:
        return bool(day)
    i = bisect_left(days, day)
    required = max(
        plan.get("post", 5),
        plan.get("bandwidth", 15) if steps & {"rdit", "baseline"} else 0,
    )
    past = 60 if plan.get("outcome") == "volume" else 21
    if "placebo" in steps:
        past += 20 + plan.get("post", 5) + 19
    return bool(
        source["online"] and source["provider"] == "auto" and (i < past or i + required > len(days))
    )


def run(plan, source):
    from . import paired_event

    steps = plan["steps"]
    if not plan.get("event"):
        raise ValueError("请给出事件日期。")
    if not plan["codes"] and plan["event"] in taskplan.EVENTS.values() and source.get("frame") is None:
        plan["codes"] = ["399006", "000300"]
    if "iv" in steps:
        from . import project_iv

        if len(steps) != 1:
            raise ValueError("请单独运行工具变量诊断，需对齐中美两地的交易时点。")
        if plan.get("stage", 19) < 19:
            raise ValueError(
                f"项目 IV 需要完整的事后 20 个交易日。按本次观察上限只有 {plan['stage'] + 1} 日，未调用后续数据。"
            )
        return project_iv.run(plan, source)
    active = [k for k in steps if k in DYNAMIC]
    result = paired_event.run(dict(plan, steps=active), source)
    for k in steps:
        if k not in active:
            result["pending"].append(k)
            result["status"] = "partial"
            result["risks"].append(f"当前行情没有运行 {k}，该步骤依赖内置指数样本。")
    return result
