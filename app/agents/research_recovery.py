"""Keep verified identities and measured results intact across planning failures."""

import re

from . import market_data, taskplan

METHODS = {"did", "rdit", "placebo", "iv"}
PAIR = re.compile(r"这两只|这两个|这两家|上述两|刚才两|两只股票|两只个股|这对|它们|二者|这两支")
RATE = re.compile(
    r"(?:最近|最新|上)一?次?.{0,10}(?:降息|加息|降准)|(?:降息|加息|降准).{0,10}(?:最近|最新|上次)"
)


def policy_matches(q, sources):
    """Screen publication text for a decision, as distinct from a recurring rate quote."""
    if not RATE.search(q):
        return []
    verb = "上调|提高|调升|加息" if "加息" in q else "下调|降低|调降|降息|降准"
    field = "存款准备金率" if "降准" in q else "利率|LPR"
    scoped = next(
        (
            x
            for x in ("LPR|贷款市场报价利率", "逆回购|政策利率", "再贷款|再贴现|结构性")
            if re.search(x, q, re.I)
        ),
        None,
    )
    candidates = []
    for k, row in sources.items():
        if not row["verified"]:
            continue
        title = row["title"]
        text = title + " " + row["snippet"][:320]
        if row.get("source") == "美联储":
            if re.search("美联储|美国|FOMC|Federal Reserve", q, re.I) and "降准" not in q:
                action = "raise" if "加息" in q else "lower"
                if re.search(rf"decided to {action} the target range", text, re.I):
                    candidates.append(k)
            continue
        if re.search(r"预测|或将|有望|可能|未下调|未上调|维持不变|暂不|预期|解读|回顾", title):
            continue
        if not re.search("美联储|美国|美元", q) and re.search(
            "美联储|美国联邦|欧洲央行|日本央行|英国央行", title
        ):
            continue
        if re.search("美联储|美国", q) and not re.search("美联储|美国联邦|联邦基金", text):
            continue
        if scoped and not re.search(scoped, text, re.I):
            continue
        if "降准" in q and "外汇" in title and "外汇" not in q:
            continue
        if (
            re.search(f"(?:{verb}).{{0,32}}(?:{field})|(?:{field}).{{0,12}}(?:{verb})", text, re.I)
            or re.search(r"宣布.{0,10}(?:降息|加息|降准)", title)
            and re.search(verb, title)
        ):
            candidates.append(k)
    return sorted(
        candidates, key=lambda k: (sources[k]["date"], "决定" in sources[k]["title"]), reverse=True
    )


def required(q, bans):
    keys = set()
    for k in METHODS:
        pattern = taskplan.FORBID[k] if k != "rdit" else "时间断点|RDiT"
        if k not in bans and re.search(pattern, q, re.I):
            keys.add(k)
    if "did" in bans:
        keys.discard("placebo")
    if re.search("原表|原论文|三次事件|小组研究", q):
        keys.discard("iv")
    return keys


def focus(codes):
    stocks = [c for c in codes if c not in market_data.INDEXES]
    return stocks if len(stocks) == 2 else list(codes)


def targets(q, previous, supplied, method):
    raw = []
    for match in taskplan.SYMBOL.finditer(taskplan.di.DAY.sub(" ", q)):
        try:
            code = market_data.resolve_symbol(match[0], False)
        except ValueError:
            continue
        if code not in raw:
            raw.append(code)
    size = 1 if method == "rdit" else 2
    if len(raw) == size:
        # An explicit control label can reverse the simple order of mention.
        first = taskplan.SYMBOL.search(q)
        if (
            size == 2
            and first
            and (
                re.search("对照组(?:为|是)?$", q[: first.start()])
                or re.match("(?:作为|为|是|作)对照", q[first.end() :])
            )
        ):
            return raw[::-1]
        if (
            size == 2
            and isinstance(supplied, list)
            and all(isinstance(x, str) for x in supplied)
            and set(raw) == set(supplied)
            and re.search("处理组|对照组", q)
        ):
            return supplied
        return raw
    prior = previous.get("focus_codes") or focus(previous.get("codes", []))
    if (
        not raw
        and len(prior) == size
        and (PAIR.search(q) or not supplied or re.search("对调|互换|反过来|窗口|沿用", q))
    ):
        return prior[::-1] if re.search("对调|互换|反过来", q) else prior
    return supplied


def cutoff(q):
    dates = taskplan._dates(taskplan.di.normalized(q))
    return dates[-1] if dates and re.search("截至|截止|只到|观察至", q) else None


def fallback(cards, missing, titles):
    """Only quote server-side values in a deterministic, method-first summary."""
    useful = [c for c in cards if c["key"] != "sources"]
    requested = missing & METHODS
    if requested:
        lead = "、".join(titles[k] for k in sorted(requested)) + "尚未得到可核验的估计。"
        if any(c["key"].startswith("event_windows") for c in useful):
            lead += "已计算的窗口收益只能说明同期表现。"
    else:
        order = [
            "did",
            "rdit",
            "iv",
            "placebo",
            "event_windows",
            "event_study",
            "risk",
            "portfolio",
            "factor_regression",
            "correlation",
            "prices",
        ]
        useful.sort(
            key=lambda c: next(
                (i for i, k in enumerate(order) if c["key"] == k or c["key"].startswith(k + "_")),
                len(order),
            )
        )
        lead = useful[0]["summary"] if useful else "本轮仅取得公开资料，尚无可核验的定量估计。"
        if (
            useful
            and useful[0]["key"] == "did"
            and isinstance(useful[0].get("metrics", {}).get("coef"), (int, float))
        ):
            first = useful[0]
            metrics = first["metrics"]
            unit = (
                "对数成交量点" if first.get("params", {}).get("outcome") == "volume" else "对数收益率点"
            )
            lead = f"双重差分估计为 {metrics['coef']:+.2f} 个{unit}。"
            if metrics.get("ci_lo") is not None and metrics.get("ci_hi") is not None:
                lead += f"95% 区间为 [{metrics['ci_lo']:+.2f}, {metrics['ci_hi']:+.2f}]。"
    paragraphs = []
    for card in useful:
        if (
            card["summary"] != lead
            and len(paragraphs) < 2
            and not card["key"].startswith(("valuation", "statements", "chart"))
        ):
            paragraphs.append(card["summary"])
    if len(useful) > len(paragraphs) + 1:
        paragraphs.append(f"共保留 {len(useful)} 项分析，可在下方逐项核对样本、估计值和适用条件。")
    return lead, paragraphs
