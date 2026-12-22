"""Time-aligned, pre-open U.S. market reference and rejected candidate IVs."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import statsmodels.api as sm
from scipy.stats import norm

from prepare_data import DATA, ROOT, EVENTS

URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500&cosd=2018-05-01&coed=2025-01-31"
CACHE = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".cache") / "FinanceCourseMarketCache" / "SP500_20180501_20250131.csv"
OUT = ROOT / "results" / "context"
HAC_LAG = 3
MOMENTS = DATA / "context_moments.json"


def domestic_hash():
    raw = (DATA/"index_daily.csv").read_bytes().replace(b"\r\n",b"\n")
    return sha256(raw).hexdigest()


def get_us(path, refresh):
    if refresh:
        response = requests.get(URL, timeout=(8, 30))
        response.raise_for_status()
        raw = response.content
    else:
        raw = path.read_bytes()
    frame = pd.read_csv(BytesIO(raw), parse_dates=["observation_date"]).dropna(subset=["SP500"])
    us = frame.rename(columns={"observation_date":"us_date", "SP500":"us_close"}).reset_index(drop=True)
    if us.us_date.duplicated().any() or not us.us_date.is_monotonic_increasing or not us.us_close.gt(0).all():
        raise ValueError("Non-unique or invalid foreign closing price")
    if refresh:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    us["us_row"] = np.arange(len(us))
    return us, sha256(raw).hexdigest()


def align(cn_dates, us):
    cn = pd.DataFrame({"date":cn_dates})
    # Every US cash session closes after the Chinese close of its US-local date,
    # including half-days. Strictly earlier US-local dates are available at 09:30 China.
    cn = cn[cn.date.between(us.us_date.min(), us.us_date.max())]
    out = pd.merge_asof(cn, us, left_on="date",right_on="us_date",allow_exact_matches=False)
    out["previous_us_date"] = out.us_date.shift()
    out["us_sessions"] = out.us_row.diff()
    out["us_known"] = 100 * np.log(out.us_close / out.us_close.shift())
    # A U.S. holiday supplies no new closing observation to the next Chinese open.
    if not out.loc[out.us_sessions.eq(0), "us_known"].eq(0).all():
        raise ValueError("Repeated foreign quote was counted as a fresh return")
    if not out.us_date.dropna().lt(out.loc[out.us_date.notna(),"date"]).all():
        raise ValueError("Foreign look-ahead")
    return out.set_index("date")


def model_moments(frame, outcome, predictors, **labels):
    """Aggregate the HAC score polynomial before evaluating it at any coefficients."""
    x = sm.add_constant(frame[predictors], has_constant="add").to_numpy(dtype=float)
    y = frame[outcome].to_numpy(dtype=float)
    n, k = x.shape
    # x_i,t times (y_t, -x_1,t, ..., -x_k,t) for each regressor i.
    terms = (x[:,:,None] * np.column_stack((y,-x))[:,None,:]).reshape(n,k*(k+1))
    weighted = terms.T @ terms
    for h in range(1,HAC_LAG+1):
        lagged = terms[h:].T @ terms[:-h]
        weighted += (1-h/(HAC_LAG+1)) * (lagged + lagged.T)
    out = dict(**labels,outcome=outcome, predictors=predictors, n=n,
               start=frame.index[0].date().isoformat(), end=frame.index[-1].date().isoformat(),
               gram=(x.T@x).tolist(), xy=(x.T@y).tolist(), yy=float(y@y),
               hac_polynomial=weighted.tolist())
    # A fresh source run compares the aggregate replay against statsmodels on actual days.
    direct = sm.OLS(y,x).fit(cov_type="HAC",cov_kwds={"maxlags":HAC_LAG,"use_correction":True})
    coef, cov, _ = recover(out)
    np.testing.assert_allclose(coef, direct.params, atol=1e-9, rtol=1e-9)
    np.testing.assert_allclose(cov, direct.cov_params(), atol=1e-8, rtol=1e-9)
    return out


def recover(model):
    gram, xy = np.asarray(model["gram"]), np.asarray(model["xy"])
    n, k = model["n"], len(xy)
    if not np.isclose(gram[0,0],n) or np.linalg.matrix_rank(gram) < k or n <= k:
        raise ValueError("Invalid aggregate regression design")
    inverse = np.linalg.inv(gram)
    coef = np.linalg.solve(gram, xy)
    transform = np.kron(np.eye(k), np.r_[1.,coef][:,None])
    meat = transform.T @ np.asarray(model["hac_polynomial"]) @ transform
    cov = (n/(n-k)) * inverse @ meat @ inverse
    if (np.diag(cov) <= 0).any():
        raise ValueError("Nonpositive HAC variance")
    centered_yy = model["yy"] - xy[0]**2/n
    if centered_yy <= 0:
        raise ValueError("Zero outcome variance")
    r2 = 1 - (model["yy"]-xy@coef)/centered_yy
    return coef, (cov+cov.T)/2, r2


def derive(path, refresh):
    local = pd.read_csv(DATA / "index_daily.csv", dtype={"code":str}, parse_dates=["date"])
    px = local.pivot(index="date",columns="code",values="close")
    vol = local.pivot(index="date",columns="code",values="volume")
    stock_returns = 100 * np.log(px).diff()
    us, source_hash = get_us(path, refresh)
    sample = align(px.index, us)
    sample["us_down"] = sample.us_known.lt(0).astype(float)
    sample["cn_return_gap"] = stock_returns["399006"] - stock_returns["000300"]
    sample["cn_log_volume_ratio"] = 100 * np.log(vol["399006"] / vol["000300"])
    info, models = [], []
    for date, label, _ in EVENTS:
        center = sample.index.get_loc(pd.Timestamp(date))
        days = sample.iloc[center-120:center+20].copy()
        days["k"] = np.arange(-120,20)
        days["post"] = days.k.ge(0).astype(float)
        days["volume_activity_gap"] = days.cn_log_volume_ratio - days.loc[
            days.k.between(-60,-21),"cn_log_volume_ratio"].mean()
        event = days.loc[date]
        previous = px.index[px.index.get_loc(pd.Timestamp(date))-1]
        info.append(dict(event=date,name=label,previous_china_close=str(previous.date()),
            previous_us_close=str(event.previous_us_date.date()),last_known_us_close=str(event.us_date.date()),
            new_us_sessions=int(event.us_sessions),known_sp500_log_pct=event.us_known,
            cn300_log_pct=stock_returns.loc[date,"000300"],chinext_log_pct=stock_returns.loc[date,"399006"],
            bond_log_pct=stock_returns.loc[date,"000012"],us_source_sha256=source_hash))
        for window, local_days in (("pre_100",days[days.k.between(-120,-21)]),
                                   ("local_40",days[days.k.between(-20,19)])):
            zs = ["us_known","us_down"] if window == "pre_100" else ["us_known","us_down","post"]
            for z in zs:
                models.append(model_moments(local_days,"volume_activity_gap",[z],
                    role="first_stage",event=date,window=window,
                    no_fresh_us_close=int(local_days.us_sessions.eq(0).sum())))
        # Match main study's [-20,-1] and [0,+4] windows; this is a sensitivity
        # regression for market co-movement. It is not a second-stage IV regression.
        local_days = days[days.k.between(-20,4)]
        for outcome in ("cn_return_gap","volume_activity_gap"):
            for predictors in (["post"],["post","us_known"]):
                models.append(model_moments(local_days,outcome,predictors,
                    role="sensitivity",event=date,window="main_25"))
    return dict(schema=2,hac_lag=HAC_LAG,event_context=info,models=models,
                domestic_sha256=domestic_hash())


def replay(bundle):
    if bundle["schema"] != 2 or bundle["hac_lag"] != HAC_LAG or len(bundle["models"]) != 27:
        raise ValueError("Unknown or incomplete sufficient-moment file")
    if bundle["domestic_sha256"] != domestic_hash():
        raise ValueError("Domestic panel differs from the one used to derive the moments")
    first, partial = [], {}
    critical = norm.ppf(.975)
    for model in bundle["models"]:
        b, cov, r2 = recover(model)
        se = np.sqrt(np.diag(cov))
        if model["role"] == "first_stage":
            n = model["n"]
            gram, xy = np.array(model["gram"]), np.array(model["xy"])
            sxy = xy[1] - gram[0,1]*xy[0]/n
            sxx = gram[1,1] - gram[0,1]**2/n
            syy = model["yy"] - xy[0]**2/n
            z = model["predictors"][0]
            binary = z in ("post","us_down")
            first.append(dict(event=model["event"],window=model["window"],n=n,
                start=model["start"],end=model["end"],instrument=z,
                n_zero=int(n-gram[0,1]) if binary else None,
                n_one=int(gram[0,1]) if binary else None,
                no_fresh_us_close=model["no_fresh_us_close"],
                hac_lag=HAC_LAG,coef=b[1],se=se[1],lo=b[1]-critical*se[1],hi=b[1]+critical*se[1],
                wald_1df=(b[1]/se[1])**2,p=2*norm.sf(abs(b[1]/se[1])),r_squared=r2,
                correlation=sxy/np.sqrt(sxx*syy)))
        else:
            key=(model["event"],model["outcome"])
            row=partial.setdefault(key,dict(event=key[0],outcome=key[1],n=model["n"]))
            if model["predictors"] == ["post"]:
                row.update(delta_base=b[1])
            else:
                row.update(delta_with_us=b[1],ci_lo=b[1]-critical*se[1],ci_hi=b[1]+critical*se[1],
                           us_beta=b[2],us_se=se[2],us_p=2*norm.sf(abs(b[2]/se[2])))
    info=bundle["event_context"]
    OUT.mkdir(exist_ok=True, parents=True)
    pd.DataFrame(info).to_csv(OUT / "event_context.csv",index=False)
    pd.DataFrame(first).to_csv(OUT / "iv_first_stage.csv",index=False)
    pd.DataFrame(partial.values()).to_csv(OUT / "us_control_sensitivity.csv",index=False)
    return info,first


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    options=parser.add_mutually_exclusive_group()
    options.add_argument("--us-csv", type=Path, help="Rebuild moments using an existing local FRED source file.")
    options.add_argument("--refresh",action="store_true",help="Refetch source from FRED and regenerate moments.")
    args=parser.parse_args()
    if args.refresh or args.us_csv:
        bundle=derive(args.us_csv or CACHE,args.refresh)
        MOMENTS.write_text(json.dumps(bundle,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n",
                           encoding="utf-8")
    else:
        bundle=json.loads(MOMENTS.read_text(encoding="utf-8"))
    info,first=replay(bundle)
    print(pd.DataFrame(info).drop(columns="us_source_sha256").to_string(index=False))
    print(pd.DataFrame(first).query("window=='local_40'")[
        ["event","instrument","coef","se","wald_1df","r_squared"]].to_string(index=False))
