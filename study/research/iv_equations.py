"""Paired first-stage and reduced-form regressions; no-network replay of HAC moments."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm
from statsmodels.stats.multitest import multipletests

from context import DATA, OUT, ROOT, EVENTS, HAC_LAG, align, domestic_hash, get_us, model_moments, recover

MOMENTS = DATA / "iv_equation_moments.json"
CRIT = norm.ppf(.975)


def derive(path):
    """Compute and validate moments against row-level statsmodels and binary mean differences."""
    cn = pd.read_csv(DATA/"index_daily.csv",dtype={"code":str},parse_dates=["date"])
    price = cn.pivot(index="date", columns="code", values="close").sort_index()
    volume = cn.pivot(index="date", columns="code", values="volume").sort_index()
    us, src_sha = get_us(path,False)
    aligned = align(price.index,us)
    aligned["us_down"] = aligned.us_known.lt(0).astype(float)
    aligned["log_volume_ratio"] = 100 * np.log(volume["399006"]/volume["000300"])
    aligned["y"] = 100 * np.log(price["399006"]/price["000300"]).diff()
    models, balances = [], []
    for event, _, _ in EVENTS:
        center = aligned.index.get_loc(event)
        days = aligned.iloc[center-120:center+20].copy()
        k = np.arange(-120,20)
        days["x"] = days.log_volume_ratio - days.loc[(k>=-60)&(k<=-21),"log_volume_ratio"].mean()
        days["post"] = (k>=0).astype(float)
        days["sum_xy"] = days.x + days.y
        # Both measures were fixed at the preceding observed Chinese close.
        # Lag over the trading calendar before selecting the event window.
        days["lag_return_gap"] = days.y.shift(1)
        days["lag_volume_gap"] = days.x.shift(1)
        local = days.iloc[-40:]
        for outcome in ("lag_return_gap","lag_volume_gap"):
            grouped = local.groupby("us_down")[outcome].mean()
            balance = model_moments(local,outcome,["us_down"],event=event)
            np.testing.assert_allclose(recover(balance)[0][1],
                grouped.loc[1.]-grouped.loc[0.],atol=1e-10)
            balances.append(balance)
        for window, d in (("local_40",days.iloc[-40:]),("pre_100",days.iloc[:100])):
            options=["us_down","us_known"] if window=="pre_100" else ["us_down","us_known","post"]
            for instr in options:
                specs = [(instr,)]
                if instr!="post" and window=="local_40":
                    specs.append((instr,"post"))
                for predictors in specs:
                    spec = "adjust_post" if len(predictors)>1 else "unadjusted"
                    ys=[("first_stage","x"),("reduced_form","y")]
                    # Var(phi+rho) recovers the joint HAC covariance for the binary weak-IV diagnostic.
                    if instr=="us_down" and window=="local_40" and spec=="unadjusted":
                        ys.append(("covariance_sum","sum_xy"))
                    main_binary = {}
                    for stage,y in ys:
                        m = model_moments(d,y,list(predictors), event=event,instrument=instr,window=window,
                                         spec=spec,stage=stage)
                        if len(predictors)==1 and instr in ("us_down","post"):
                            means = d.groupby(instr)[y].mean()
                            np.testing.assert_allclose(recover(m)[0][1],means.loc[1]-means.loc[0],atol=1e-10)
                        models.append(m)
                        if len(ys)==3:
                            beta,cov,_=recover(m)
                            main_binary[stage]=(beta[1],cov[1,1])
                    if main_binary:
                        pi,vpi=main_binary["first_stage"]
                        rho,vrho=main_binary["reduced_form"]
                        cov_xy=(main_binary["covariance_sum"][1]-vpi-vrho)/2
                        # Confirm both the contrast and its joint covariance by a separate row-level regression.
                        for theta in (-1.,0.,.25,1.):
                            check=d.assign(contrast=d.y-theta*d.x)
                            probe=model_moments(check,"contrast",[instr])
                            b,cov,_=recover(probe)
                            np.testing.assert_allclose(b[1],rho-theta*pi,atol=1e-10)
                            np.testing.assert_allclose(cov[1,1],vrho-2*theta*cov_xy+theta**2*vpi,atol=1e-8)
    return dict(schema=2,cn_sha=domestic_hash(),us_sha=src_sha,hac_lag=HAC_LAG,
                models=models,balance_models=balances)


def ar_set(pi,rho,vpi,vrho,cov):
    """Invert the HAC test for the Z coefficient in Y-theta*X, conditional on validity."""
    a = pi*pi - CRIT**2*vpi
    b = -2*pi*rho + 2*CRIT**2*cov
    c = rho*rho - CRIT**2*vrho
    roots = np.roots([a,b,c])
    if np.any(abs(roots.imag)>1e-8):
        return dict(shape="all_real" if a<0 else "empty",root1=None,root2=None)
    roots.sort()
    return dict(shape="outside_interval" if a<0 else "closed_interval",
                root1=float(roots[0].real), root2=float(roots[1].real))


def replay(bundle):
    if bundle["schema"]!=2 or bundle["hac_lag"]!=HAC_LAG or bundle["cn_sha"]!=domestic_hash():
        raise ValueError("Different domestic input or moment format.")
    rows, joint = [], {}
    for m in bundle["models"]:
        beta,cov,r2 = recover(m)
        b = float(beta[1]); v = float(cov[1,1]); se=np.sqrt(v)
        if m["instrument"]=="us_down" and m["window"]=="local_40" and m["spec"]=="unadjusted":
            joint.setdefault(m["event"],{})[m["stage"]]=(b,v)
        if m["stage"]=="covariance_sum": continue
        fields={key:m[key] for key in ("event","instrument","window","spec","stage","n","start","end")}
        ones=round(m["gram"][0][1]) if m["instrument"] in ("post","us_down") else None
        rows.append(dict(**fields,n_zero=m["n"]-ones if ones is not None else None,n_one=ones,coef=b,
                         se=se,ci_lo=b-CRIT*se,ci_hi=b+CRIT*se,p=2*norm.sf(abs(b/se)),wald=b*b/v,r2=r2))
    result=pd.DataFrame(rows)
    ar=[]
    for ev,m in joint.items():
        pi,vpi=m["first_stage"];rho,vrho=m["reduced_form"]
        cov=(m["covariance_sum"][1]-vpi-vrho)/2
        ar.append(dict(event=ev,var_pi=vpi,var_rho=vrho,cov_pi_rho=cov,
                       **ar_set(pi,rho,vpi,vrho,cov)))
    if len(result)!=42 or len(ar)!=3:raise ValueError("Incomplete IV equation grid.")
    OUT.mkdir(exist_ok=True,parents=True)
    result.to_csv(OUT/"iv_equations.csv",index=False)
    pd.DataFrame(ar).to_csv(OUT/"iv_weak_robust.csv",index=False)
    balances=[]
    for m in bundle["balance_models"]:
        beta,cov,_=recover(m)
        se=float(np.sqrt(cov[1,1])); effect=float(beta[1])
        ones=round(m["gram"][0][1])
        balances.append(dict(event=m["event"],outcome=m["outcome"],n=m["n"],
            start=m["start"],end=m["end"],n_zero=m["n"]-ones,n_one=ones,
            mean_zero=beta[0],mean_one=beta[0]+effect,coef=effect,se=se,
            ci_lo=effect-CRIT*se,ci_hi=effect+CRIT*se,p=2*norm.sf(abs(effect/se))))
    if len(balances)!=6: raise ValueError("Incomplete pre-open balance checks.")
    balance_df=pd.DataFrame(balances)
    balance_df["p_holm_six"]=multipletests(balance_df.p,method="holm")[1]
    balance_df.to_csv(OUT/"iv_balance.csv",index=False)
    return result,pd.DataFrame(ar)


def draw_channels():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch
    from figures import prepare
    prepare()
    fig,ax=plt.subplots(figsize=(8.6,3.05))
    fig.subplots_adjust(left=.03,bottom=.04,right=.97,top=.97)
    ax.set(xlim=(0,1),ylim=(0,1));ax.axis('off')
    teal="#146368";red="#9a3338";gray="#5a6368"
    labels=[(.12,.56,"Z  境外下跌日"),(.50,.56,"X  相对成交活跃度"),(.88,.56,"Y  相对日收益"),
            (.5,.13,"U  跨市场共同消息")]
    for x,y,txt in labels:
        ax.text(x,y,txt,ha="center",va="center",fontsize=13,
                bbox=dict(facecolor="white",edgecolor=teal if y>.2 else gray,
                          linewidth=1,boxstyle="round,pad=0.45"))
    def arrow(p,q,color,style="-",rad=0):
        ax.add_patch(FancyArrowPatch(p,q,arrowstyle="-|>", color=color,mutation_scale=13,lw=1.35,
                     linestyle=style,connectionstyle=f"arc3,rad={rad}",shrinkA=0,shrinkB=0))
    arrow((.22,.56),(.365,.56),teal);arrow((.635,.56),(.79,.56),teal)
    ax.text(.292,.62,"第一阶段 φ",ha="center",color=teal,fontsize=10)
    ax.text(.715,.62,"待识别 λ",ha="center",color=teal,fontsize=10)
    arrow((.12,.66),(.88,.66),red,"--",-.18)
    ax.text(.50,.94,"风险溢价和隔夜价格发现可能绕过成交量",ha="center",color=red,fontsize=11)
    arrow((.386,.15),(.128,.46),gray,":");arrow((.614,.15),(.87,.46),gray,":");arrow((.5,.245),(.5,.46),gray,":")
    path=ROOT/"results"/"figures";path.mkdir(parents=True,exist_ok=True)
    for ext in ("pdf","png"):
        fig.savefig(path/f"iv_channels.{ext}",dpi=180,facecolor="white",bbox_inches="tight",pad_inches=.08)
    plt.close(fig)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--us-csv",type=Path,help="Regenerate sufficient moments from a local FRED SP500 snapshot.")
    args=p.parse_args()
    if args.us_csv:
        bundle=derive(args.us_csv)
        MOMENTS.write_text(json.dumps(bundle,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
    else:
        bundle=json.loads(MOMENTS.read_text(encoding="utf-8"))
    result,ar=replay(bundle)
    draw_channels()
    print(result.query("window=='local_40' and spec=='unadjusted'")[["event","instrument","stage","coef","se","ci_lo","ci_hi","p","wald"]].round(4).to_string(index=False))
    print(ar.round(4).to_string(index=False))
