"""Align user-defined event dates without broadening the list using model guesses."""

from bisect import bisect_left
from datetime import date, timedelta
import re

from . import taskplan, discovery_intent as di, macro
from .quote_source import _complete_day

_CUTOFF = re.compile(r"(?:截至|截止(?:到)?|只到|观察至|不晚于)\s*[:：]?\s*")


def dates_and_cap(question):
    text = di.normalized(question)
    matched = _CUTOFF.split(text, maxsplit=1)
    days = taskplan._dates(matched[0])
    cap = None
    if len(matched) == 2:
        after = taskplan._dates(matched[1])
        if after:
            cap = after[0]
            days = list(dict.fromkeys([*days, *after[1:]]))
    return days, cap


def specification(question, supplied, horizons, local):
    days, cap = dates_and_cap(question)
    if (
        not isinstance(supplied, list)
        or not 1 <= len(supplied) <= 16
        or not all(isinstance(d, str) and d in days for d in supplied)
        or len(set(supplied)) != len(supplied)
    ):
        raise ValueError("仅可使用用户给出的事件日期，最多 16 个。其余事件先检索原文并使用来源编号。")
    if (
        not isinstance(horizons, list)
        or not 1 <= len(horizons) <= 8
        or not all(type(h) is int and 1 <= h <= 120 for h in horizons)
        or len(set(horizons)) != len(horizons)
    ):
        raise ValueError("请给出一至八个不同的窗口，各为 1 至 120 个交易日。")
    from studio_api import calendar

    sessions = calendar()
    pos = bisect_left(sessions, max(supplied)) + max(horizons) - 1
    if pos < len(sessions) or local:
        end = sessions[min(pos, len(sessions) - 1)]
    else:
        end = (date.fromisoformat(max(supplied)) + timedelta(days=2 * max(horizons) + 20)).isoformat()
    end = min(cap or end, end, _complete_day().isoformat())
    if min(supplied) > end:
        raise ValueError("指定日期超出可观察的行情范围，请核对观察截止日和本地行情。")
    events = [
        dict(id=f"U{days.index(day) + 1}", session=day, title=f"用户指定 · {day}") for day in supplied
    ]
    before = bool(re.search(r"前后|事前.{0,12}事后|之前.{0,12}之后", question))
    start = min(supplied)
    if before:
        if sessions[0] <= start <= sessions[-1]:
            start = sessions[max(bisect_left(sessions, start) - max(horizons), 0)]
        else:
            start = (date.fromisoformat(start) - timedelta(days=2 * max(horizons) + 20)).isoformat()
    return dict(events=events, horizons=horizons, start=start, end=end, dates=supplied, before=before)


def plan(question, source):
    """Explicit lists only. Ordinary start/end intervals belong to the market tools."""
    text = di.normalized(question)
    if not re.search("收益|涨跌|表现|回报|反应|多事件窗口", text) or re.search(
        r"公告|新闻|检索|搜索|异常收益|双差|双重差分|因果|回归|预测|断点|波动|相关|不要计算|不算收益|不看行情",
        text,
    ):
        return None
    if not re.search(
        r"分别|各自|各取|事件窗口|多事件|事件日|这几天|这两天|两个日期|对比|比较|[、，,和及].*?后", text
    ):
        return None
    days, _ = dates_and_cap(text)
    if len(days) < 2:
        return None
    masked = di.DAY.sub("ⓓ", _CUTOFF.split(text, maxsplit=1)[0])
    if re.search(r"ⓓ(?:到|至|[-~—–])ⓓ|期间|区间", masked):
        return None
    if not re.search(
        r"事件|分别|之后|当日|各自|日后|前后|后[0-9]|窗口|各取|当天|\d+个?(?:交易日|日|天)(?:的)?(?:收益|涨跌|表现|回报)",
        masked,
    ):
        return None
    codes = taskplan._symbols(text, {}, source["online"] and source["provider"] != "local")
    if not codes and macro.BROAD.search(text):
        codes = [macro.PROXY]
    if not codes:
        return None
    if len(codes) > 2:
        raise ValueError("多事件窗口最多选择一个研究标的和一个市场基准。")
    nums = re.findall(r"((?:\d{1,3}(?:、|和|,|与|及|/))*\d{1,3})个?(?:交易日|日|天)", masked)
    horizons = list(dict.fromkeys(int(n) for item in nums for n in re.findall(r"\d+", item)))
    if re.search("当日|当天", masked) and 1 not in horizons:
        horizons.insert(0, 1)
    spec = specification(
        question, days, horizons or [1, 5, 20], not source["online"] or source["provider"] == "local"
    )
    return dict(kind="market", codes=codes, steps=["event_windows"], bans=[], **spec)
