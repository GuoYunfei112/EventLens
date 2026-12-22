"""Compare estimands and quantify sensitivity to an unobserved linear trend in the gap."""
from pathlib import Path
import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.multitest import multipletests

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "results"


def write_table(path, headings, records, align):
    lines = [r"\begin{tabular}{@{}"+align+r"@{}}\toprule",
             " & ".join(headings)+r"\\\midrule"]
    lines.extend(" & ".join(row)+r"\\" for row in records)
    lines.append(r"\bottomrule\end{tabular}")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_gap_table(tables, gap):
    labels = {
        "2020-02-03": "春节后复市",
        "2022-03-16": "金融委会议",
        "2024-09-24": "九二四发布会",
    }
    outcomes = {"log_return": "收益率", "log_volume": "成交量"}

    def number(value, digits=2):
        return f"${value:.{digits}f}$"

    def interval(lower, upper):
        return rf"$[{lower:.2f},\ {upper:.2f}]$"

    gap_rows = [
        [labels[row.event], outcomes[row.outcome],
         number(row.coef_rd), interval(row.ci_lo_rd, row.ci_hi_rd),
         number(row.coef_did), interval(row.ci_lo_did, row.ci_hi_did)]
        for row in gap.sort_values(["event", "outcome"]).itertuples()
    ]
    write_table(tables / "同口径估计.tex",
                ["事件", "因变量", "组差边界跳跃", r"95\% 区间", "五日双差", r"95\% 区间"],
                gap_rows, "llrrrr")


def main():
    out = RES / "method_comparison"
    out.mkdir(parents=True, exist_ok=True)
    main_did = pd.read_csv(RES / "main.csv")
    rd = pd.read_csv(RES / "rdit.csv", dtype={"series": str})
    rd = rd[(rd.bandwidth == 15) & rd.outcome.isin(["log_return","log_volume"])]
    primary = rd[rd.series == "000300"].copy()
    primary["p_holm"] = multipletests(primary.p, method="holm")[1]
    cols = ["event","outcome","coef","se","ci_lo","ci_hi","p","p_holm"]
    families = pd.concat([primary[cols].assign(method="RDiT"),main_did[cols].assign(method="DID")])
    if len(families) != 12:
        raise ValueError("Expected two distinct families of six primary tests")
    families.to_csv(out / "primary_tests.csv", index=False)
    gap_rd = rd[rd.series == "399006-000300"][["event","outcome","coef","ci_lo","ci_hi"]]
    bridge = main_did[["event","outcome","coef","ci_lo","ci_hi"]].merge(
        gap_rd,on=["event","outcome"],suffixes=("_did","_rd"),validate="one_to_one")
    bridge.to_csv(out / "gap_estimands.csv",index=False)
    quotes = pd.read_csv(RES / "event_panel.csv", dtype={"code":str})
    records=[]
    for ref in main_did.itertuples():
        data = quotes[quotes.event == ref.event].pivot(index="k",columns="code",values=ref.outcome)
        gap = data["399006"] - data["000300"]
        pre = gap.loc[-20:-1]
        post = gap.loc[0:4]
        # Model an unobserved counterfactual movement b per five trading days.
        distance = (post.index.to_numpy().mean() - pre.index.to_numpy().mean()) / 5
        if not np.isclose(post.mean()-pre.mean(), ref.coef):
            raise ValueError("The sensitivity analysis must reproduce the same primary estimand")
        x=pre.index.to_numpy()/5
        model=sm.OLS(pre.to_numpy(),sm.add_constant(x)).fit(
            cov_type="HAC",cov_kwds={"maxlags":3,"use_correction":True},use_t=False)
        low,high=model.conf_int()[1]
        records.append(dict(event=ref.event,outcome=ref.outcome,main_did=ref.coef,
            centers_in_5day_units=distance,drift_to_erase_point=ref.coef/distance,
            observed_pre_slope=model.params[1],pre_slope_se=model.bse[1],
            pre_slope_lo=low,pre_slope_hi=high,
            scenario_continued_pre_slope=ref.coef-distance*model.params[1]))
    pd.DataFrame(records).to_csv(out / "did_drift.csv",index=False)
    tables = ROOT / "报告" / "统计表"
    tables.mkdir(exist_ok=True)
    write_gap_table(tables, bridge)
    checks = pd.read_csv(RES / "method_checks/rdit_checks.csv")
    historical = pd.read_csv(RES / "method_checks/rdit_placebo_summary.csv")
    calendar = checks.pivot(index=["event","outcome"],columns="spec",values="coef").join(
        historical.set_index(["event","outcome"])[["n_abs_ge","n_pseudo"]])
    labels={"log_return":"收益率","log_volume":"成交量"}
    def nice(num):
        return f"$ {num:+.2f} $"
    rd_rows=[]
    for (event,outcome),row in calendar.iterrows():
        rd_rows.append([event[:4],labels[outcome]] +
            [nice(row[k]) for k in ("main","band10","band20","donut","quadratic")] +
            [f"{int(row.n_abs_ge)}/{int(row.n_pseudo)}"])
    write_table(tables/"断点诊断.tex",["事件", "因变量", r"\shortstack{每侧15日\\线性跳跃}", r"\shortstack{每侧10日\\线性跳跃}",
                r"\shortstack{每侧20日\\线性跳跃}", r"\shortstack{剔除边界\\两日后}", r"\shortstack{每侧15日\\二次拟合}",
                r"\shortstack{历史跳跃达到\\实测幅度的个数/19}"],
                rd_rows,"llrrrrrr")
    pre = pd.read_csv(RES/"pretrends.csv").groupby(["event","outcome"]).first()
    alt = pd.read_csv(RES/"sensitivity.csv",dtype={"series":str, "control":str})
    longer = alt[(alt.spec=="window_or_lag")&(alt.pre==20)&(alt.post==10)].set_index(["event","outcome"])
    broad = alt[(alt.spec=="other_indices")&(alt.control=="000001")].set_index(["event","outcome"])
    smaller = alt[(alt.spec=="other_indices")&(alt.series=="000905")].set_index(["event","outcome"])
    def probability(p):
        return r"$<0.001$" if p<.001 else f"{p:.3f}"
    did_rows=[]
    for ref in main_did.itertuples():
        idx=ref.event,ref.outcome
        did_rows.append([ref.event[:4],labels[ref.outcome],nice(ref.coef),nice(longer.loc[idx,"coef"]),
            nice(broad.loc[idx,"coef"]),nice(smaller.loc[idx,"coef"]),probability(pre.loc[idx,"joint_p"]),
            probability(ref.p_holm)])
    write_table(tables/"双差诊断.tex",["事件","因变量",r"\shortstack{基准组差\\事后5日}",r"\shortstack{基准组差\\事后10日}",
                r"\shortstack{创业板指\\减上证综指}",r"\shortstack{中证500\\减沪深300}",
                r"\shortstack{事前趋势\\联合 $p$}",r"\shortstack{主效应\\校正 $p$}"],
                did_rows,"llrrrrrr")

if __name__ == "__main__":
    main()
