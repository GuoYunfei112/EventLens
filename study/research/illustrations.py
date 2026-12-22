"""Reconstruct the two midterm correlation panels from the packaged daily closes."""
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

from figures import EVENTS, INK, prepare, decorate, save

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results"
NAMES = {"000001":"上证综指", "000300":"沪深300", "399006":"创业板指", "000905":"中证500"}
COLORS = ["#323E48","#A94B32","#3D8790","#6B5F92","#9C7843","#47734A"]


def rolling_plot(returns):
    pair = "000300","000012"
    bond = returns[pair[0]].rolling(120).corr(returns[pair[1]]).loc["2019-01-02":]
    pairs = list(combinations(NAMES,2))
    equity = pd.DataFrame({a+"_"+b:returns[a].rolling(120).corr(returns[b])
                           for a,b in pairs}).loc[bond.index]
    assert equity.notna().all().all() and bond.notna().all()
    # Check reconstructed values against the original notebook exhibit at all archived event snapshots.
    snap = pd.read_csv(ROOT/"data/midterm_p6_event_dates.csv",parse_dates=["date"]).set_index("date")
    for a,b in pairs:
        key=a+"_"+b
        witness=key if key in snap else b+"_"+a
        np.testing.assert_allclose(equity.loc[snap.index,key],snap[witness],atol=1e-10)
    np.testing.assert_allclose(bond.loc[snap.index],snap["000300_000012"],atol=1e-10)

    fig,(ax0,ax1)=plt.subplots(2,1,figsize=(10.6,6.6),sharex=True,
                               gridspec_kw={"height_ratios":[.82,1.18]})
    fig.subplots_adjust(hspace=.34,top=.92,bottom=.15)
    ax0.plot(bond.index,bond,color=INK,lw=1.15)
    ax0.axhline(0,color="#9BA4A6",ls="--",lw=.75)
    ax0.set_title("沪深300与上证国债指数",loc="left",fontsize=11)
    ax1.set_title("四个权益指数，两两配对",loc="left",fontsize=11)
    for i,(a,b) in enumerate(pairs):
        ax1.plot(equity.index,equity[a+"_"+b],label=f"{NAMES[a]} / {NAMES[b]}",
                 color=COLORS[i],lw=1.13)
    for ax in (ax0,ax1):
        decorate(ax); ax.set_xlim(bond.index[0],bond.index[-1])
        ax.set_ylabel("120日相关系数")
        for date,_ in EVENTS:
            ax.axvline(pd.Timestamp(date),color="#7A827F",ls=":",lw=.9,alpha=.8,zorder=1)
    for (date,_),label in zip(EVENTS,["春节后复市","金融委会议","金融政策发布会"]):
        ax0.annotate(date+"\n"+label,xy=(pd.Timestamp(date),1),xycoords=("data","axes fraction"),
                     xytext=(4,-1),textcoords="offset points",va="top",ha="left",fontsize=8,
                     bbox={"facecolor":"white","alpha":.85,"edgecolor":"none","pad":1.2})
    lower = equity["399006_000905"]
    trough = lower.idxmin()
    ax1.scatter(trough,lower.loc[trough],s=30,color=COLORS[-1],zorder=7)
    ax1.annotate(f"{trough:%Y-%m-%d}   {lower.min():.3f}",(trough,lower.min()),
                 xytext=(-70,-17),textcoords="offset points",ha="center",fontsize=9,
                 arrowprops={"arrowstyle":"-","color":COLORS[-1],"lw":.8})
    ax1.set_ylim(.47,1.015)
    ax1.xaxis.set_major_locator(mdates.YearLocator())
    ax1.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax1.legend(frameon=False,ncol=3,loc="upper center",bbox_to_anchor=(.5,-.12),
               fontsize=9,columnspacing=1.65,handlelength=2.4)
    return fig


def main():
    prepare()
    daily=pd.read_csv(ROOT/"data/index_daily.csv",dtype={"code":str},parse_dates=["date"])
    price=daily.pivot(index="date",columns="code",values="close").sort_index()
    returns=100*np.log(price).diff()
    destination=OUT/"figures"
    destination.mkdir(parents=True,exist_ok=True)
    save(rolling_plot(returns),destination/"origin",formats=("png",))


if __name__ == "__main__":
    main()
