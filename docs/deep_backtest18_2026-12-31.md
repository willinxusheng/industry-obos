# R18 深度回测与审计报告（2026-12-31）

## 结论先行

1. **看板数据准确性全部通过**：主/二级 OOS 结构、内部恒等式、结论文本数字、日志时间完整性逐项自洽，无虚报、无分母夸大。
2. **找到并修正 1 个真实口径缺陷**：R8 定的「与 50% 比是虚的，与 meanrev 基准比才是真的」纪律此前只在 walk-forward 段落实，**真样本外段只报裸 `dir_all` 62.3%**，会被读成"选行业能力"。本轮补齐同子集 meanrev 基准对照。
3. **无功能性 bug**；R16 覆盖率动态文案与 p_up 校准警示在新数据下端到端渲染正常。
4. 按用户「需要拍板的事项按建议执行」，基准对照增强直接落地，未等待确认。

---

## 1. 回测基准与数据准确性

线上 CI 当期产物 `data.js` asof = **2026-12-31**，日历 1301 日（2021-08-19 → 12-31）。严格不重跑本地全量 `compute.py`（R15 卡死 51 分钟的教训）；用线上原始 `prediction_log.jsonl` / `sub_prediction_log.jsonl` 独立核对。

### 1.1 结构核对（不依赖陈旧 score 快照）

| 核对项 | 主看板（独立 / 自报） | 二级看板（独立 / 自报） |
|---|---|---|
| 日志行 / 唯一键 / 重复 | 2418 / 2418 / 0 | 4251 / 4251 / 0 |
| 成熟行 | 1488 / 1488 ✅ | 981 / 981 ✅ |
| 成熟 asof | 48 / 48 ✅ | 9 / 9 ✅ |
| span | 09-04~11-19 / 同 ✅ | 11-06~11-19 / 同 ✅ |
| 预测持平 | 9 | 4 |
| 有方向分母 | 1479 / 1479 ✅ | 977 / 977 ✅ |

**排除致命陷阱**：仓库与 Pages 的 `data/industry_obos.json` 均为 08-26 陈旧快照（CI 提交清单不含它），拿它硬拼新日历会算出错位假数。CI 现场 OOS 用的是当次内存新 score，磁盘 json 不可作独立复算基准。

### 1.2 内部恒等式与统计口径复核

| 项 | 主 | 二级 |
|---|---|---|
| `by_mag` n 合计 = `n_mature_rows` | 1488 ✅ | 981 ✅ |
| `by_regime` dir_n / cov_n 合计 | 1479 / 1488 ✅ | 977 / 981 ✅ |
| `by_method` n / brier_n 合计 | 1479 / 1488 ✅ | 977 / 981 ✅ |
| 覆盖加权（by_mag / by_regime）| 0.5727 / 0.5726 vs 自报 0.573 ✅ | 0.8239 / 0.8240 vs 0.824 ✅ |
| `pup.base_brier` = p(1−p) | 0.2500 ✅ | 0.2455 ✅ |
| `pup.bias` = mean − realized_up | 0.146 ✅ | 0.077 ✅ |
| `sign_p_overlap` 双侧精确符号检验复算 | 1.0000 / 0.0003 / 0.0312 ✅ | 0.0391 ✅ |
| 结论文本 13 项关键数字 | 13/13 ✅ | 13/13 ✅ |

### 1.3 日志健康度

主 78 asof × 31 行、二级 39 asof × 109 行；日历外 asof 0、未来 asof 0、`lo>hi` / `med` 越界 / `p_up` 越界 / 缺字段 **均 0**；最新 asof 落在日历末下标 1300/1300。

---

## 2. 找到的缺陷与修正

### 缺陷：真样本外段缺 meanrev 基准对照（口径纪律未落实）

R8 已在 `compute.py` 结论里写明三句刹车，其中「① 与 50% 比是虚的，与『向均值回归』基准比才是真的」；walk-forward 段确实带了 `dir_acc_meanrev` 与 `dir_edge_vs_meanrev`。但 **【真样本外】段只报 `dir_all` 62.3%**，没有任何基准对照——用户看这个数会以为模型有选行业能力，而 R8 的核心结论恰恰是"方向准确率主要来自分数自身均值回复，不是选行业能力"。属于既定纪律在新增段落未落实的**误导性披露缺陷**，不是崩溃型 bug。

### 修正内容（5 个文件，+126/-1）

| 文件 | 改动 |
|---|---|
| `oos_audit.py` | 新增 `MR_WIN = 252`（与 `obos_core.WIN` 一致，纯 Python 复刻 `_sd_diff` 历史窗口，零第三方依赖）；`audit_rows` 在同一子集上同时统计 meanrev 基准命中与主推演命中，返回 `oos.meanrev = {dir, dir_model, edge, n}`。方向 = `sign(mu − s_t)`，与 `base_meanrev` 的 `m[H−1]−s_t = (mu−s_t)(1−exp(−H/τ))` 同号；`mu` 只取 asof 当日及之前，PIT 干净。 |
| `compute.py` | 结论追加「真样本外基准对照：同 N 行上朴素基准 x%、主推演 y%、净优势 ±z pp」，并按 edge 符号给出「有增量优势」/「未超越朴素基准，主要来自内生回归」判读。 |
| `audit_predictions.py` | 报告版同步同口径对照（保持"报告版与产物版口径一致"契约），输出净优势行。 |
| `test_audit_logic.py` | 新增 M 场景 4 项受控反演：常量一致、基准错/主推演对 edge=+1、反向 edge=−1、asof 之后分数变动不影响基准（PIT 干净）。 |
| `test_render.js` | 条件字段契约（旧快照无字段不误判红）+ `oos_audit.py` 含 `MR_WIN` 的源码断言防整段回退 + 结论文本含「真样本外基准对照」断言。 |

**设计要点**：`dir_model` 是同一子集上主推演命中率，可能与 `dir_all` 分母不同（基准无方向或历史不足的行被剔除），对比必须用 `dir_model` 而非 `dir_all`，否则是 apple-to-orange。

### 2.1 首次提交引入的回归与修复（负向控制门禁正确拦下）

首次提交 `0b99111` 推送后，CI run **`52967656325` completed failure**：35 步中前 22 步（含 `Compute OBOS + backtest`、`Compute sub-industry`、`Audit matured predictions`、`Audit logic self-check`、两版 `test_render.js` 门禁）**全部 success**，唯第 23 步 `Gate self-check (extreme market + broken-app negative control)` 判红，后续构建/发布步骤被 skipped。

**根因**：我在 `test_render.js` 加的源码反回退断言用了 `fs.readFileSync(path + '/oos_audit.py')`，`path = __dirname` 指向仓库根。但 `gate_edge_test.js` 会把 `test_render.js` **复制进临时沙箱目录**执行，那里没有 `oos_audit.py` → `ENOENT` → 7 个正向用例全判红。本地复现 `node gate_edge_test.js` 得 `REAL_EXIT=1`，错误信息 `ENOENT: ... /obos_gate_edge_*/E____/oos_audit.py`，与 CI 一致。

**修复**：断言前加 `fs.existsSync` 容错 —— 沙箱里文件不存在则跳过（不误伤正向用例），仓库/CI 真实环境里文件存在则照常生效。

这正是负向控制门禁存在的价值：**它抓到了我本人引入的回归**，也再次说明"本地全门禁跑绿"不足以替代 CI 全管线（本地跑 `test_render.js` 时不会暴露沙箱复制场景）。

---

## 3. 验证证据链

- `test_audit_logic.py` **REAL_EXIT=0**，M 场景 4/4 PASS（含 PIT 干净反演）。
- Python 门禁 6 项全 PASS：`test_audit_logic` / `test_pit_invariants` / `test_calendar` / `test_freshness_gate` / `test_commit_manifest` / `test_antifake_noseries`。
- `node --check` 三文件通过；`test_render.js --sub` **REAL_EXIT=0**（SMOKE TEST PASSED）；主门禁仍仅报 `DATA FIELD ERROR: market`，经 R16 git 原版对比确认为仓库陈旧快照所致，与改动无关。
- **结论追加段实跑**（提取 `compute.py` 片段 exec，避免全量回测卡死）：正优势 / 负优势 / 字段缺失三分支格式化与判读文案全部符合断言。
- **报告版 × 数值版交叉验证**：合成数据下报告版输出「朴素基准 0.0% (0/1) vs 主推演 100.0%，净优势 +100.0pp」，`audit_rows` 返回 `{dir:0.0, dir_model:1.0, edge:1.0, n:1}`，口径一致 ✅。
- 线上真实 DATA 端到端渲染：主「真样本外实测覆盖 57.3%」+「概率值高估」警示（bias +14.6pp）；二级「82.4%」不误触发警示（bias +7.7pp）；旧写死文案残留 0。
- CI 双清单核对：本轮 5 个改动文件在 `daily.yml` 与 `test_freshness_gate.py` 中**全部登记**，`test_freshness_gate.py` REAL_EXIT=0（无 R9 类漏登记复发）。
- **回归修复后复验**：`node gate_edge_test.js` REAL_EXIT=0（7 种极端市况/降级路径判绿、6 种人为破坏全部被抓）；`test_render.js --sub` REAL_EXIT=0。源码断言有效性反演：临时把 `oos_audit.py` 的 `MR_WIN` 全部替换为 `ZZZ_NO_BASELINE` → 门禁判红 `DATA FIELD ERROR: oos_audit_meanrev_baseline_missing`（NEG_EXIT=1），恢复后 REAL_EXIT=0，证明断言确实生效而非形同虚设。
- CI run `52967654031`（Pages deployment）**completed success**。

---

## 4. 数据演化（R17 → R18）

| 指标 | R17 (12-30) | R18 (12-31) | 判读 |
|---|---|---|---|
| 主 OOS 成熟行 / asof | 1457 / 47 | 1488 / 48 | 正常累积 |
| 主方向 `dir_all` | — | 62.3% | — |
| 主覆盖 | 55.9% | **57.3%** | 折外诊断仍 46.5~48.6%，真样本外偏离扩大至 +9pp，属校准漂移非计算 bug |
| 主 p_up 高估 | +12.7pp | **+14.6pp** | 持续超 10pp 阈值，警示按预期触发 |
| combo 方向 | 78.9% (16 asof) | **76.5%** (17 asof) | 新成熟样本继续走弱；非重叠队列仍仅 1 个，88% 从来不可对外 |
| econ IC | −0.0037 | **+0.0399** (t=0.85) | 再次换号，印证滚动 31 时点窗口噪声，稳定结论仍是"不能当超额收益信号" |
| 二级 OOS | 872 行 / 8 asof | **981 行 / 9 asof** | 方向 70.8%→68.7%、覆盖 84.5%→82.4% |
| `>=20` 剧烈档覆盖 | — | **24.8%** (n=423) | 持续远低于 50% 目标，该档区间不可作交易依据（已在板上披露） |

> 本表 R18 列取**审计基准版**（12-31 早间线上产物）。回归修复后的 CI 又重算了一次产物，部分指标漂移（见 §5），属腾讯 K 线修订导致的真样本外终点变化，非 bug；结论判读以 §5 上线版为准。

---

## 5. 上线验收（回归修复后 CI 全绿）

修复提交 `d3f29ff` 触发的 CI run `52969128426`：远端产生 `9aa26a6 chore: daily refresh [skip ci]` + `7b60648 chore: keep-alive [skip ci]` 两个提交，说明 job 走完了 `Commit & push index.html`、`Keep-alive commit` 等后置步骤 —— 即**全 35 步门禁（含曾判红的第 23 步 Gate self-check）全部通过**。（GitHub API 未认证限流 60/h 用尽，改用 git fetch + 产物推断，规避了限流。）

线上 `data.js` / `sub_data.js` 已带 `oos.meanrev`：

| 看板 | 朴素基准 `dir` | 同子集主推演 `dir_model` | 净优势 `edge` | `n` |
|---|---:|---:|---:|---:|
| 主 | 55.8% | 61.3% | **+5.5pp** | 1479 |
| 二级 | 65.7% | 67.8% | **+2.0pp** | 977 |

结论文本如实显示「真样本外基准对照：同 1479 行上「向历史均值回归」朴素基准方向 55.8%，主推演 61.3%，净优势 +5.5pp —— 主推演有增量优势」；7/7 项数字与字段一致。`meanrev.n == matured`、`edge = dir_model − dir`、`dir_model == dir_all` 三项恒等式全对，**新增口径无计算错误**。

**实证意义**：真前瞻样本上主推演相对朴素均值回复基准确有约 +5.5pp 增量（二级 +2.0pp），与 walk-forward 段 R8 的净优势 −0.7pp 方向相反 —— 这是两段样本/口径不同所致，不宜据此宣称"选行业能力已证实"；但它至少否定了"真样本外完全等于内生回归"的最坏解读。

**CI 重算导致的真样本外漂移**（R15 已记录的已知局限：腾讯历史 K 线修订会重算 score，真样本外终点随之变化）：审计基准版 → CI 重算上线版，`dir_all` 62.3%→61.3%、覆盖 57.3%→54.8%、Brier 0.2246→0.2316、p_up 高估 +14.6pp→+15.6pp、combo 76.5%→76.0%；econ IC +0.0399→+0.0959（t=1.98, p=0.0475, spread +1.12%），接近显著但 t 仍未过 2，看板按 `spread_t` 判据标注"不显著"正确。**非 bug**。

上线产物端到端渲染：主「真样本外实测覆盖 54.8%」+「概率值高估」警示（bias 15.6pp）PASS；二级 PASS；旧写死文案残留 0。

---

## 6. 下个盲点

1. **meanrev 对照的真实数值**需等本轮 CI 上线后才有（本地无新鲜 score 序列，无法离线算）；届时重点看 `edge` 符号：若为负，则"真前瞻 62.3% 也主要来自内生回归"得到实证。
2. **combo 第 2 个非重叠队列**：成熟 asof 17 个但跨度仅 10-19~11-19（约 22 交易日，不足 30），需推进到 11-30 之后（约 2027-01 中旬）才可能出现；队列数 <6 时符号检验不可能达 p<0.05。
3. 主看板覆盖 57.3% 与折外目标 50% 的偏离若继续扩大，宜单轮审 `cal_factor` 校准链路（本轮已确认数字自洽，非 bug）。
