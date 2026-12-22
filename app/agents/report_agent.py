"""Write only numeric fields computed by the estimators; optionally request model commentary."""
import os
import re
import requests
from .data_agent import NAMES,SELECTIONS

def model_note(event, info):
    token=os.environ.get("DASHSCOPE_API_KEY","").strip()
    if not token: return None,"未配置密钥"
    prompt=("作为中国金融计量课程的编辑，仅写一至两句中文，解释该历史事件中的一个反事实局限。"
            "分析组和比较组都是宽基权益指数。只谈识别风险，不写数字、收益结论、投资建议或标题。")
    try:
        res=requests.post("https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
          headers={"Authorization":"Bearer "+token},
          json={"model":"qwen-plus","messages":[{"role":"system","content":prompt},
              {"role":"user","content":info["event_name"]}],"temperature":0,"max_tokens":160,"enable_thinking":False},
          timeout=(5,25),allow_redirects=False)
        if res.status_code!=200: return None,f"HTTP {res.status_code}"
        s=res.json()["choices"][0]["message"]["content"].strip()
        if not 15<=len(s)<=280 or re.search(r"[0-9#%$]",s) or any(x in s for x in ("买入","卖出","证明了")):
            return None,"输出未通过文字检查"
        return s,"已取得模型的识别风险解读"
    except (requests.RequestException,ValueError,KeyError,IndexError,AttributeError,TypeError):
        return None,"外部模型连接或响应异常"


def render(analyses, params, info, codes, llm):
    note,reason=model_note(params["event"],info) if llm and info["source"]!="模拟流程验证" else (None,"本地模板")
    mode="LLM" if note else "Fallback"
    d=analyses["did"]["metrics"]; r=analyses["rdit"]["metrics"]; b=analyses["baseline"]["metrics"]
    n1,n0=map(NAMES.get,codes)
    unit="对数百分点/日" if params["outcome"]=="return" else "对数成交量点"
    context={"2020-02-03":"长假期间消息集中到复市报价，前收距当天超过一个普通交易夜。",
             "2022-03-16":"会议回应此前的市场下跌，政策时点存在逆向选择。",
             "2024-09-24":"发布会之后还有政治局会议与后续实施消息，五日窗覆盖多次信息到达。"}
    text=f"""# {info['event_name']} · {SELECTIONS[params['outcome']]}

## 摘要
{n1}相对{n0}的日均变化为 {d['coef']:+.3f} {unit}。数据状态为{info['source']}；运行方式为 {mode}。

## 数据说明
DID窗口 {info['start']} 至 {info['end']}，事前20日、事后{params['post']}日，共 {20+params['post']} 个交易日。行情来自随包指数缓存，事件来源为 {info['news_source']}。成交量基准由 {info['calibration_start']} 至 {info['calibration_end']} 的几何均量确定。

## 分析结果
两个指数的前后均值分别为 {d['treated_pre']:.3f} 至 {d['treated_post']:.3f}、{d['control_pre']:.3f} 至 {d['control_post']:.3f}。差中差 HAC 标准误 {d['se']:.3f}，95% 区间 [{d['ci_lo']:+.3f}, {d['ci_hi']:+.3f}]，未校正 p 值 {d['p']:.4g}。{n0} 的时间断点估计 {r['coef']:+.3f}，95% 区间 [{r['ci_lo']:+.3f}, {r['ci_hi']:+.3f}]。{n1} 窗口累计收益 {b['treated_return_pct']:.2f}%，年化波动 {b['treated_ann_vol_pct']:.2f}%，最大回撤 {b['treated_drawdown_pct']:.2f}%（负值为损失）。

实施前三个五日组相对最后一组的联合检验 p={d['pretrend_p']:.4g}。{"事前差异已足以质疑平行趋势。" if d["pretrend_p"]<.05 else "当前样本没有检出事前差异，小样本检验力有限。"}

## 风险提示
{context[params['event']]} 两个指数都受到冲击，行业结构与市场贝塔也有差异。HAC 区间基于短时间序列，六项主检验的 Holm 校正见论文；局部时间断点还会受到同日其他消息影响。{note or ''}本材料用于课程研究。

## 可复现说明
从项目根目录运行 python workflow.py --event {params['event']} --outcome {params['outcome']} --pair {params['pair']} --post {params['post']} --bandwidth {params['bandwidth']} --confirm。成交量使用指数内标准化，对数收益使用相邻交易日收盘；DID 与三角核局部线性回归均以 3 阶 HAC 推断。"""
    if info["source"]=="模拟流程验证":
        text=text.replace("行情来自随包指数缓存","本次使用虚构行情，仅检查工作流")
    return text,mode,reason
