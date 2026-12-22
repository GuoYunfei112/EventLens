"""Plot a four-cell DID contrast for relative volume after the September 24 event.

Run from the project root with python research/did_contrast.py. Both plotted
periods are sample means. Their connecting lines are not daily market paths.
"""
from pathlib import Path
import argparse

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np
import pandas as pd


def draw(results):
    results = Path(results)
    estimates = pd.read_csv(results / "main.csv")
    selected = estimates[(estimates.event == "2024-09-24") & (estimates.outcome == "log_volume")]
    if len(selected) != 1:
        raise ValueError("Expected one primary volume DID for 2024-09-24.")
    ref = selected.iloc[0]
    a, b = ref.treated_pre, ref.treated_post
    c, d = ref.control_pre, ref.control_post
    panel = pd.read_csv(results / "event_panel.csv", dtype={"code":str})
    sample = panel[(panel.event == ref.event) & panel.k.between(-20,4)].copy()
    sample["post"] = sample.k >= 0
    cells = sample.groupby(["code","post"]).log_volume.mean()
    counts = sample.groupby(["code","post"]).size()
    for code, values in (("399006",[a,b]), ("000300",[c,d])):
        np.testing.assert_array_equal(counts.loc[code].values, [20,5])
        np.testing.assert_allclose(cells.loc[code].values, values, atol=1e-9)
    benchmark = a + (d - c)
    np.testing.assert_allclose(b - benchmark, ref.coef, atol=1e-9)

    names = {f.name for f in font_manager.fontManager.ttflist}
    chinese = next((n for n in ("SimSun","Noto Serif CJK SC","Microsoft YaHei","SimHei") if n in names), "sans-serif")
    plt.rcParams.update({"font.family": ["Times New Roman",chinese] if "Times New Roman" in names else [chinese],
                         "axes.unicode_minus": False, "pdf.fonttype":42})
    fig, ax = plt.subplots(figsize=(10.0,3.55))
    fig.subplots_adjust(left=.105,right=.98,bottom=.18,top=.91)
    growth, market, alternative = "#830b22", "#204f73", "#696763"
    for vals, color, marker in (([c,d],market,"s"), ([a,b],growth,"o")):
        ax.plot([0,1],vals,lw=2,color=color,marker=marker,ms=5.7,zorder=3)
    ax.plot([0,1],[a,benchmark],ls=(0,(4,3)),lw=1.7,color=alternative,zorder=2)
    ax.scatter(1,benchmark,facecolors="white",edgecolors=alternative,s=40,zorder=4)
    ax.annotate(f"创业板指  {a:.2f}",(0,a),xytext=(-7,4),textcoords="offset points",ha="right",color=growth,fontsize=12)
    ax.annotate(f"沪深 300  {c:.2f}",(0,c),xytext=(-7,-5),textcoords="offset points",ha="right",color=market,fontsize=12)
    ax.text(1.035,b-2.5,f"创业板指实测   {b:.2f}",color=growth,fontsize=12,va="center")
    ax.text(1.035,d,f"沪深 300 实测   {d:.2f}",color=market,fontsize=12,va="center")
    ax.text(1.035,benchmark+6,f"等幅变化参照   {benchmark:.2f}",color=alternative,fontsize=12,va="center")
    # The benchmark is counterfactual only under a stable baseline group gap.
    ax.annotate("",xy=(1.53,b),xytext=(1.53,benchmark),arrowprops={"arrowstyle":"<->","lw":1.45,"color":growth})
    ax.text(1.56,(b+benchmark)/2,f"差中差\n{ref.coef:+.2f}",va="center",color=growth,fontsize=12)
    ax.set_xlim(-.45,1.82);ax.set_ylim(-19,112)
    ax.set_xticks([0,1],["事前 20 日均值","事件日起 5 日均值"])
    ax.set_yticks([0,20,40,60,80,100]); ax.set_ylabel("标准化日成交量（对数点）",fontsize=12)
    ax.tick_params(axis="both",length=0,labelsize=12,pad=5)
    ax.grid(axis="y",color="#deddda",lw=.6);ax.set_axisbelow(True)
    ax.spines[["top","right","left"]].set_visible(False)
    ax.spines["bottom"].set_color("#a8aaa9")
    folder = results / "figures"
    folder.mkdir(parents=True,exist_ok=True)
    for ext in ("png","pdf"):
        fig.savefig(folder / f"did_contrast.{ext}",dpi=220,bbox_inches="tight",pad_inches=.09)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results",type=Path,default=Path(__file__).resolve().parents[1]/"results")
    draw(parser.parse_args().results)