"""Turn estimated evidence into a short, reproducible answer with explicit limits."""

from .data_agent import NAMES


def brief(key, m, p):
    if key == "radar":
        return (
            f"当日 {m['return_pct']:+.2f}%"
            if m["return_pct"] is not None
            else "缺少前收盘"
        )
    if key == "baseline":
        return f"累计 {m['control_return_pct']:+.2f}%"
    if key == "did":
        return f"双差 {m['coef']:+.2f}"
    if key == "rdit":
        return f"跳跃 {m['coef']:+.2f}"
    if key == "placebo":
        return f"{int(m['n_ge'])} / {int(m['n'])} ≥ 本次"
    return f"上涨概率 {m['up_probability']:.2%}"


def explain_validation(focus, result, main):
    m = result["metrics"]
    span = result["validation"]
    day = result["as_of"]
    n = m["n_test"]
    score = m["both_right"] + m["model_only"]
    base = m["both_right"] + m["base_only"]
    comparison = f"{'多' if score > base else '少'}判对 {abs(score - base)} 天"
    if focus == "range":
        return (
            f"{main}从 {day} 收盘起，未来五个交易日的累计收益经验区间为 "
            f"[{m['return_5d_lo_pct']:+.2f}%, {m['return_5d_hi_pct']:+.2f}%]。",
            [
                "先用波动率调整历史五日收益，再取中间八成作为区间，上下两端各留出一成。这里的 80% 不能当作上涨概率。",
                f"截至当日，{m['n_test_5d']} 个互不重叠的历史五日窗口里，"
                f"{m['inside_5d']} 个落在各自事前算出的区间内，{m['below_5d']} 个低于下界，"
                f"{m['above_5d']} 个高于上界，实际覆盖率为 {m['coverage_5d']:.1%}。",
                f"区间看第五个交易日收盘相对起点的涨跌。模型单独估算的次日上涨概率是 {m['up_probability']:.2%}，没有估算五日上涨概率。",
            ],
            "这个范围只描述历史波动。突发消息可能让结果超出上下界。",
        )
    if focus == "scores":
        better = (
            "低于"
            if m["brier"] < m["base_brier"]
            else "高于"
            if m["brier"] > m["base_brier"]
            else "等于"
        )
        return (
            f"截至 {day}，{main}最近 {n} 次滚动验证的 AUC 为 {m['auc']:.3f}，概率误差 Brier 为 {m['brier']:.4f}。",
            [
                f"从这段历史中各抽一天，一天上涨，一天没涨。模型把上涨那天排在前面的比例约 {m['auc']:.1%}，并列算半次。这个比例是 AUC，随机排序的参照值为 50%。",
                f"Brier 衡量报出的概率离实际结果有多远。上涨记 1，其余记 0，计算误差平方的平均值，越小越好。模型的误差{better}历史频率基准的 {m['base_brier']:.4f}。",
                f"如果只看方向，以上涨概率达到 50% 判涨，模型判对 {score} 天，基准判对 {base} 天。",
            ],
            "能把上涨日排在前面，不代表每次给出的概率都准确。",
        )
    return (
        f"截至 {day}，{main}最近 {n} 次验证，模型判对 {score} 天（{m['accuracy']:.1%}），"
        f"历史频率基准判对 {base} 天（{m['base_accuracy']:.1%}）。"
        + ("两者打平。" if score == base else f"模型比基准{comparison}。"),
        [
            f"{span['start']} 至 {span['end']}，逐日用上一个交易日收盘时已知的数据预测。基准直接用当时训练期的上涨比例。两者都在概率达到 50% 时判涨。",
            f"两者方向不同的 {m['model_only'] + m['base_only']} 天里，只有模型判对 {m['model_only']} 天，只有基准判对 {m['base_only']} 天。",
            f"这段时间有 {m['up_days']} 天上涨，模型判涨 {m['model_up']} 天，其中判对 {m['hit_up']} 天。基准判涨 {m['base_up']} 天。",
        ],
        "准确率也会受涨跌天数分布影响。这段历史表现不能保证后续预测准确。",
    )


def compose(plan, results, pending, extra):
    p = plan["params"]
    event = p["event"]
    route = plan["intent"]
    volume = p["outcome"] == "volume"
    outcome = "成交量" if volume else "日收益率"
    unit = "对数成交量点" if volume else "日对数百分点"
    pair, main = NAMES[p["treated"]], NAMES[p["control"]]
    post = p["post"]
    did_windows = plan.get("multi_did") or []

    def metric(k):
        return results.get(k, {}).get("metrics")

    m = metric("radar")
    b = metric("baseline")
    d = metric("did")
    r = (
        extra.get("gap")
        if route == "gap" and (extra or {}).get("gap")
        else metric("rdit")
    )
    h = metric("placebo")
    f = metric("forecast")
    paragraphs = []
    risks = []
    primary = []
    points = []
    selection = plan.get("selection")
    if selection:
        primary.append(
            f"截至 {selection['end']} 的 {selection['count']} 个交易日里，{main}{selection['method']}的一天是 {event}，当日 {selection['value']:+.2f}%。"
        )
    if plan["selected"]:
        risks.append("这是事后挑出的极端样本，不能用来证明提前识别能力。")
    if m and not selection:
        if route == "scan":
            side = dict(up="上涨", down="下跌", all="全部")[p["direction"]]
            alerts = results["radar"]["alerts"]
            primary.append(
                f"截至 {event}，按滚动 121 日绝对涨跌幅前 {p['cutoff']} 名筛选{main}的{side}异动。"
            )
            if alerts:
                points = [
                    dict(date=x["date"], value=x["return_pct"]) for x in alerts[:4]
                ]
                paragraphs.append("最近符合条件的日期列在下方，点选后可直接复盘。")
            else:
                paragraphs.append(
                    "当前没有符合条件的异动日。可换一个截止日或放宽门槛。"
                )
        elif route in ("analog", "joint"):
            if m["analog_count"]:
                primary.append(
                    f"找到 {m['analog_count']} 个与 {event} 同方向且量价接近的历史日期。{main}随后五个交易日平均涨跌 {m['analog_mean_5d_pct']:+.2f}%，上涨占 {m['analog_up_pct']:.0f}%。"
                )
                paragraphs.append(
                    f"作为对照，全部 {m['baseline_count']} 个可用历史窗口中，上涨占 {m['baseline_up_pct']:.1f}%。所有入选窗口都在本次事件前结束。"
                )
                risks.append("相似日数量有限，样本比例不等于这一次的上涨概率。")
            else:
                primary.append("事件前没有足够的完整窗口来配对相似行情。")
        else:
            opening = f"{event}，{main}收于 {m['close']:.2f} 点"
            if m["return_pct"] is not None:
                opening += f"，当日 {m['return_pct']:+.2f}%"
            if m["price_rank"] is not None:
                opening += f"，绝对涨跌幅在近 121 日排第 {m['price_rank']}"
            primary.append(opening + "。")
        if route == "signal" or (route == "full" and not d):
            if m["volume_multiple"] is not None:
                paragraphs.append(
                    f"当日成交量为事前基准的 {m['volume_multiple']:.2f} 倍。"
                    + results["radar"]["conclusion"].split("：")[-1].split("。")[0]
                    + "。"
                )
            if m["prior_days"] and not plan.get("previous_cutoff"):
                paragraphs.append(
                    f"若门槛定在前 {p['cutoff']} 名，之前 {m['prior_days']} 个有效交易日中有 {m['price_review_days']} 天需要复核。"
                )
        elif route == "analog":
            points = [
                dict(date=x["date"], value=x["return_pct"])
                for x in results["radar"]["analogs"][:3]
            ]
    if m and m["prior_days"] and plan.get("previous_cutoff"):
        old_gate = plan["previous_cutoff"]
        old = next(
            (
                item
                for item in results["radar"]["thresholds"]
                if item["cutoff"] == old_gate
            ),
            None,
        )
        if old and old["price_review_days"] is not None:
            before, after = old["price_review_days"], m["price_review_days"]
            effect = (
                f"少查 {before - after} 天"
                if after < before
                else f"多查 {after - before} 天"
                if after > before
                else "工作量不变"
            )
            paragraphs.insert(
                0,
                f"在{main}同一段事前 {m['prior_days']} 日中，门槛从前 {old_gate} 名改到前 {p['cutoff']} 名，需复核的天数从 {before} 变为 {after}，{effect}。",
            )
            risks.append("这里统计的是人工复核工作量，不能据此判断漏报率。")
    if b and (route == "baseline" or (plan.get("flow") and route!="full" and not d)):
        primary.append(
            f"在 {results['baseline']['as_of']} 结束的窗口中，{pair}累计收益 {b['treated_return_pct']:+.2f}%，{main}为 {b['control_return_pct']:+.2f}%。"
        )
        for side, name in (("treated", pair), ("control", main)):
            paragraphs.append(
                f"{name}年化波动 {b[side + '_ann_vol_pct']:.2f}%，最大回撤 {b[side + '_drawdown_pct']:.2f}%。"
            )
        risks.append(
            f"窗口从事件前 20 日算起，最多到含事件日的第 {post} 个收盘。短期波动年化后可能不稳定。"
        )
    if d:
        t = d["treated_post"] - d["treated_pre"]
        c = d["control_post"] - d["control_pre"]
        direction = "高" if d["coef"] > 0 else "低"
        prefix = (
            (
                "两边都放量，"
                if t > 0 and c > 0
                else "两边都缩量，"
                if t < 0 and c < 0
                else ""
            )
            if volume
            else ""
        )
        primary.append(
            f"{prefix}比较事前 20 日与事件起 {post} 日，{pair}的{'放量幅度' if volume and t > 0 and c > 0 else '日均成交量指标变化' if volume else '日均对数收益变化'}比{main}{direction} {abs(d['coef']):.2f} 个{unit}。"
        )
        if len(did_windows) > 1:
            did_results = {
                int(x["days"]): x
                for x in extra.get("windows", {}).get("did", [])
                if isinstance(x, dict) and "days" in x and "coef" in x
            }
            try:
                from studio_api import calendar as _calendar

                available = (
                    _calendar().index(plan["as_of"])
                    - _calendar().index(event)
                    + 1
                )
            except (ValueError, KeyError):
                available = int(p.get("stage", post - 1)) + 1
            chunks = []
            for w in did_windows:
                w = int(w)
                if w in did_results:
                    chunks.append(f"{w} 日双差 {did_results[w]['coef']:+.2f}")
                else:
                    chunks.append(
                        f"{w} 日窗口需要 {w} 个交易日，当前只有 {available} 日，"
                        f"还缺 {max(w - available, 0)} 日"
                    )
            if chunks:
                primary.append(
                    "按 "
                    + "、".join(f"{int(w)} 日" for w in did_windows)
                    + "分别复算："
                    + "，".join(chunks)
                    + "。"
                )
        if route == "full" and volume and t > 0 and c > 0:
            primary.append(f"双差为 {d['coef']:+.2f}，符号取决于哪边放量更多。")
        if route == "reference":
            ref = d["treated_pre"] + c
            primary = [
                f"假设{pair}跟{main}的{outcome}指标变化幅度相同，{pair}事后均值应为 {ref:+.2f}，实际为 {d['treated_post']:+.2f}。两者相差 {d['coef']:+.2f} 个{unit}。"
            ]
            paragraphs.append(
                f"计算时，从{pair}事前均值 {d['treated_pre']:+.2f} 出发，加上{main}前后变化 {c:+.2f}。"
            )
            risks.append("这是一个有条件的比较值，无法还原事件没有发生时的真实市场。")
        if route == "did":
            paragraphs.append(
                f"先算各自的前后变化。{pair}为 {t:+.2f}，{main}为 {c:+.2f}。前者减后者，双差为 {d['coef']:+.2f}。"
                + (
                    "负号表示放量幅度较小，两边实际都在放量。"
                    if volume and t > 0 and c > 0 and d["coef"] < 0
                    else ""
                )
            )
        if route == "strength":
            windows = extra.get("windows", {}).get("did", [])
            if len(windows) > 1:
                same = windows[0]["coef"] * windows[1]["coef"] > 0
                paragraphs.append(
                    "换一个窗口复算，"
                    + "，".join(f"{x['days']} 日双差 {x['coef']:+.2f}" for x in windows)
                    + ("，方向一致。" if same else "，方向不一致，结论对窗口敏感。")
                )
            else:
                paragraphs.append("目前只能算出一档双差，尚无法做跨窗口比较。")
        if route in ("strength", "did", "effect"):
            paragraphs.append(
                f"双差的 95% 区间为 [{d['ci_lo']:+.2f}, {d['ci_hi']:+.2f}]，"
                + (
                    "跨过零，方向还不确定。"
                    if d["ci_lo"] <= 0 <= d["ci_hi"]
                    else "未跨过零。"
                )
            )
        if d["pretrend_p"] < 0.05:
            risks.append(
                f"事前趋势检验 p={d['pretrend_p']:.3g}，两组事前走势已经有差异。"
            )
        elif route == "strength":
            risks.append(
                f"事前趋势检验 p={d['pretrend_p']:.3g}，短样本下仍无法确认平行趋势。"
            )
    if r:
        if route == "gap":
            primary.append(
                f"{pair}减{main}的{outcome}组差在事件分界处估计跳跃 {r['coef']:+.2f} 个{unit}，95% 区间 [{r['ci_lo']:+.2f}, {r['ci_hi']:+.2f}]。"
            )
            paragraphs.append(
                f"这里估计的是{pair}与{main}的差（{pair}减{main}），不是单只指数；分界前后各取 {p['bandwidth']} 个交易日。"
            )
            risks.append("组差断点反映的是两只指数的相对变化，仍需结合同期消息与原有趋势解释。")
        elif route == "rdit":
            primary.append(
                f"{main}的{outcome}在事件分界处估计跳跃 {r['coef']:+.2f} 个{unit}，95% 区间 [{r['ci_lo']:+.2f}, {r['ci_hi']:+.2f}]。"
            )
            paragraphs.append(
                f"分界前后各取 {p['bandwidth']} 个交易日，离分界越近权重越大。两条拟合线在分界处的高度差就是这个数字。"
            )
            risks.append("同期消息与原有趋势的变化也可能造成跳跃。")
        elif route == "strength" and extra.get("gap"):
            paragraphs.append(
                f"改用同一组指数差看事件边界，断点为 {extra['gap']['coef']:+.2f}。断点衡量局部跳跃，双差衡量前后均值变化。"
            )
        else:
            paragraphs.append(
                f"单看{main}，事件分界处的{outcome}跳跃为 {r['coef']:+.2f} 个{unit}。它衡量指数自身的变化。"
            )
    if h and route in ("strength", "effect", "full"):
        paragraphs.append(
            f"把相同算法移到事前 {int(h['n'])} 个假想日期，有 {int(h['n_ge'])} 次双差绝对值至少与本次一样大。"
        )
    if d:
        risks.append("两组可能同时受冲击，双差本身不足以证明因果。")
        if h and route == "strength":
            risks.append("伪事件窗口有重叠，出现次数只作历史对照。")
    if f and route == "future" and plan.get("forecast_focus"):
        headline, detail, caution = explain_validation(
            plan["forecast_focus"], results["forecast"], main
        )
        primary.append(headline)
        paragraphs.extend(detail)
        risks.append(caution)
    elif f:
        forecast = (
            f"按 {event} 收盘时的信息，{main}次日上涨概率为 {f['up_probability']:.2%}。"
        )
        if route == "future":
            primary.append(forecast)
            fit = results["forecast"].get("explanation")
            if fit:
                labels = {
                    "day": "当日涨跌",
                    "week": "近 5 日涨跌",
                    "month": "近 20 日涨跌",
                    "sigma": "年化波动率",
                    "relative_volume": "相对成交量",
                }
                signal = max(
                    fit["features"],
                    key=lambda x: abs(x["neutral_probability"] - f["up_probability"]),
                )
                paragraphs.append(
                    f"逐项换成训练均值时，{labels[signal['key']]}带来的变化最大。"
                    f"只换这一项，试算概率为 {signal['neutral_probability']:.2%}。"
                    "这只能解释模型如何打分。"
                )
        else:
            paragraphs.append(forecast)
        if route in ("future", "joint"):
            paragraphs.append(
                f"之后五个交易日的累计收益 80% 经验区间为 [{f['return_5d_lo_pct']:+.2f}%, {f['return_5d_hi_pct']:+.2f}%]。"
            )
            paragraphs.append(
                f"此前 {f['n_test']} 次滚动验证中，模型方向准确率 {f['accuracy']:.1%}，历史频率基准 {f['base_accuracy']:.1%}，AUC 为 {f['auc']:.3f}。"
            )
            risks.append(
                "这次预测只用当时已知的数据。"
                + (
                    "区分涨跌的能力接近随机。"
                    if abs(f["auc"] - 0.5) < 0.06
                    else "历史结果不能保证未来表现。"
                )
            )
    if pending:
        reasons = list(
            dict.fromkeys(
                v for k, v in pending.items() if k != "placebo" or "did" not in pending
            )
        )
        paragraphs.append("有些估计仍需等待更多行情。" + " ".join(reasons))
    if not primary and plan.get("flow") and results:
        primary.append(paragraphs.pop(0) if paragraphs else next(iter(results.values()))["conclusion"])
    if not primary:
        primary.append("目前的交易日数据还不够，无法完成这次估计。")
    return dict(
        headline="".join(primary), paragraphs=paragraphs, risks=risks, points=points
    )


def followups(plan, results, pending):
    p = plan["params"]
    if pending and (plan.get("at_end") or "事前交易日" in str(pending)):
        return ["完整复盘九二四的成交量", "预测最新收盘后的涨跌", "扫描最近的大跌日"]
    if "did" in pending or "rdit" in pending:
        if "还差" in str(pending) and plan["as_of"] == p["event"]:
            return [f"推进到第{p['post']}个交易日", "找历史相似日", "预测次日涨跌"]
        return [f"推进到第{p['bandwidth']}个交易日", "只看首日信号", "找历史相似日"]
    if plan["intent"] in ("future", "joint"):
        questions = {
            "accuracy": "模型到底准不准？",
            "range": "五日区间是什么意思？",
            "scores": "AUC 和 Brier 怎么看？",
        }
        focus = plan.get("forecast_focus")
        audit = [q for key, q in questions.items() if key != focus][:2]
        return [*audit, "拆解概率" if focus else "找历史相似日", "完整复盘这一天"]
    if plan["intent"] in ("scan", "signal", "analog"):
        return [
            "完整复盘这一天",
            "预测次日涨跌",
            "收紧门槛会少查几天？" if p["cutoff"] != 3 else "放宽门槛会多查几天？",
        ]
    return [
        "为什么双差是负的？"
        if results.get("did", {}).get("metrics", {}).get("coef", 1) < 0
        else "双差怎么算的？",
        "换成收益率呢？" if p["outcome"] == "volume" else "换成成交量呢？",
        ("窗口改成10天" if p["post"] == 5 else "改用5日窗口")
        if plan["intent"] == "strength"
        else "这个结论稳健吗？",
        "如果没有这次事件呢？" if plan["intent"] == "did" else "预测次日涨跌",
    ]
