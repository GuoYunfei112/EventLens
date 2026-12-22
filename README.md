<div align="center">

# EventLens 观澜

**金融数据分析导论 · 第 9 组 · 期末综合项目 E**

极端事件对 A 股市场影响的因果性分析  
以春节复市、金融委会议与“九二四”政策为例

[在线体验](https://eventlens.site/)　·　[项目论文 PDF](study/报告/项目报告.pdf)　·　[实证结果](study/results/main.csv)　·　[本地安装](app/README.md)　·　[下载项目](https://github.com/GuoYunfei112/EventLens/archive/refs/heads/main.zip)

</div>

## 第 9 组 · 成员与分工

| 成员 | 负责方向 | 主要贡献 |
|---|---|---|
| **陈修毅** [@LoloChen-vip](https://github.com/LoloChen-vip) | 数据整理与市场整体反应 | 核对指数行情、交易日和事件窗口，统一量价指标的计算口径。运用时间断点方法，分析三次事件前后市场整体的变化。 |
| **刘洪刚** [@fakeCoin5647](https://github.com/fakeCoin5647) | 指数分化与网站调试 | 运用双重差分比较创业板指与沪深 300 的量价反应。参与 EventLens 网站内测与调试，排查并修复了多项 Agent 运行问题。 |
| **王栋锦** [@XiaAo-pixel](https://github.com/XiaAo-pixel) | 量价传导与稳健性检验 | 运用工具变量方法研究成交量与收益之间的关系，核查第一阶段和简化式结果，并检验主要结论的稳健性。 |
| **国云菲** | EventLens 产品设计与开发 | 将小组的研究方法接入交互式工作台，设计 Agent 协作流程、事件回放和研究报告功能，负责网站演示。 |

四位成员共同完成本项目。下文从小组的实证发现出发，展示如何在观澜中复核结果、调整研究条件并探索新的事件。

## 同一天都放量，为什么双差却是负的？

2024 年 9 月 24 日之后，创业板指和沪深 300 都放量了。以事件前 20 个交易日为基准，比较含事件日的 5 个交易日，两组日均对数成交量分别增加 **73.10** 和 **95.98** 个对数点。两者相减得到 **−22.88**。换成相对倍数，创业板指的放量倍数约为沪深 300 的 80%。

[在观澜中复核](https://eventlens.site/) · 进入研究分析，输入「九二四创业板指相对沪深300的成交量双差和安慰剂检验」，再打开执行记录核对日期、指标和窗口。

![三次事件中创业板指相对沪深300的双重差分估计](study/results/figures/did_contrast.png)

## 01　实证研究 · 三次极端行情中的指数分化

| 事件 | 交易日 | 收益双差 | 成交量双差 |
|---|---|---:|---:|
| 春节复市 | 2020-02-03 | +1.05 | −11.45 |
| 金融委会议 | 2022-03-16 | −0.04 | +1.39 |
| 九二四政策 | 2024-09-24 | +2.46 | −22.88 |

收益按日对数收益率乘 100 计算，成交量按对数点计。方向统一为创业板指减沪深 300。六项主检验经 Holm 校正后，春节复市的收益差异和九二四的成交量差异在 5% 水平上显著。[查看标准误、置信区间与校正后 p 值](study/results/main.csv)

| 研究问题 | 方法与解释 | 代码与图表 |
|---|---|---|
| 市场在事件附近出现了多大的跳跃？ | [时间断点](study/报告/时间断点.tex) | [估计程序](study/research/estimate.py) · [断点图](study/results/figures/discontinuities.png) |
| 两个指数的反应相差多少？ | [双重差分](study/报告/双重差分.tex) | [组间对照](study/research/did_contrast.py) · [事前趋势](study/results/pretrends.csv) |
| 量价之间可能存在怎样的传导？ | [工具变量与识别条件](study/报告/工具变量.tex) | [方程估计](study/research/iv_equations.py) · [传导图](study/results/figures/iv_channels.png) |
| 调整窗口、带宽或假想事件日后，结论如何变化？ | [方法比较](study/报告/方法比较.tex) | [窗口敏感性](study/results/sensitivity.csv) · [诊断结果](study/results/method_checks/) |

事件时点的跳跃与组间的相对变化回答不同问题。两个指数都可能受到同一政策影响，因此双差只刻画相对反应。同期冲击、事前趋势和弱工具变量都会限制因果解释。详细讨论见[完整论文](study/报告/项目报告.pdf)。

## 02　研究平台 · 从既有案例到新问题

| 使用场景 | 在网站中尝试 | 核对内容 |
|---|---|---|
| 多事件对照 | 分别计算2024年9月24日、2025年4月7日上证指数的1、5日收益 | 日期、计算口径与观察窗口 |
| 自定义研究 | 打开「金融 Skill → 研究方式与 CSV」，选择表格、方法和对应列 | [模拟样例](app/examples/)与实际数据分开使用 |
| 联网研究 | 检索2024年9月美联储的降息声明，核对原文和北京时间，计算上证指数1日和5日的收益 | 来源原文、时区、首个可交易日及重叠事件 |
| 回看与复核 | 打开 Agent 协作区，选择已执行的步骤 | 输入参数、工具输出、数据缺口和限制 |

本地案例无需模型密钥。自主研究可配置外部模型，联网数据另行开启，第三方服务可能收费。使用公网版时建议仅在当前会话使用密钥，避免在共享电脑上保存明文凭据。请勿上传含个人信息的资料。

### 代码导航

| 路径 | 用途 |
|---|---|
| [app/](app/) | 2026-12-22 版网站，包含启动器、计算工具、前端和样例 |
| [研究调度](app/agents/coordinator.py) · [研究循环](app/agents/research_loop.py) · [工具注册](app/agents/skill_registry.py) | 追踪研究请求如何转化成工具调用 |
| [study/报告/](study/报告/) | 项目论文、LaTeX 源文件和统计表 |
| [study/data/](study/data/) · [study/research/](study/research/) | 行情来源说明、样本和实证脚本 |
| [study/results/](study/results/) | 论文配套估计结果与图表 |

## 03　运行与复现

**启动网站**　建议使用 Python 3.12。进入 `app`，macOS 首次运行「首次安装 Mac.command」，后续打开「启动 EventLens.command」。Windows 首次运行 `Install-Windows.cmd`，后续打开 `EventLens.cmd`。以启动器打印的网址为准。[详细说明](app/README.md)

**复现实证分析**　网站和论文保留各自的依赖版本。请在独立的 Python 3.12 环境中，从仓库根目录执行以下命令。复现会重新写入 study 下的结果文件，建议在副本中运行。

```bash
cd study
python -m pip install -r requirements.txt
python reproduce.py
```

[行情与时间口径](study/data/README.md) · [复现附录](study/报告/复现附录.tex) · [论文源文件](study/报告/项目报告.tex)
