"""Rebuild the five-index panel from the two archived midterm sources."""
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW = DATA / "raw"
NAMES = {"sh000300": "沪深300", "sh000905": "中证500", "sh000001": "上证综指",
         "sz399006": "创业板指", "sh000012": "上证国债指数"}
EVENTS = [
    ("2020-02-03", "春节后复市", "https://www.sse.com.cn/star/media/news/c/c_20200127_4991583.shtml"),
    ("2022-03-16", "国务院金融委专题会议", "https://finance.people.com.cn/n1/2022/0316/c1004-32376258.html"),
    ("2024-09-24", "国新办金融政策发布会", "https://www.sse.com.cn/home/component/news/c/c_20240924_10762338.shtml"),
]


def verify(path, hashes):
    if sha256(path.read_bytes()).hexdigest() != hashes[path.name]:
        raise ValueError(f"Source hash differs from midterm manifest: {path.name}")


def build():
    manifest = json.loads((RAW / "midterm_manifest.json").read_text(encoding="utf-8"))
    blocks, checks = [], []
    for ticker, name in NAMES.items():
        src = RAW / f"{ticker}.csv"
        other = RAW / f"sina_{ticker}.json"
        for path in (src, other):
            verify(path, manifest["sha256"])
        frame = pd.read_csv(src, parse_dates=["date"])
        if frame.date.duplicated().any() or not frame.date.is_monotonic_increasing:
            raise ValueError(f"Invalid date key: {ticker}")
        cols = ["open","high","low","close","volume"]
        valid = frame[cols].notna().all(axis=1) & frame[cols].gt(0).all(axis=1)
        inside = frame[["open","close"]].ge(frame.low, axis=0) & frame[["open","close"]].le(frame.high, axis=0)
        if not valid.all() or not inside.all().all():
            raise ValueError(f"Invalid quote: {ticker}")
        sina = pd.DataFrame(json.loads(other.read_text(encoding="utf-8")))
        sina["date"] = pd.to_datetime(sina["day"])
        compare = frame.merge(sina[["date","close","volume"]], on="date",
                              suffixes=("_tx","_sn"), validate="one_to_one")
        gap = (compare.close_tx - compare.close_sn.astype(float)).abs()
        vol_gap = (100 * compare.volume_tx - compare.volume_sn.astype(float)).abs()
        relative = vol_gap / compare.volume_sn.astype(float)
        if gap.max() > .011 or relative.max() > 1e-5:
            raise ValueError(f"Cross-vendor discrepancy: {ticker}")
        checks.append(dict(code=ticker[2:], rows=len(frame), common=len(compare),
                           first_common=compare.date.min().date(), last_common=compare.date.max().date(),
                           max_abs_close_diff=gap.max(), exact_volume_units=int((vol_gap < .5).sum()),
                           max_abs_volume_after_100x=vol_gap.max(), max_relative_volume_diff=relative.max()))
        blocks.append(frame.assign(code=ticker[2:], name=name))
    panel = pd.concat(blocks, ignore_index=True).sort_values(["date","code"])
    if not panel.groupby("date").code.nunique().eq(len(NAMES)).all():
        raise ValueError("The five indices have different calendars")
    panel[["date","code","name","close","volume"]].to_csv(DATA / "index_daily.csv", index=False)
    pd.DataFrame(checks).to_csv(DATA / "source_checks.csv", index=False)
    px = panel.pivot(index="date",columns="code",values="close")
    returns = np.log(px).diff()
    pairs = [("000300","000012")] + list(combinations([x[2:] for x in NAMES if x != "sh000012"],2))
    out = {}
    for left,right in pairs:
        out[left + "_" + right] = returns[left].rolling(120).corr(returns[right])
    corr = pd.DataFrame(out).loc["2019-01-02":]
    event_rows = []
    for day, label, url in EVENTS:
        i = corr.index.get_loc(day)
        for offset in (-1,0,1,5,20):
            row = corr.iloc[i+offset].to_dict()
            event_rows.append({"event":label,"event_date":day,"event_day":offset,
                               "date":corr.index[i+offset].date(),**row,"policy_url":url})
    pd.DataFrame(event_rows).to_csv(DATA / "midterm_p6_event_dates.csv",index=False)
    return panel


if __name__ == "__main__":
    df = build()
    print(f"{df.code.nunique()} indices, {len(df):,} rows, {df.date.min().date()} to {df.date.max().date()}.")
