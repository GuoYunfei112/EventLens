"""Three A-share events: relative daily responses, local time discontinuities and falsification.

Run offline from any working directory: python research/estimate.py
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from scipy.stats import chi2, norm
import statsmodels.api as sm
from statsmodels.stats.multitest import multipletests

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "index_daily.csv"
OUT = ROOT / "results"
EVENTS = {"2020-02-03":"春节后复市", "2022-03-16":"金融委专题会议", "2024-09-24":"金融政策发布会"}
TREAT, CTRL = "399006", "000300"
CODES = (TREAT, CTRL, "000905", "000001")
OUTCOMES = ("log_return", "log_volume")
LAG = 3


def read_data(path):
    df = pd.read_csv(path, dtype={"code":str}, parse_dates=["date"])
    df["code"] = df.code.str.zfill(6)
    df = df[df.code.isin(CODES)].copy().sort_values(["code","date"])
    if set(df.code) != set(CODES) or df.duplicated(["code","date"]).any():
        raise ValueError("Four unique equity-index series are required.")
    if df[["close","volume"]].isna().any().any() or (df[["close","volume"]] <= 0).any().any():
        raise ValueError("Price and volume must be observed and positive.")
    calendars = [tuple(x.date) for _, x in df.groupby("code")]
    if any(x != calendars[0] for x in calendars):
        raise ValueError("Unaligned exchange calendars; inspect the source before estimation.")
    df["log_return"] = 100 * np.log(df.close / df.groupby("code").close.shift())
    df["abs_log_return"] = df.log_return.abs()
    return df


def hac_fit(y, X, lag=LAG, weights=None):
    """WLS point estimate and Bartlett HAC on w_t x_t residual_t with n/(n-k)."""
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    n, k = X.shape
    w = np.ones(n) if weights is None else np.asarray(weights, float)
    if n <= k or np.linalg.matrix_rank(X) != k or not np.all(w > 0):
        raise ValueError("Insufficient observations, singular model or nonpositive weights.")
    bread = np.linalg.inv(X.T @ (w[:,None] * X))
    b = bread @ (X.T @ (w*y))
    score = X * (w * (y-X@b))[:,None]
    meat = score.T @ score
    for h in range(1, min(lag,n-1)+1):
        cross = score[h:].T @ score[:-h]
        meat += (1-h/(lag+1))*(cross+cross.T)
    vc = bread @ meat @ bread.T * n/(n-k)
    vc = (vc+vc.T)/2
    # Independent implementation checks both weighted and unweighted fits.
    check = sm.WLS(y, X, weights=w).fit(cov_type="HAC",
           cov_kwds={"maxlags":lag,"use_correction":True})
    np.testing.assert_allclose(b, check.params, atol=3e-8, rtol=1e-9)
    np.testing.assert_allclose(vc, check.cov_params(), atol=3e-8, rtol=1e-8)
    return b, vc


def inference(coef, variance):
    se = np.sqrt(max(variance,0.))
    if se <= 0:
        raise ValueError("Degenerate estimated sampling variance.")
    return dict(coef=coef, se=se, ci_lo=coef-1.96*se, ci_hi=coef+1.96*se,
                p=2*norm.sf(abs(coef/se)))


def align_event(data, calendar, day):
    i = calendar.get_loc(pd.Timestamp(day))
    if i < 180 or i+20 >= len(calendar):
        raise ValueError(f"Insufficient history or follow-up for {day}.")
    k = pd.Series(np.arange(len(calendar))-i,index=calendar)
    panel = data[data.date.between(calendar[i-180], calendar[i+20])].copy()
    panel["k"] = panel.date.map(k)
    base = panel[panel.k.between(-60,-21)].groupby("code").volume
    if not (base.size() == 40).all():
        raise ValueError("Incomplete 40-day volume reference period.")
    geom = np.exp(base.apply(lambda v: np.log(v).mean()))
    panel["volume_reference"] = panel.code.map(geom)
    panel["log_volume"] = 100*np.log(panel.volume/panel.volume_reference)
    panel["event"] = day
    return panel


def compact_path(panel, outcome, a=TREAT, b=CTRL):
    wide = panel.pivot(index="k", columns="code", values=outcome)
    g = pd.DataFrame({"treated":wide[a], "control":wide[b]})
    g["gap"] = g.treated - g.control
    return g


def did(path, pre=20, post=5, center=0, lag=LAG, omit=()):
    s = path.loc[center-pre:center+post-1]
    if len(s) != pre+post or s.isna().any().any():
        raise ValueError("Incomplete DID window.")
    s = s.drop(index=list(omit))
    group = (s.index.to_numpy() >= center).astype(float)
    b, v = hac_fit(s.gap, np.c_[np.ones(len(s)),group], lag)
    cells = s.groupby(group)[["treated","control"]].mean()
    cf = dict(treated_pre=cells.treated[0],treated_post=cells.treated[1],
              control_pre=cells.control[0],control_post=cells.control[1])
    np.testing.assert_allclose((cf["treated_post"]-cf["treated_pre"])-
                               (cf["control_post"]-cf["control_pre"]),b[1],atol=1e-10)
    return dict(pre=pre, post=post, n_post=int(group.sum()), lag=lag, **cf, **inference(b[1],v[1,1]))


def discontinuity(s, h, lag=LAG):
    y = s.loc[-h:h-1]
    k = y.index.to_numpy()
    # The boundary is halfway between the two closest observed trading sessions.
    x = k + .5
    post = (k>=0).astype(float)
    weight = 1-np.abs(x)/h
    b, v = hac_fit(y, np.c_[np.ones(len(y)),post,x,post*x], lag, weight)
    return dict(bandwidth=h, n=len(y), lag=lag, pre_intercept=b[0],
                pre_slope=b[2], post_slope=b[2]+b[3], **inference(b[1],v[1,1]))


def pretrend(path, event, outcome):
    s = path.loc[-20:-1]
    week = s.index.to_numpy()//5
    X = np.c_[np.ones(len(s)), *[(week==j).astype(float) for j in (-4,-3,-2)]]
    b, cov = hac_fit(s.gap, X)
    w = b[1:] @ np.linalg.pinv(cov[1:,1:]) @ b[1:]
    df = np.linalg.matrix_rank(cov[1:,1:])
    return [dict(event=event,outcome=outcome,week=j,reference_week=-1,
                 joint_wald=w,joint_df=df,joint_p=chi2.sf(w,df),**inference(b[i],cov[i,i]))
            for i,j in enumerate((-4,-3,-2),1)]


def windows(panel):
    rows=[]
    for code, block in panel.groupby("code"):
        for lo, hi in [(-20,-1),(-5,-1),(0,0),(0,4),(0,9)]:
            p = block[block.k.between(lo,hi)].sort_values("date")
            cumulative = p.log_return.sum()
            volume_ratio = p.volume.sum()/(len(p)*p.volume_reference.iloc[0])
            rows.append(dict(event=p.event.iloc[0],series=code,start_k=lo,end_k=hi,
                             start_date=p.date.iloc[0],end_date=p.date.iloc[-1],n=len(p),
                             sum_log_return=cumulative,simple_return_pct=100*np.expm1(cumulative/100),
                             mean_log_volume=p.log_volume.mean(),sum_log_volume_point_days=p.log_volume.sum(),
                             volume_ratio=volume_ratio,sum_volume=p.volume.sum(),
                             reference_daily_volume=p.volume_reference.iloc[0]))
    return rows


def holm(p):
    p = np.asarray(p)
    order = np.argsort(p)
    corrected = np.empty(len(p))
    corrected[order] = np.minimum(1,np.maximum.accumulate(p[order]*np.arange(len(p),0,-1)))
    np.testing.assert_allclose(corrected,multipletests(p,method="holm")[1])
    return corrected


def build(data):
    calendar = pd.DatetimeIndex(sorted(data.date.unique()))
    main, robust, rds, leads, fake, short, panels, dynamic = [], [], [], [], [], [], [], []
    for event in EVENTS:
        panel = align_event(data, calendar, event)
        panels.append(panel[panel.k.between(-60,20)])
        short.extend(windows(panel))
        when = panel[["k","date"]].drop_duplicates().set_index("k").date
        for outcome in OUTCOMES:
            pair = compact_path(panel,outcome)
            main.append(dict(event=event,outcome=outcome,**did(pair)))
            leads.extend(pretrend(pair,event,outcome))
            # Unrestricted five-day, nonoverlapping bins versus the final pre-event week.
            for wk in range(-4,4):
                vals = pair.loc[wk*5:wk*5+4]
                dynamic.append(dict(event=event,outcome=outcome,week=wk,
                                    treated=vals.treated.mean(),control=vals.control.mean(),
                                    gap=vals.gap.mean(),vs_preweek=vals.gap.mean()-pair.loc[-5:-1].gap.mean()))
            for pre, post, lag in [(10,3,3),(20,10,3),(40,5,3),(20,5,1),(20,5,5)]:
                row = did(pair,pre,post,lag=lag)
                robust.append(dict(event=event,outcome=outcome,series=TREAT,control=CTRL,spec="window_or_lag",
                                   start_date=when[-pre],end_date=when[post-1],**row))
            robust.append(dict(event=event,outcome=outcome,series=TREAT,control=CTRL,spec="omit_event_day",
                               start_date=when[-20],end_date=when[4],**did(pair,omit=(0,))))
            if event=="2024-09-24":
                assert when[5] == pd.Timestamp("2024-10-08")
                robust.append(dict(event=event,outcome=outcome,series=TREAT,control=CTRL,
                                   spec="10d_omit_oct8_oct9",start_date=when[-20],
                                   end_date=when[9],**did(pair,post=10,omit=(5,6))))
            for a,b in [("000905",CTRL),(TREAT,"000001")]:
                robust.append(dict(event=event,outcome=outcome,series=a,control=b,spec="other_indices",
                                   start_date=when[-20],end_date=when[4],**did(compact_path(panel,outcome,a,b))))
            # Nineteen earlier pseudo-dates, all with a post-window prior to day -20.
            # Overlapping pseudo-windows are descriptive, not independent randomizations.
            for center in range(-120,-29,5):
                fake.append(dict(event=event,outcome=outcome,center=center,pseudo_date=when[center],
                                 **did(pair,center=center)))
        for outcome in (*OUTCOMES, "abs_log_return"):
            path = compact_path(panel,outcome)
            for series, values in [(CTRL,path.control),("399006-000300",path.gap)]:
                for h in (10,15,20):
                    rds.append(dict(event=event,outcome=outcome,series=series,**discontinuity(values,h)))
    main = pd.DataFrame(main)
    main["p_holm"] = holm(main.p)
    windows_df = pd.DataFrame(short)
    keys = ["event","start_k","end_k"]
    a = windows_df[windows_df.series==TREAT].set_index(keys)
    b = windows_df[windows_df.series==CTRL].set_index(keys)
    rel = pd.DataFrame({"start_date":a.start_date,"end_date":a.end_date,
                        "cum_log_return_gap":a.sum_log_return-b.sum_log_return,
                        "simple_return_difference_pp":a.simple_return_pct-b.simple_return_pct,
                        "relative_wealth_return_pct":100*np.expm1((a.sum_log_return-b.sum_log_return)/100),
                        "mean_log_volume_gap":a.mean_log_volume-b.mean_log_volume,
                        "sum_log_volume_gap_point_days":a.sum_log_volume_point_days-b.sum_log_volume_point_days})
    return dict(main=main,event_windows=windows_df,relative_windows=rel.reset_index(),rdit=pd.DataFrame(rds),
                sensitivity=pd.DataFrame(robust),pretrends=pd.DataFrame(leads),placebo=pd.DataFrame(fake),
                event_panel=pd.concat(panels).sort_values(["event","date","code"]),
                dynamic=pd.DataFrame(dynamic))


def run(path=DATA):
    data = read_data(path)
    datasets = build(data)
    OUT.mkdir(exist_ok=True,parents=True)
    for name, df in datasets.items():
        df.to_csv(OUT/(name+".csv"), index=False, date_format="%Y-%m-%d")
    meta = {"events":EVENTS, "primary_treated":TREAT, "primary_reference":CTRL,
            "hac_lag":LAG,"dates":int(data.date.nunique()),"data_rows_equity":len(data),
            "primary_tests":6,"holm_family":"three events x two outcomes",
            "verification":"All WLS/OLS coefficients and covariance matrices cross-checked against statsmodels. All four-cell DID identities and Holm adjustments checked.",
            "calendar":{}}
    for e,g in datasets["event_panel"].query("code == @CTRL").groupby("event"):
        dates = g.set_index("k").date
        meta["calendar"][e] = {str(k):dates[k].date().isoformat() for k in [-60,-21,-20,-1,0,4,9,19]}
    (OUT/"audit.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    from figures import draw
    draw(datasets, OUT/"figures")
    print(datasets["main"][["event","outcome","coef","ci_lo","ci_hi","p","p_holm"]].to_string(index=False))
    return datasets


if __name__ == "__main__":
    run()
