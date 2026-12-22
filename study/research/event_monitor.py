"""Replay the primary domestic estimates from closing observations available at each stage."""
from pathlib import Path
import numpy as np
import pandas as pd
from estimate import CTRL, DATA, EVENTS, TREAT, compact_path, did, discontinuity, pretrend, read_data

ROOT = Path(__file__).resolve().parents[1]
STAGES = (0, 4, 14)


def replay_close(history, event):
    """history ends at the current close. Dates after that close are never passed here."""
    calendar = pd.Index(sorted(history.date.unique()))
    origin = calendar.get_loc(pd.Timestamp(event))
    k = len(calendar) - origin - 1
    if k not in STAGES or origin < 121:
        raise ValueError("Expected a scheduled update and 120 previous one-day returns.")
    panel = history.loc[history.code.isin([CTRL, TREAT])].copy()
    panel["k"] = calendar.get_indexer(panel.date) - origin
    baseline = panel.loc[panel.k.between(-60, -21)].groupby("code").volume
    panel["log_volume"] = 100 * (np.log(panel.volume) - panel.code.map(baseline.apply(lambda v: np.log(v).mean())))
    market = panel.loc[panel.code == CTRL].set_index("k").sort_index()
    simple = 100 * np.expm1(market.log_return / 100)
    row = dict(event=event, stage_k=k, date=calendar[-1].date().isoformat(),
               event_return_pct=simple.loc[0], event_volume_multiple=np.exp(market.at[0, "log_volume"]/100),
               abs_return_exceedances=int((simple.loc[-120:-1].abs() >= abs(simple.loc[0])).sum()))
    for variable in ("return", "volume"):
        outcome = "log_" + variable
        if k >= 4:
            path = compact_path(panel, outcome)
            fit = did(path)
            row["did_" + variable] = fit["coef"]
            row["did_" + variable + "_lo"] = fit["ci_lo"]
            row["did_" + variable + "_hi"] = fit["ci_hi"]
            row["pretrend_" + variable + "_p"] = pretrend(path, event, outcome)[0]["joint_p"]
        if k >= 14:
            fit = discontinuity(market[outcome], 15)
            row["rd_" + variable] = fit["coef"]
            row["rd_" + variable + "_lo"] = fit["ci_lo"]
            row["rd_" + variable + "_hi"] = fit["ci_hi"]
    return row


def main():
    prices = read_data(DATA)
    calendar = pd.Index(sorted(prices.date.unique()))
    rows = []
    for event in EVENTS:
        origin = calendar.get_loc(pd.Timestamp(event))
        for k in STAGES:
            cutoff = calendar[origin + k]
            rows.append(replay_close(prices.loc[prices.date <= cutoff], event))
    result = pd.DataFrame(rows)
    dest = ROOT / "results" / "event_monitor"
    dest.mkdir(parents=True, exist_ok=True)
    result.to_csv(dest / "replay.csv", index=False)
    lines = [
        r"\begin{tabular}{@{}lrrrrrr@{}}\toprule",
        r" & \multicolumn{3}{c}{事件日 $T$} & \multicolumn{2}{c}{$T+4$ 的 DID} & $T+14$ 的 RDD\\",
        r"\cmidrule(lr){2-4}\cmidrule(lr){5-6}\cmidrule(l){7-7}",
        r"事件 & \shortstack{沪深300\\收益率（\%）} & \shortstack{成交量/\\基准均量} & \shortstack{绝对收益至少\\同幅的事前天数} & 收益率 & 成交量 & 收益率\\\midrule",
    ]
    labels = dict(zip(EVENTS, ("春节后复市", "金融委会议", "九二四发布会"), strict=True))
    for row in result[result.stage_k == 14].itertuples():
        values = [labels[row.event], f"${row.event_return_pct:+.2f}$", f"{row.event_volume_multiple:.2f}",
                  str(row.abs_return_exceedances), f"${row.did_return:+.2f}$", f"${row.did_volume:+.2f}$",
                  f"${row.rd_return:+.2f}$"]
        lines.append(" & ".join(values) + r"\\")
    lines.append(r"\bottomrule\end{tabular}")
    (ROOT / "报告" / "统计表" / "收盘回放.tex").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
