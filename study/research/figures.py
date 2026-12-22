"""Plot the six local fits from the study estimates and provide shared figure settings."""
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

EVENTS = [("2020-02-03","2020.02.03  春节后复市"),
          ("2022-03-16","2022.03.16  金融委会议"),("2024-09-24","2024.09.24  政策发布会")]
INK, TEAL, RUST, MUTED = "#242C31", "#006E70", "#9B402D", "#57636A"


def prepare():
    names = {f.name for f in font_manager.fontManager.ttflist}
    fonts = [f for f in ("Microsoft YaHei","Noto Sans CJK SC","SimHei") if f in names]
    if fonts: plt.rcParams["font.family"] = fonts[:1]
    plt.rcParams.update({"axes.unicode_minus":False, "pdf.fonttype":42,
                         "axes.labelcolor":INK, "text.color":INK,"font.size":10.5,
                         "xtick.color":MUTED,"ytick.color":MUTED})


def decorate(ax):
    ax.spines[["left","right","top"]].set_visible(False)
    ax.spines["bottom"].set_color("#A5ACAC")
    ax.tick_params(axis="both",length=0)
    ax.grid(axis="y",color="#E0E3E2",linewidth=.6)
    ax.set_axisbelow(True)


def save(fig,path,formats=("png","pdf")):
    for ext in formats:
        fig.savefig(path.with_suffix("."+ext),bbox_inches="tight",dpi=180,pad_inches=.12)
    plt.close(fig)


def draw(datasets,out):
    prepare()
    out.mkdir(exist_ok=True,parents=True)
    panel = datasets["event_panel"]
    fig,axes=plt.subplots(2,3,figsize=(11,5),sharex=True,sharey="row")
    fig.subplots_adjust(wspace=.16,hspace=.26,top=.92,bottom=.14)
    for col,(event,title) in enumerate(EVENTS):
        ss=panel[(panel.event==event)&(panel.code=="000300")&panel.k.between(-15,14)]
        for row,outcome in enumerate(["log_return","log_volume"]):
            ax=axes[row,col]
            r=datasets["rdit"].query("event == @event and series == '000300' and outcome == @outcome and bandwidth == 15").iloc[0]
            ax.scatter(ss.k,ss[outcome],s=17,color="#8E989C",alpha=.90)
            for x,a,b,color in [(np.array([-15,-.5]),r.pre_intercept,r.pre_slope,INK),
                                (np.array([-.5,14]),r.pre_intercept+r.coef,r.post_slope,TEAL)]:
                ax.plot(x,a+b*(x+.5),color=color,lw=2)
            ax.axvline(-.5,color=RUST,ls=":",lw=1.1); decorate(ax)
            ax.set_xticks([-15,-10,-5,0,5,10],["−15","−10","−5","0","+5","+10"])
        axes[0,col].set_title(title,loc="left",fontsize=11)
        axes[1,col].set_xlabel("相对交易日")
    axes[0,0].set_ylabel("沪深300日收益（对数点）")
    axes[1,0].set_ylabel("标准化日成交量（对数点）")
    save(fig,out/"discontinuities")
