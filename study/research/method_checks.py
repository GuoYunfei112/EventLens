"""Sensitivity of the three CSI 300 calendar discontinuities; no network use."""
from pathlib import Path
import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.sandwich_covariance import S_hac_simple
from estimate import EVENTS, CTRL, OUTCOMES, read_data, DATA, inference

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "method_checks"


def fit_at(frame, yname, anchor, center=0, h=15, lag=3, degree=1, omit=()):
    """Local WLS; preserve exchange-session lag distances when the donut removes days."""
    loc = anchor + center
    k = np.arange(-h,h)
    sample = frame.iloc[loc-h:loc+h]
    if len(sample) != len(k):
        raise ValueError("Insufficient data for requested local window")
    keep = ~np.isin(k,omit)
    x = k[keep] + .5
    D = (x>0).astype(float)
    cols = [np.ones(len(x)),D,x,D*x]
    if degree==2:
        cols.extend([x*x,D*x*x])
    X = np.column_stack(cols)
    w = 1-np.abs(x)/h
    y = sample.loc[keep,yname].to_numpy()
    b = np.linalg.lstsq(np.sqrt(w)[:,None]*X,np.sqrt(w)*y,rcond=None)[0]
    bread = np.linalg.inv(X.T @ (w[:,None]*X))
    n,p = X.shape
    score = np.zeros((2*h,p))
    score[keep] = (w*(y-X@b))[:,None]*X
    meat = score.T@score
    for j in range(1,lag+1):
        cross = score[j:].T@score[:-j]
        meat += (1-j/(lag+1))*(cross+cross.T)
    cov = bread @ meat @ bread.T * n/(n-p)
    np.testing.assert_allclose(b,sm.WLS(y,X,weights=w).fit().params,atol=1e-9)
    np.testing.assert_allclose(meat,S_hac_simple(score,nlags=lag),atol=1e-6)
    return dict(center_k=center,cutoff_date=str(frame.iloc[loc].date.date()),h=h,lag=lag,degree=degree,
                start_date=str(sample.date.iloc[0].date()),end_date=str(sample.date.iloc[-1].date()),
                n=n, left=b[0], right=b[0]+b[1],**inference(b[1],cov[1,1]))


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    data = read_data(DATA)
    frame = data[data.code==CTRL].reset_index(drop=True).copy()
    frame["calendar_gap"] = frame.date.diff().dt.days
    calendar = pd.DatetimeIndex(frame.date)
    rows, placebos, summaries, calendar_checks = [], [], [], []
    specs = {"main":{}, "band10":{"h":10}, "band20":{"h":20}, "lag1":{"lag":1}, "lag5":{"lag":5},
             "omit_event":{"omit":(0,)}, "donut":{"omit":(-1,0)}, "quadratic":{"degree":2}}
    primary = pd.read_csv(ROOT/"results/rdit.csv",dtype={"series":str})
    for event in EVENTS:
        anchor=calendar.get_loc(pd.Timestamp(event))
        base=np.exp(np.log(frame.volume.iloc[anchor-60:anchor-20]).mean())
        frame["log_volume"]=100*np.log(frame.volume/base)
        calendar_checks.append(dict(event=event,day0_calendar_days=int(frame.calendar_gap.iloc[anchor]),
                **fit_at(frame,"calendar_gap",anchor)))
        for outcome in OUTCOMES:
            actual=fit_at(frame,outcome,anchor)
            ref=primary[(primary.event==event)&(primary.series==CTRL)&(primary.outcome==outcome)&(primary.bandwidth==15)].iloc[0]
            for field in ("coef","se","p"):
                np.testing.assert_allclose(actual[field], ref[field],rtol=1e-8,atol=1e-8)
            for spec, opts in specs.items():
                rows.append(dict(event=event,outcome=outcome,spec=spec,**fit_at(frame,outcome,anchor,**opts)))
            local=[]
            for k in range(-140,-49,5):
                # Rebase volume to what was observable before each artificial cutoff.
                if outcome=="log_volume":
                    v=np.log(frame.volume.iloc[anchor+k-60:anchor+k-20]).mean()
                    frame["log_volume"]=100*(np.log(frame.volume)-v)
                local.append(dict(event=event,outcome=outcome,spec="pseudo",**fit_at(frame,outcome,anchor,center=k)))
            placebos.extend(local)
            pseudo=pd.DataFrame(local)
            summaries.append(dict(event=event,outcome=outcome,n_pseudo=len(local),
                n_abs_ge=int((pseudo.coef.abs()>=abs(actual["coef"])).sum()),main_abs=abs(actual["coef"]),
                abs_q95=pseudo.coef.abs().quantile(.95),raw_significant=int((pseudo.p<.05).sum())))
            frame["log_volume"]=100*np.log(frame.volume/base)
    for name,rs in (("rdit_checks",rows),("rdit_placebos",placebos),
                    ("rdit_placebo_summary",summaries),("rdit_calendar",calendar_checks)):
        pd.DataFrame(rs).to_csv(OUT/(name+".csv"),index=False)


if __name__=="__main__":
    run()