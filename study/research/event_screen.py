"""Replay two close-of-day triage rules using only an index's trailing observations."""
from pathlib import Path

import numpy as np
import pandas as pd

from estimate import CTRL, DATA, EVENTS

ROOT = Path(__file__).resolve().parents[1]
LOOKBACK = 120
REPLAY_DAYS = 250
RANK_CUTOFFS = (6, 3)


def historical_rank(series):
    """A new high has rank 1. Ties take the less extreme rank."""
    return series.rolling(LOOKBACK + 1).apply(
        lambda window: 1 + np.count_nonzero(window[:-1] >= window[-1]), raw=True
    )


def screening_table(market):
    daily = market.set_index("date").sort_index()
    if daily.index.has_duplicates:
        raise ValueError("The market index must have one closing observation per date.")
    ranks = pd.DataFrame({
        "price_rank": historical_rank(daily.close.pct_change(fill_method=None).abs()),
        "volume_rank": historical_rank(daily.volume),
    })
    records = []
    for event in EVENTS:
        i = ranks.index.get_loc(event)
        prior = ranks.iloc[max(0, i - REPLAY_DAYS):i]
        if len(prior) != REPLAY_DAYS or prior.isna().any().any():
            raise ValueError(f"Insufficient market history before {event}.")
        today = ranks.iloc[i].astype(int)
        for cutoff in RANK_CUTOFFS:
            price_hit = prior.price_rank <= cutoff
            volume_hit = prior.volume_rank <= cutoff
            records.append(dict(
                event=event, cutoff_rank=cutoff, rank_sample=LOOKBACK + 1,
                price_rank=today.price_rank, volume_rank=today.volume_rank,
                review_today=today.price_rank <= cutoff,
                extra_execution_review_today=max(today.price_rank, today.volume_rank) <= cutoff,
                prior_start=prior.index[0], prior_end=prior.index[-1], prior_days=len(prior),
                price_review_days=int(price_hit.sum()),
                price_and_volume_days=int((price_hit & volume_hit).sum()),
            ))
    return pd.DataFrame(records)


def main():
    data = pd.read_csv(DATA, dtype={"code": str})
    results = screening_table(data.loc[data.code == CTRL])
    out = ROOT / "results" / "event_monitor"
    out.mkdir(parents=True, exist_ok=True)
    results.to_csv(out / "screening.csv", index=False)

    small = results[results.cutoff_rank == RANK_CUTOFFS[0]]
    lines = [
        r"\begin{tabular}{@{}lrrrr@{}}\toprule",
        r" & \multicolumn{2}{c}{事件日的排序（1 为最高）} & \multicolumn{2}{c}{事前 250 日触发的天数}\\",
        r"\cmidrule(lr){2-3}\cmidrule(l){4-5}",
        r"事件 & 绝对收益率 & 成交手数 & 价格复核 & 其中量价同时触发\\\midrule",
    ]
    for row in small.itertuples():
        lines.append(
            f"{EVENTS[row.event]} & {row.price_rank} & {row.volume_rank} & "
            f"{row.price_review_days} & {row.price_and_volume_days}" + r"\\"
        )
    lines.append(r"\bottomrule\end{tabular}")
    table = ROOT / "报告" / "统计表" / "事前筛查.tex"
    table.parent.mkdir(parents=True, exist_ok=True)
    table.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
