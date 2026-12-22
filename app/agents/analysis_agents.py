"""Market baseline, two-group DID and local time discontinuity on daily observations."""
import numpy as np
import statsmodels.api as sm
from scipy.stats import norm,chi2


def pack(name, frame, codes, params, metrics, conclusion, risks):
    return dict(agent=name,as_of=str(frame.index[-1].date()),universe=list(codes),params=params,
                metrics={k:float(v) for k,v in metrics.items()},conclusion=conclusion,risk=risks)


def baseline(frame,codes,params):
    """Two index portfolios: compounded close return, annualized volatility and drawdown."""
    z=frame[frame.t.between(-20,params["post"]-1)]
    m={}
    for side in ("treated","control"):
        ret=np.expm1(z[side+"_return"].to_numpy()/100)
        wealth=np.r_[1.,np.cumprod(1+ret)]
        m[side+"_return_pct"]=100*(wealth[-1]-1)
        m[side+"_ann_vol_pct"]=100*np.std(ret,ddof=1)*np.sqrt(252)
        m[side+"_drawdown_pct"]=100*np.min(wealth/np.maximum.accumulate(wealth)-1)
    return pack("baseline",z,codes,params,m,"同一事件窗内比较两个指数持有路径。",["年化波动来自较短窗口。"])


def did(frame,codes,params):
    """Equivalent daily spread regression; pre-event weekly leads have a separate joint test."""
    z=frame[frame.t.between(-20,params["post"]-1)].copy()
    key=params["outcome"]
    gap=z["treated_"+key]-z["control_"+key]
    post=(z.t>=0).astype(float)
    fit=sm.OLS(gap,np.column_stack([np.ones(len(z)),post])).fit(
        cov_type="HAC",cov_kwds={"maxlags":3,"use_correction":True},use_t=False)
    coef,se=fit.params.iloc[1],fit.bse.iloc[1]
    m=dict(coef=coef,se=se,ci_lo=coef-1.96*se,ci_hi=coef+1.96*se,p=2*norm.sf(abs(coef/se)))
    pre_z=z[z.t<0]
    weeks=pre_z.t.to_numpy()//5
    X=np.column_stack([np.ones(len(weeks))]+[(weeks==j).astype(float) for j in (-4,-3,-2)])
    pre_fit=sm.OLS(gap.loc[pre_z.index],X).fit(cov_type="HAC",cov_kwds={"maxlags":3,"use_correction":True})
    leads=pre_fit.params.to_numpy()[1:]
    v=pre_fit.cov_params().to_numpy()[1:,1:]
    m["pretrend_p"]=chi2.sf(leads@np.linalg.pinv(v)@leads,np.linalg.matrix_rank(v))
    for side in ("treated","control"):
        x=z[side+"_"+key]
        m[side+"_pre"]=x[post==0].mean()
        m[side+"_post"]=x[post==1].mean()
    return pack("did",z,codes,params,m,"事件前后两种指数风格的日均差发生变化。",
                ["两组都接收宏观信息。","对照只能消除两组共同承受且载荷相同的时间冲击。"])


def rdit(frame,codes,params):
    """A triangular, two-sided local linear time-discontinuity on the selected reference index."""
    h=params["bandwidth"]
    z=frame[frame.t.between(-h,h-1)]
    x=z.t.to_numpy()+.5
    post=(x>=0).astype(float)
    w=1-np.abs(x)/h
    fit=sm.WLS(z["control_"+params["outcome"]],np.c_[np.ones(len(x)),post,x,post*x],weights=w).fit(
        cov_type="HAC",cov_kwds={"maxlags":3,"use_correction":True},use_t=False)
    coef,se=fit.params.iloc[1],fit.bse.iloc[1]
    m=dict(coef=coef,se=se,ci_lo=coef-1.96*se,ci_hi=coef+1.96*se,p=2*norm.sf(abs(coef/se)),n=len(z))
    return pack("rdit",z,[codes[1]],params,m,"两侧局部趋势外推至交易时点分界处，系数为参考指数的局部跳跃。",
                ["其他同日消息和均值回归可产生跳跃。","带宽和交易日历决定估计对象。"])
