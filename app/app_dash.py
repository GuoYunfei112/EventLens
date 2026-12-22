"""Run python app_dash.py and visit http://127.0.0.1:8220."""
import os
import csv
import numpy as np
from dash import Dash,html,dcc,Input,Output,State,ctx,no_update
import plotly.graph_objects as go
from agents.data_agent import ROOT,DATES,SELECTIONS,NAMES
from workflow import run,confirm
from studio_api import register

PROJECT_TITLE = '极端事件对A股市场影响的因果性分析——以春节复市、金融委会议与“九二四”政策为例'
app=Dash(__name__,url_base_pathname="/classic/",title=PROJECT_TITLE,assets_folder=str(ROOT/"assets"))
def select(label,idx,pairs,value):
    return html.Label([html.Span(label),dcc.Dropdown(id=idx,options=[{"label":label,"value":v} for v,label in pairs],
                       value=value,clearable=False,searchable=False)])

analysis_view = [
    html.Div([html.Label([html.Span("研究问题"),dcc.Input(id="query",value="比较事件前后收益与成交量")]),
       select("事件日期","event",[(k,k+" "+v) for k,v in DATES.items()],"2024-09-24"),
       select("结果变量","outcome",SELECTIONS.items(),"return"),
       select("指数比较","pair",[("growth","创业板指 / 沪深300"),("size","中证500 / 沪深300"),("broad","创业板指 / 上证综指")],"growth"),
       select("DID事后窗","post",[(5,"5 日"),(10,"10 日")],5),
       select("断点半带宽","bw",[(n,str(n)+" 日") for n in (10,15,20)],15),
       select("报告方式","mode",[("local","离线模板"),("llm","Qwen 解读")],"local"),
       html.Button("运行分析",id="run",n_clicks=0)],className="controls"),
    dcc.Loading([html.Div(id="result"),dcc.Store(id="state")],type="dot"),
    html.Button("确认并下载",id="approve",className="approve"),html.Span(id="confirmed"),dcc.Download(id="download")
]

replay_view = [
    html.P("按实际交易日收盘回放。事件日记为 T，结果随相应窗口收满后开放。"),
    html.Div([
        select("事件", "replay-event", [(k,k+" "+v) for k,v in DATES.items()], "2024-09-24"),
        select("可用信息截至", "replay-stage", [(0,"T · 事件日收盘"),
               (4,"T+4 · 第五个交易日收盘"),(14,"T+14 · 第十五个交易日收盘")], 0),
        select("首日筛查门槛", "replay-cutoff", [(6,"前 6 名 / 121 日"),
               (3,"前 3 名 / 121 日")], 6),
    ], className="replay-controls"),
    html.Div(id="replay-result", **{"aria-live":"polite"}),
]

title_main, title_sub = PROJECT_TITLE.split("——",1)
app.layout = html.Main([
    html.Header([html.Small("金融数据分析导论  /  第 9 组"),
                 html.H1([title_main, html.Span("——"+title_sub,className="subtitle")])]),
    dcc.Tabs(id="view-tabs",value="analysis",children=[
        dcc.Tab(label="完整事件窗复盘",value="analysis",children=analysis_view),
        dcc.Tab(label="按收盘时点评估",value="replay",children=replay_view),
    ]),
],className="page")


@app.callback(Output("replay-result","children"),Input("replay-event","value"),
              Input("replay-stage","value"),Input("replay-cutoff","value"))
def replay_at_close(event, stage, cutoff):
    path = ROOT / "results" / "event_monitor" / "replay.csv"
    screens = path.with_name("screening.csv")
    if not path.is_file() or not screens.is_file():
        return html.P("回放数据缺失。请在项目目录运行 python reproduce.py。",className="error")
    with path.open(encoding="utf-8-sig", newline="") as source:
        row = next((r for r in csv.DictReader(source)
                    if r["event"] == event and int(r["stage_k"]) == stage),None)
    with screens.open(encoding="utf-8-sig", newline="") as source:
        screen = next((r for r in csv.DictReader(source)
                       if r["event"] == event and int(r["cutoff_rank"]) == cutoff), None)
    if row is None or screen is None:
        return html.P("请选择有效的事件、收盘日及筛查门槛。",className="error")

    def estimate(column):
        value, low, high = (float(row[column+s]) for s in ("","_lo","_hi"))
        return f"{value:+.2f}　[{low:+.2f}, {high:+.2f}]"

    facts = [
        ("事件日收益", f"{float(row['event_return_pct']):+.2f}%",
         "沪深 300 收盘较前收盘的简单收益"),
        ("事件日成交量", f"{float(row['event_volume_multiple']):.2f} 倍",
         "相对事件前第 60 至 21 个交易日的几何均量"),
        ("过去 120 日的对照", f"{int(float(row['abs_return_exceedances']))} / 120",
         "绝对日收益达到或超过本次幅度的交易日数"),
    ]
    if stage >= 4:
        for column, outcome, unit in (("did_return","收益","日对数百分点"),("did_volume","成交量","对数成交量点")):
            trend = float(row["pretrend_"+column.removeprefix("did_")+"_p"])
            facts.append((outcome+"双重差分（DID）", estimate(column),
                          f"创业板减沪深 300 的前后组差，{unit}。事前趋势联合 p = {trend:.3g}。"))
    if stage >= 14:
        for column, outcome, unit in (("rd_return","收益","日对数百分点"),("rd_volume","成交量","对数成交量点")):
            facts.append((outcome+"时间断点（RDD）", estimate(column),
                          f"沪深 300 在事件边界的局部跳跃，{unit}。另需核对同日其他消息。"))
    rows=[html.Tr([html.Th(label,scope="row"),html.Td(value),html.Td(detail)]) for label,value,detail in facts]
    guidance = {
        0: "先登记消息的公开时刻与休市缺口，将异常波动列入跟踪。此时只有单日价格和成交事实。",
        4: "用事前趋势和同组暴露判断风格比较的可信度；共同反弹与风格差扩大对应不同的跟踪对象。",
        14: "复核边界两侧的斜率、邻近报价与同期消息，再判断重估是否集中在事件附近。",
    }
    route = "未达到价格复核门槛。"
    if int(screen["price_rank"]) <= cutoff:
        route = "进入价格风险复核。"
        if int(screen["volume_rank"]) <= cutoff:
            route = "进入价格风险复核，并追加成交深度与执行成本核查。"
    rank_text = (f"沪深 300 当日绝对收益率排第 {screen['price_rank']}，成交手数排第 {screen['volume_rank']}。"
                 f"各自与此前 120 个收盘比较，价格进入前 {cutoff} 名即复核；成交量也达标则追加执行核查。")
    prior_text = (f"事前 250 个交易日内同规则触发价格复核 {screen['price_review_days']} 天，"
                  f"其中追加执行核查 {screen['price_and_volume_days']} 天。触发次数衡量历史工作量。")
    return [html.H2("截至 "+row["date"]+" 收盘"),html.P(guidance[stage]),
            html.Table([html.Thead(html.Tr([html.Th(t) for t in ["观测或估计","结果","比较口径"]])),
                        html.Tbody(rows)],className="replay-table"),
            html.P("双重差分和时间断点列示估计值及逐项 95% 区间。工具变量的预定窗口需等至 T+19 收盘。",className="source-note"),
            html.H3("事件日收盘的复核分流"),html.P([html.Strong(route),rank_text]),html.P(prior_text)]


def figures(s):
    rows=s["path"];x=np.array([v["t"] for v in rows]); key=s["params"]["outcome"]
    names=[NAMES[c] for c in s["instruments"]]
    unit="对数百分点" if key=="return" else "对数成交量点"
    g1,g2=go.Figure(),go.Figure()
    for side,name,color in zip(("treated","control"),names,("#9a492b","#245774")):
        y=[v[side+"_"+key] for v in rows]
        g1.add_scatter(x=x,y=y,mode="lines+markers",name=name,line=dict(color=color,width=1.7),marker_size=3)
    h=s["params"]["bandwidth"];mask=(x>=-h)&(x<h); z=x[mask]+.5
    y=np.array([v["control_"+key] for v in rows])[mask]
    g2.add_scatter(x=x[mask],y=y,mode="markers",marker=dict(color="#245774",size=6),name=names[1])
    for flag,color in ((False,"#6c797b"),(True,"#9a492b")):
        ix=(z>0)==flag
        b,a=np.polyfit(z[ix],y[ix],1,w=np.sqrt(1-np.abs(z[ix])/h))
        ends=np.array([0,z[ix].max()]) if flag else np.array([z[ix].min(),0])
        g2.add_scatter(x=ends-.5,y=a+b*ends,mode="lines",showlegend=False,line=dict(color=color,width=2.4))
    for fig in (g1,g2):
        fig.add_vline(x=-.5,line_width=1,line_color="#777777",line_dash="dot")
        fig.update_layout(template="plotly_white",margin=dict(l=50,r=14,t=24,b=56),height=310,
            font=dict(family="Microsoft YaHei",size=12),legend=dict(orientation="h",y=1.15),
            xaxis_title="相对交易日",yaxis_title=unit)
    return g1,g2

@app.callback(Output("result","children"),Output("state","data"),Input("run","n_clicks"),
              State("query","value"),State("event","value"),State("outcome","value"),State("pair","value"),
              State("post","value"),State("bw","value"),State("mode","value"))
def update(_,q,event,outcome,pair,post,bw,mode):
    s=run(q,event,outcome,pair,post,bw,mode=="llm")
    if "error" in s: return html.P(s["error"],className="error",role="alert"),s
    a=s["analysis"]; d=a["did"]["metrics"];r=a["rdit"]["metrics"]; f,g=figures(s)
    spec=[("相对 DID",f"{d['coef']:+.3f}"),("HAC 标准误",f"{d['se']:.3f}"),
          ("时间断点跳跃",f"{r['coef']:+.3f}"),("事前周联合 p",f"{d['pretrend_p']:.3g}")]
    return [html.P(f"{s['start']} — {s['end']}　/　{s['data_info']['source']}　/　{s['mode']}",className="source"),
       html.Dl([html.Div([html.Dt(k),html.Dd(v)]) for k,v in spec],className="kpis"),
       html.Div([html.Section([html.H2("两组指数的逐日观测"),dcc.Graph(figure=f),html.P("竖线右侧为事件日及后续交易日。横轴按实际交易日编号。")]),
                 html.Section([html.H2("参考指数在分界两侧的拟合"),dcc.Graph(figure=g),html.P("各侧使用三角核加权拟合。两条线在分界处的高度差为时间断点跳跃。")])],className="charts"),
       html.Details([html.Summary("研究报告"),dcc.Markdown(s["report"])]),
       html.Details([html.Summary("运行日志"),html.Ol([html.Li(t) for t in s["log"]])])],s

@app.callback(Output("download","data"),Output("confirmed","children"),Input("approve","n_clicks"),Input("state","data"),
              prevent_initial_call=True)
def export(n,s):
    if ctx.triggered_id!="approve": return no_update,""
    try: return dict(content=confirm(s or {}),filename="三次事件_研究记录.md")," 已确认本次估计。"
    except ValueError as e: return no_update,str(e)

register(app.server)

if __name__=="__main__": app.run(host="127.0.0.1",port=int(os.environ.get("PORT","8220")),debug=False)
