"""Shared CLI, Notebook and Dash research workflow."""
import argparse
from agents import data_agent as data
from agents.analysis_agents import baseline,did,rdit
from agents.report_agent import render

def run(query="比较事件前后收益与成交量",event="2024-09-24",outcome="return",pair="growth",
        post=5,bandwidth=15,llm=False,root=data.ROOT):
    state=dict(query=query,topic="E",analysis={},report="",log=[])
    log=state["log"]
    try:
        if not isinstance(query,str) or not query.strip(): raise ValueError("请输入研究问题。")
        if not any(w in query for w in ("事件","复市","金融委","政策","收益","成交量","断点","DID")):
            raise ValueError("本工作流支持 E 方向的三次市场事件，请选择收益或成交量研究。")
        data.validate(event,outcome,pair,post,bandwidth)
        params=dict(event=event,outcome=outcome,pair=pair,post=post,bandwidth=bandwidth)
        codes=data.PAIRS[pair];log.append("已解析事件与估计规格")
        with data.open_db(root) as con:
            frame,info=data.event_frame(con,event,codes)
        z=frame[frame.t.between(-20,post-1)]
        info.update(start=str(z.index[0].date()),end=str(z.index[-1].date()))
        log.append("已对齐交易日和事前量基准 · "+info["source"])
        results={a["agent"]:a for a in (baseline(frame,codes,params),did(frame,codes,params),rdit(frame,codes,params))}
        log.append("已完成市场基线、相对DID与局部时间断点")
        report,mode,status=render(results,params,info,codes,llm)
        log.extend([mode+" · "+status,"等待人工确认导出"])
        chart=frame[frame.t.between(-20,19)].reset_index()
        chart["date"]=chart.date.dt.strftime("%Y-%m-%d")
        state.update(analysis=results,report=report,params=params,mode=mode,status=status,
                     data_info=info,start=info["start"],end=info["end"],instruments=list(codes),path=chart.to_dict("records"))
    except Exception as exc:
        state["error"]=str(exc) if isinstance(exc,ValueError) else "计算失败，请核对行情文件和依赖（"+type(exc).__name__+"）。"
        log.append(state["error"])
    return state


def confirm(state):
    if not state.get("report") or "error" in state: raise ValueError("请先完成分析。")
    state["log"].append("已确认并导出")
    return state["report"]

if __name__=="__main__":
    parser=argparse.ArgumentParser(description="三次A股市场事件的相对量价反应")
    parser.add_argument("--event",default="2024-09-24");parser.add_argument("--outcome",default="return")
    parser.add_argument("--pair",default="growth");parser.add_argument("--post",type=int,default=5)
    parser.add_argument("--bandwidth",type=int,default=15);parser.add_argument("--llm",action="store_true")
    parser.add_argument("--confirm",action="store_true");parser.add_argument("--rebuild-db",action="store_true")
    opts=vars(parser.parse_args())
    if opts.pop("rebuild_db"): data.rebuild()
    approved=opts.pop("confirm")
    state=run(**opts)
    if "error" in state: parser.exit(1,state["error"]+"\n")
    print(confirm(state) if approved else state["report"]+"\n\n本次尚未确认。")