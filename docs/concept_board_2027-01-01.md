# 概念板块独立看板（2027-01-01）

## 背景

用户反馈「这里面怎么没有机器人行业」。核查结论：主看板（申万一级 31 个）与二级看板（申万二级 109 个）都是**申万行业分类**，"机器人"是**概念/主题板块**，不属于申万行业，因此不是漏抓或 bug。

按用户拍板，单开一套**概念板块面板**，与现有两套互不污染。

## 数据源与清单

- **源**：腾讯财经 `proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get`，`pt02xxxxxx` 聚源概念板块，不复权 `day` 键——与申万主/二级看板同源、同口径、海外 runner 可达。
  - 排查记录：东财 `90.BKxxxx` 日K路径在本地被网络层拦截，且仓库 `check_sources.py` 记录其在海外 CI 可达性波动、对申万代码支持残缺；`market.ft.tech` 第三方网关在并发探测后触发临时封禁（配额有限）。故最终采用腾讯 `pt02`，避免引入不稳定依赖。
- **定版清单**（`concept_list.py`，20 个）：全部实测 **1300 交易日、同起止 2021-08-20 ~ 2026-12-31**，与主看板日历逐日对齐。

| 主题组 | 概念板块 |
|---|---|
| 机器人 | **机器人概念** `pt02003640`、传感器 `pt02101333` |
| AI算力 | 人工智能、芯片概念、云计算、数据中心、光刻机 |
| 新能源 | 新能源车、固态电池、储能概念、光伏概念 |
| 军工前沿 | 无人机、军工、稀土永磁、脑科学(脑机接口) |
| 消费周期 | 创新药、白酒概念、网络游戏、黄金概念、铜概念 |

- **门槛外披露**：人形机器人 `pt02GN2238`(857日)、机器人执行器概念(820日)、减速器(1073日)、低空经济(685日) 等未纳入统一窗口，面板内如实披露。若混入会把共同窗口截短，破坏全部板块的 PIT 扩张分位缓冲与类比池。

## 零污染架构

| 维度 | 现有两套 | 概念面板 |
|---|---|---|
| 清单 | `fetch_data.SW1` / `fetch_sub_data.SW2` | `concept_list.CONCEPTS`（pt02） |
| 取数 | `fetch_data.py` / `fetch_sub_data.py` | `fetch_concept_data.py` |
| 计算 | `compute.py` | `compute_concept.py`（只读复用 `obos_core` 纯函数） |
| 构建 | `build_html.py` | `build_concept_html.py` |
| 页面/产物 | `index.html` / `sub.html` / `data.js` / `series.js` | `concept.html` / `concept_data.js` / `concept_series.js` |
| 数据 | `data/industry_*` / `data/sub_*` | `data/concept_klines.json` / `data/concept_obos.json` |
| 门禁 | daily.yml 13 道 | `test_concept_gate.py` + `test_concept_render.js` |
| 调度 | `.github/workflows/daily.yml` | `.github/workflows/concept.yml` |

`concept_*` 不进入 `daily.yml` 的 `SRC_FILES`/`git add` 清单，也不进入 `test_freshness_gate.py`/`test_commit_manifest.py` 注册表；两 workflow 的 `git add` 清单互不重叠。

## 口径与边界

- 评分与动态阈值沿用主看板同口径（RSI/价格位置/偏离度 → PIT walk-forward IC 权重；扩张分位 PIT_MIN_N=500），30 日推演用 `AnalogLib + base_combo`（无未来泄漏）。
- 相对强弱基准为 20 个概念板块等权归一化曲线，**不读 `benchmark.json`**。
- **不做历史区间宽度校准**，P25-P75 仅作类比池离散度参考；面板动态披露边界，**不做样本外绩效或超额收益宣称**（落实 R16 覆盖率文案、R18 绩效披露教训）。

## 实跑首日结果（asof 2026-12-31）

- 概念等权分 **28.4（偏冷）**，超买线 84.8 / 超卖线 16.1。
- **机器人概念 29.1（偏冷）**，5日Δ −9.3、20日 −4.8%、60日 −11.1%、250日 −13.9%，量比 0.94（平量）——按逆向视角属明显降温但尚未触及超卖线。
- 全链路耗时：取数 20/20 约数秒，计算 0.7 秒。

## 验收证据

- `fetch_concept_data.py` 实跑 20/20，1300 日、不复权、共同起点。
- `compute_concept.py` 实跑 0.7s 产出 PASS 质量门禁。
- `build_concept_html.py` 构建 `concept.html` 16KB / `concept_data.js` 47KB / `concept_series.js` 825KB（首屏时序剥离 + `CONCEPT_ASOF` 版本一致性）。
- 独立门禁：`test_concept_gate.py` PASS（3/3 反向控制抓红，含自测修复的静态导入假绿问题）、`test_concept_render.js` PASS（20 行、机器人概念在列、边界披露、无写死覆盖率）。
- 现有全套回归：`test_audit_logic.py` / `test_pit_invariants.py` / `test_calendar.py` / `test_freshness_gate.py` / `test_commit_manifest.py` / `test_antifake_noseries.py` / `gate_edge_test.js` / `test_render.js --sub` 全 PASS，零污染。
