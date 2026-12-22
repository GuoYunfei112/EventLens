"""Local historical index data, database construction and trading-day alignment."""
from pathlib import Path
from contextlib import contextmanager
import tempfile
import os
import duckdb
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATES = {"2020-02-03":"疫情后春节复市", "2022-03-16":"金融委专题会议", "2024-09-24":"金融支持政策发布会"}
NAMES = {"399006":"创业板指","000300":"沪深300","000905":"中证500","000001":"上证综指","000012":"上证国债指数"}
PAIRS = {"growth":("399006","000300"), "size":("000905","000300"), "broad":("399006","000001")}
SELECTIONS = {"return":"日对数收益", "volume":"标准化对数成交量"}


def validate(event, result, pair, post, bandwidth):
    """Validate a supported market, event and integer trading-day window."""
    if event not in DATES: raise ValueError("请选择三次事件之一。")
    if result not in SELECTIONS or pair not in PAIRS: raise ValueError("结果变量或指数组合无效。")
    if type(post) is not int or post not in (5,10): raise ValueError("DID 事后窗口可选 5 或 10 个交易日。")
    if type(bandwidth) is not int or bandwidth not in (10,15,20): raise ValueError("局部半带宽可选 10、15 或 20。")


def load_snapshot(root):
    """Read two independent public data types: daily OHLCV and dated news records."""
    prices=pd.read_csv(root/"data/index_daily.csv",dtype={"code":str})
    calendar=pd.read_csv(root/"data/system_events.csv",dtype=str)
    return prices,calendar


def normalize(prices):
    """Deduplicate exact copies, reject conflicting financial records and invalid quotations."""
    d=prices[["date","code","name","close","volume"]].drop_duplicates().copy()
    if d.empty or d.duplicated(["date","code"]).any():
        raise ValueError("行情为空或同一指数日期存在冲突。")
    d["date"]=pd.to_datetime(d.date,errors="raise")
    d["close"]=pd.to_numeric(d.close,errors="raise")
    d["volume"]=pd.to_numeric(d.volume,errors="raise")
    if d[["date","code","close","volume"]].isna().any().any() or not np.isfinite(d[["close","volume"]]).all().all():
        raise ValueError("行情含缺失或无限值。")
    if (d.close<=0).any() or (d.volume<0).any(): raise ValueError("价格或成交量越界。")
    return d


def build_tables(con,prices,events,source):
    """Commit all three tables together including unique keys and source state."""
    d=normalize(prices)  # noqa: F841 - DuckDB resolves the local name in SELECT * FROM d below.
    e=events.drop_duplicates()
    if e.event.duplicated().any() or set(e.event)!=set(DATES): raise ValueError("政策日历不完整或日期冲突。")
    con.begin()
    try:
        con.execute("create or replace table daily_index as select * from d")
        con.execute("create unique index idx_day on daily_index(code,date)")
        con.execute("create or replace table event_calendar as select * from e")
        con.execute("create or replace table provenance as select ? as source",[source])
        con.commit()
    except Exception:
        con.rollback()
        raise


def rebuild(root=ROOT):
    """Build an entire replacement file next to the destination, then replace atomically."""
    prices,events=load_snapshot(root)
    with tempfile.TemporaryDirectory(dir=root) as td:
        tmp=Path(td)/"research.duckdb"
        with duckdb.connect(str(tmp)) as con: build_tables(con,prices,events,"期中真实行情缓存")
        os.replace(tmp,root/"group_finance.duckdb")


def fixture():
    """An explicitly simulated in-memory demo, used only if historical files are absent."""
    rng=np.random.default_rng(613)
    dates=pd.bdate_range("2019-01-01","2025-01-01")
    series=[]
    for code,name in NAMES.items():
        p=100*np.exp(np.cumsum(rng.normal(0,.008,len(dates))))
        series.append(pd.DataFrame(dict(code=code,name=name,date=dates,close=p,
            volume=rng.integers(50000,100000,len(dates)))))
    return pd.concat(series),pd.DataFrame({"event":list(DATES),"name":list(DATES.values()),"source":"模拟事件日历"})


@contextmanager
def open_db(root=ROOT):
    """Prefer DuckDB; use a local CSV or an isolated simulated fixture without a network."""
    db=root/"group_finance.duckdb"
    if db.is_file():
        with duckdb.connect(str(db),read_only=True) as con: yield con
    else:
        with duckdb.connect() as con:
            if (root/"data/index_daily.csv").is_file() and (root/"data/system_events.csv").is_file():
                build_tables(con,*load_snapshot(root),"期中真实行情缓存")
            else:
                build_tables(con,*fixture(),"模拟流程验证")
            yield con


def event_frame(con,event,codes):
    """Align close and volume in SQL; use actual trading days and a frozen pre-event base."""
    source=con.execute("select source from provenance").fetchone()[0]
    name,news=con.execute("select name,source from event_calendar where event=?",[event]).fetchone()
    q=con.execute("select date,code,close,volume from daily_index where code in (?,?) order by date,code",codes).df()
    if q.empty: raise ValueError("所选指数没有可用行情。")
    z=q.pivot(index="date",columns="code",values=["close","volume"]).sort_index()
    if z.isna().any().any(): raise ValueError("两条指数的交易日无法完整对齐。")
    anchor=pd.Timestamp(event)
    if anchor not in z.index: raise ValueError("样本未覆盖事件交易日。")
    i=z.index.get_loc(anchor)
    if i<61 or i+20>len(z): raise ValueError("事件前后交易日不足。")
    p=z.close; v=z.volume
    base=np.log(v.iloc[i-60:i-20].where(v.iloc[i-60:i-20]>0)).mean()
    if (v.iloc[i-60:i+20]<=0).any().any(): raise ValueError("成交量标准化要求观测为正。")
    result=pd.DataFrame(index=z.index)
    result["t"]=np.arange(len(z))-i
    for label,code in zip(("treated","control"),codes):
        result[label+"_return"]=100*np.log(p[code]/p[code].shift(1))
        result[label+"_volume"]=100*(np.log(v[code])-base[code])
    result=result.loc[result.t.between(-60,19)].copy()
    return result,dict(source=source,event_name=name,news_source=news,
        rows=len(q),calibration_start=str(z.index[i-60].date()),calibration_end=str(z.index[i-21].date()))
