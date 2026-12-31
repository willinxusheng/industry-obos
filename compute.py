# -*- coding: utf-8 -*-
"""v5 主流程: 数据质量门禁 -> PIT 指标/权重/阈值 -> 跨行业类比推演 -> 无重叠回测+区间校准
-> data/industry_obos.json

准确性关键点见 obos_core.py 顶部清单 (H1-H7 历史统计 / F1-F4 预测 / B1-B3 回测 / C1 日历)
"""
import datetime
import json
import math
import os

import numpy as np

from obos_core import (HORIZON, HOT_Q, COLD_Q, MIN_N, OB_Q, OS_Q, PIT_MIN_N,
                       T_FULL, VOL_WIN,
                       W_SMOOTH, WIN, CAL_FULL_UNTIL, CAL_COVER_UNTIL, DEFAULT_W, FC_K, FC_MODE,
                       FC_MPI, FC_SEP, FWD, IC_REBAL,                        AnalogLib, COMBO_W, base_combo, base_combo_mkt,
                       regime_of, REGIME_CN, econ_diag,
                       expanding_quantile, future_trade_dates, ic_on_range, ma,
                       make_score_pit, missing_trade_days, official_coverage_lead,
                       pct_rank_series, pit_weight_path,
                       run_backtest, sub_indicators, walkforward_weights,
                       weights_from_ic)

BASE = os.path.dirname(os.path.abspath(__file__))

# [2026-10-21] 基准最少交易日数。与 fetch_common.MIN_BARS 是**同一个契约**的两端:
#   fetch 层负责拦住"接口返回太短"; 这里负责拦住"本地产物/入库快照被截短后拿去算"。
#   必须保持一致 —— test_pit_invariants.py 的 E7 会校验两处数值相等(防单边改动漂移)。
#   为什么是 1280: 取数请求 1300 条, 正常返回 1300/1301; 少 20 条以内属接口抖动,
#   再多就会吃掉 PIT 预热期并改写历史阈值(实测丢 40 个有效值 -> 阈值最大偏 10.2 分)。
MIN_BARS = 1280

# [PJ] 预测日志(审计资产, 2026-09-04): 每次主模式计算把当日的"预测快照"追加落盘.
#   复核工具 audit_predictions.py 在预测成熟(30 交易日后)后, 用当时的快照 vs 后来实际
#   分数做无泄漏复核(方向命中/p_up Brier/区间覆盖) —— 让"预测准确性"可被持续审计,
#   而不只依赖 walk-forward 模拟. 由 CI 独家提交(见 daily.yml commit 清单), 本地不提交.
#   存储紧凑化: 只留复核必需的终点值(s/med/lo/hi@30d + p_up), 每行业每天 ~120B.
PRED_LOG = os.path.join(BASE, "data", "prediction_log.jsonl")

# [2026-11-06] 二级看板同款预测快照日志: 109 个子行业此前只算不记,
#   于是 sub 板的"回测准确率"永远只有 walk-forward 模拟值、永远没有真样本外证据 ——
#   正是主板 2026-11-06 堵上的那类盲区。30 交易日后首批成熟, 由 oos_audit 复核。
#   与主日志分文件存放(代码空间不同, 混放会让 (asof, code) 幂等键互相踩)。
SUB_PRED_LOG = os.path.join(BASE, "data", "sub_prediction_log.jsonl")

# [2026-09-12] 模型指标日志: 每次主模式计算追加一行"模型当时长什么样"的汇总指标,
#   与 PRED_LOG 的分工是 —— 那份记"预测了什么"(逐行业, 供 30 交易日后复核准确性),
#   这份记"模型自身是否在漂移"(方向/AUC/Brier/覆盖/MAE/市场状态), 供跨日对照。
#   没有它, "准确率是不是在缓慢退化"只能去翻每天被覆盖的产物或 git 历史, 无法形成序列。
#   同样由 CI 独家提交(见 daily.yml commit 清单), 本地不提交。
MET_LOG = os.path.join(BASE, "data", "model_metrics_log.jsonl")


def append_prediction_log(asof, industries, main=None, path=None):
    # [2026-11-06] path 参数: 主/二级各写各的日志(默认主日志, 行为与旧版一致)
    path = path or PRED_LOG
    """按 asof 幂等追加预测快照行(JSON Lines). 只对主模式(31 一级行业)启用.

    [2026-10-16] 新增 `main` 字段 = 本行预测**由哪套主推演方法产生**。
    为什么必须记（时间敏感，错过就永久丢失）：
      obos_core [C4] 的 DM 门控会自动切换主推演，线上实测 6 周内切了 3~6 次
      （combo ↔ combo_mkt）。而两法的指标天生差一截（方向 0.665 vs 0.675、
      MAE 15.91 vs 16.78），所以"这批预测准不准"若不知道用的哪套方法，
      复核出问题也无法归因，只能看到一团混合平均数。首批快照 2026-09-04 建档、
      30 交易日后成熟（约 2026-10 下旬）—— **过期再补就只能永远缺这一段**。
      与 model_metrics_log 的 `main` 字段对齐（那边早就有，这边漏了）。
      旧行没有该字段，读取方必须容忍（按"未标注"分组），不得因此判契约破损。
    """
    if os.path.exists(path):
        _max_asof = None
        with open(path, encoding="utf-8") as f:
            for line in f:
                # [2026-11-20] R11/B1 PIT 回写防护需要日志**最大** asof —— 因此必须逐行
                #   解析。不能沿用幂等检查的"裸日期子串预筛 + 不匹配即 continue"：
                #   那会把不含当前 asof 的行全部跳过, 最大值永远算不出来(反演测试 I
                #   实证防护静默失效)。日志千行量级 × CI 每日 ≤48 次, 逐行解析成本可忽略。
                try:
                    _d = json.loads(line).get("asof")
                except ValueError:
                    continue
                if not _d:
                    continue
                if _d == asof:
                    return  # 当日已记录, 幂等
                if _max_asof is None or _d > _max_asof:
                    _max_asof = _d
        # [2026-11-20] R11/B1 PIT 回写防护 —— 故障注入实证的洞: 用旧快照本地实跑
        #   compute.py 时 asof 会退回历史日期(实测 2026-08-26 的"事后预测"被成功
        #   追加进日志, 且混入成熟样本污染真样本外对账)。预测日志的全部价值在于
        #   "当时写下、事后不能改", 允许回写历史日期等于允许伪造证据链。
        #   CI 正常路径 asof 永远 >= 日志最大值, 此防护不触发; 只有数据回退的
        #   异常运行才会被拦下。拒绝写入而非报错退出 —— 不让污染阻断 CI 主流程。
        if _max_asof and asof < _max_asof:
            print("::warning::[PIT 防护] 拒绝回写历史预测: asof=%s < 日志最大 asof=%s"
                  "(数据回退? 请核对取数源, 历史日期的预测属事后伪造, 不得入日志)"
                  % (asof, _max_asof), flush=True)
            return
    lines = []
    for ind in industries:
        fc = ind.get("forecast") or {}
        md, lo, hi = fc.get("median"), fc.get("p25"), fc.get("p75")
        if not md or not lo or not hi:
            continue
        lines.append(json.dumps({
            "asof": asof, "main": main, "code": ind["code"], "name": ind.get("name"),
            "s": ind.get("cur_score"), "state": ind.get("state"),
            "med": round(float(md[-1]), 2),
            "lo": round(float(lo[-1]), 2),
            "hi": round(float(hi[-1]), 2),
            "p_up": fc.get("p_up"),
        }, ensure_ascii=False, separators=(",", ":")))
    if lines:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print("prediction log appended: %d industries @ %s (→%s)"
              % (len(lines), asof, path))


def append_metrics_log(asof, out):
    """按 asof 幂等追加模型指标快照(JSON Lines, 每个交易日一行)。

    幂等判据与 append_prediction_log 同款: **裸日期子串预筛 + 解析确认**。
    别改成前缀匹配(与 json.dumps 的键顺序耦合)或 '"asof":"%s"'(与 separators 耦合)——
    CI 一天最多跑 48 次, 幂等一旦静默失效就会同日重复追加, 漂移序列被重复样本带偏。
    """
    if os.path.exists(MET_LOG):
        _max_asof = None
        with open(MET_LOG, encoding="utf-8") as f:
            for line in f:
                # [2026-11-20] R11/B1 同款逐行解析(与 append_prediction_log 同型洞、
                #   同一修法: 子串预筛会跳过不含当前日期的行, 防护静默失效)。
                try:
                    _d = json.loads(line).get("asof")
                except ValueError:
                    continue
                if not _d:
                    continue
                if _d == asof:
                    return  # 当日已记录, 幂等
                if _max_asof is None or _d > _max_asof:
                    _max_asof = _d
        # [2026-11-20] R11/B1 同款 PIT 回写防护 —— 漂移日志被历史行污染会让
        #   "漂移监控"读到假序列, 同类问题一次扫净。
        if _max_asof and asof < _max_asof:
            print("::warning::[PIT 防护] 拒绝回写历史指标: asof=%s < 日志最大 asof=%s"
                  % (asof, _max_asof), flush=True)
            return
    bt = out.get("backtest") or {}
    main = bt.get("main_method") or "-"
    mm = bt.get(main) or {}
    pc = bt.get("p_up_calib") or {}
    mk = out.get("market") or {}
    w = out.get("weights") or {}
    rec = {
        "asof": asof, "main": main,
        "dir_acc": mm.get("dir_acc"), "block_t": mm.get("block_t"), "block_p": mm.get("block_p"),
        "p_up_auc": bt.get("p_up_auc"), "brier": pc.get("brier_raw"),
        "mae": mm.get("mae_end"), "rmse": mm.get("rmse_path"),
        "cov_raw": mm.get("coverage_raw"), "cov_cal": mm.get("coverage_cal"),
        "n": mm.get("n"), "n_ind": len(out.get("industries") or []),
        "mkt_state": mk.get("state"), "mkt_score": mk.get("cur_score"),
        "lam": w.get("lam"), "pit_jump_max": w.get("pit_jump_max"),
    }
    with open(MET_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
    print("model metrics log appended: %s (main=%s dir=%s auc=%s) -> %s"
          % (asof, main, rec["dir_acc"], rec["p_up_auc"], MET_LOG), flush=True)


# ---------------- 数据质量门禁 ----------------
# [2026-10-16] 二级管线「指数口径真空期」显式白名单。
#   背景: compute.quality_gate 在二级模式(relax_prefix_vacuum=True)下会豁免"前段缺失"
#   形态, 原判据纯看形态。而东方财富 push2his 对申万行业代码支持残缺, 31 个一级行业里
#   15 个返回 EMPTY, 能返回的 16 个里只有 5 个是完整 1300 条(其余短至 68 条) ——
#   它吐出的截短序列与「指数改版真空期」指纹【同构】, 故障注入实测可让门禁在
#   cover=1.00000 / issues=空 的情况下放行缺 424 个交易日的行业。
#   故改为显式登记: 只有列在这里、且实际起点与登记值完全一致的行业才允许豁免。
#   新增条目的流程 = 先看到 FAIL(门禁会点名该行业起点晚于基准) -> 人工核实它确实是
#   指数编制口径变更所致(而非取数/回退源问题) -> 再把 (代码, 端点日期) 登记进来。
#   ⚠️ 别为了"让 CI 变绿"而往这里加东西 —— 那正是本白名单要防的事。
SUB_VACUUM_WHITELIST = {
    # 铁路公路: 申万 2021 版行业分类自 2021-12-13 起按现口径每日发布, 此前无数据。
    # 该行业在二级链路(109 个)中, 一级链路不存在此码。
    # "from" = 该行业在【基准日期范围内】的首个有效交易日(等价于产物里的 valid_from)。
    #   不要写成整条 K 线序列的起点 —— 腾讯按条数取 1300 条时会把 2013~2014 的老指数
    #   尾巴一并带回来, 整条序列起点是 2013-09-17, 两者不是一回事。
    "pt01801179": {"from": "2021-12-13",
                   "note": "申万2021版口径自 2021-12-13 生效, 此前无该指数日线"},
}


def quality_gate(raw, bdates, bclose, expect_n=31, relax_prefix_vacuum=False):
    issues = []
    n_ind = len(raw)
    n_dt = len(bdates)
    bset = set(bdates)
    miss = dup = zero_c = zero_v = unsorted = 0
    # [2026-09-05] asof 日(=基准最后一日)无收盘数据的行业数。
    #   asof 取自基准而非行业数据本身, 若行业整体滞后一天(数据源延迟), 看板会宣称一个
    #   自己根本没有数据的截止日, 且 daily.yml 的 freshness gate 会误判"已含最新交易日"
    #   而不再重试 —— 双重说谎。故单独统计, 整体缺失时按致命处理。
    miss_last = 0
    miss_last_codes = []
    # [2026-09-30] 系统性平线检测(集合竞价/未落定K线残留): 行业指数由几十只成分股加权,
    #   真实交易日"开=收=高=低"在数学上不可能; 数据源在竞价/盘中窗口返回的占位行恰是
    #   这种平线且量<前日5%(09-30 实测 235,771 vs 前日 23,546,500 = 1.0%)。
    #   fetch 层已有时间判据剔除(16:00 前的当天bar), 这里是第二道防线
    #   (防时钟错位/手动触发/源端盘后仍返回竞价残留)。过半行业命中 => fatal。
    flat_last = 0
    flat_last_codes = []
    spans = []
    # [2026-10-16] 空序列计数。见下方 spans 处的说明：本函数是质量判定的最后一道，
    #   对"某来源返回空/极短序列"必须给出结论(FAIL)，不能自己先抛 IndexError。
    empty_series = 0
    empty_codes = []
    fq_keys = set()
    vacuum = {}  # [2026-09-03 二级模式] 指数口径真空期: 缺失全部集中在"连续有效段起点"之前
    # [2026-10-16] 形态像真空期但不在白名单的行业(见下方判据) —— 单独收集以便点名披露。
    vacuum_rejected = []
    for code, v in raw.items():
        fq_keys.add(v.get("fq_key") or "unknown")
        rows = v["rows"]
        ds = [r[0] for r in rows]
        cmap = {r[0]: r[2] for r in rows}
        if len(rows) >= 2:
            try:
                _o, _c, _h, _l = (float(rows[-1][1]), float(rows[-1][2]),
                                  float(rows[-1][3]), float(rows[-1][4]))
                _vol, _pvol = float(rows[-1][5]), float(rows[-2][5])
                if _o == _c == _h == _l and _pvol > 0 and _vol < _pvol * 0.05:
                    flat_last += 1
                    flat_last_codes.append(v.get("name") or code)
            except (TypeError, ValueError):
                pass
        n_miss_code = sum(1 for d in bdates if d not in cmap)
        if relax_prefix_vacuum and n_miss_code:
            # 判据: 最后一个缺失日之后全有(连续有效段), 且该段 >= 60% 全程 ->
            # 缺失是"指数尚未按现口径每日发布"的历史真空(如 801179 铁路公路, 申万2021版
            # 2021-12-13 生效), 非取数故障. 真空期不计入 miss(指标/回测对 None 天然兼容),
            # 单独如实披露. 中间有洞或近期缺失仍按真实缺失处理.
            #
            # [2026-10-16] 重大修正: 形态判据不够, 必须叠加【显式白名单】。
            #   故障注入实测(见 /tmp 复算, 结论已写入 test_pit_invariants.py):
            #     · 一级模式(relax=False) 1 个行业缺 41 个交易日即 FAIL —— 兜得住。
            #     · 二级模式(relax=True) 1 个行业截短到 1227/1076/951/876 条时
            #       status=PASS / cover=1.00000 / miss=0 / issues=空, 缺失被原样
            #       记成"合法真空期"; 连 15 个行业同时截短也照样 PASS。
            #   为什么形态判据分不开: 东方财富 push2his 对申万代码支持残缺, 返回的
            #   恰好是"前段缺失、后段连续、有效段够长"的截短序列 —— 与指数口径真空期
            #   【指纹同构】。而本项目行业链路是"腾讯(主) → 腾讯备用接入点 → 东财"
            #   三源回退: 腾讯一旦故障, 回退到的正是这种序列, 门禁会亲口宣布
            #   "完全对齐、无问题", 于是基于短一截的 PIT 窗口算出的分数被发布上线。
            #   区分两者的唯一可靠证据是【它是不是本来就晚】—— 这是先验事实, 不是
            #   能从单份数据里推断出来的形态。故改为白名单: 合法真空期必须显式登记,
            #   白名单外的晚起点一律按取数故障处理(FAIL), 由人工确认后再登记。
            #   显式优于隐式: 宁可让人看一眼, 也不要让看板悄悄说谎。
            wl = SUB_VACUUM_WHITELIST.get(code)
            has = [d in cmap for d in bdates]
            last_miss_idx = max(i for i, h in enumerate(has) if not h)
            shape_ok = (all(has[last_miss_idx + 1:])
                        and (n_dt - last_miss_idx - 1) >= int(n_dt * 0.6))
            # ⚠️ 登记值比对必须用「基准范围内的首个有效交易日」，不是该行业整条序列的
            #   起点 ds[0] —— 两者常不相等。实测 pt01801179 的 1300 条是
            #   「2013-09-17~2014-04-10 的老指数尾巴(134 条) + 断档 2804 天 +
            #     2021-12-13 起新口径(1166 条)」, ds[0] 是 2013-09-17, 而它在基准
            #   范围内的首个有效日才是 2021-12-13。用 ds[0] 比对会让真实生产数据
            #   永远不匹配 -> 把合法的真空期行业打成 FAIL -> CI 全红。
            valid_from = bdates[last_miss_idx + 1] if last_miss_idx + 1 < n_dt else None
            if wl and valid_from == wl["from"] and shape_ok:
                vacuum[code] = {"name": v.get("name"), "cells": n_miss_code,
                                "valid_from": valid_from}
                n_miss_code = 0
            elif shape_ok and ds:
                # 形态像真空期, 但未登记白名单(或首个有效日与登记值不符) —— 这正是
                # "回退源截短历史"的指纹。不豁免, 如实计入 miss, 并在 issues 里点名。
                vacuum_rejected.append((v.get("name") or code, valid_from))
        miss += n_miss_code
        if bdates[-1] not in cmap:
            miss_last += 1
            miss_last_codes.append(v.get("name") or code)
        dup += len(ds) - len(set(ds))
        zero_c += sum(1 for r in rows if r[2] is None or r[2] <= 0)
        zero_v += sum(1 for r in rows if r[5] is None or r[5] < 0)
        if ds != sorted(ds):
            unsorted += 1
        # [2026-10-16] 空序列防护 + 起点极差披露。
        #   原实现无条件 spans.append((ds[0], ds[-1], len(ds)))，遇上空 rows 直接
        #   IndexError —— 故障注入(15 个行业全空，即东财对申万代码大面积返回 EMPTY 的
        #   形态)实测让门禁【崩溃】而不是给出 FAIL。现实中 fetch 层用 len<1000 拦住了
        #   这条路，但那是"靠上游"；本函数是质量判定的最后一道，不能自己先炸。
        #   同时 spans 原先是只写不读的死变量 —— 这里让它真正参与产出(起点极差)，
        #   因为"某个行业的历史起点比别人晚几个月"正是回退源污染的指纹。
        if ds:
            spans.append((ds[0], ds[-1], len(ds)))
        else:
            empty_series += 1
            empty_codes.append(v.get("name") or code)
    if len(bdates) != len(bset):
        issues.append("基准日期存在重复")
    if bdates != sorted(bdates):
        issues.append("基准日期未升序")
    if miss:
        issues.append("行业与基准日期对齐缺失 %d 个单元" % miss)
    if vacuum_rejected:
        issues.append("疑似取数回退源截短历史(缺失集中于前段、形态像口径真空期但未登记)：%s "
                      "—— 若确属指数编制口径变更，请把该行业登记进 compute.SUB_VACUUM_WHITELIST；"
                      "否则视为取数故障，不要绕过"
                      % "、".join("%s(起%s)" % t for t in sorted(vacuum_rejected)[:6]))
    if dup:
        issues.append("行业K线存在重复日期 %d 条" % dup)
    if zero_c:
        issues.append("非正收盘价 %d 条" % zero_c)
    if unsorted:
        issues.append("%d 个行业K线未按日期升序" % unsorted)
    if n_ind != expect_n:
        issues.append("行业数 %d != %d" % (n_ind, expect_n))
    if empty_series:
        issues.append("空K线序列的行业 %d 个: %s"
                      % (empty_series, "、".join(sorted(empty_codes)[:8])
                         + ("等" if empty_series > 8 else "")))
    # [2026-09-04] lag 判定必须用北京时间: GitHub Actions runner 是 UTC, 若用 date.today()
    # (进程本地时区), 在北京 23:00-次日 08:00 (UTC 15:00-24:00) 运行的 CI 会把"今日收盘"
    # 误判成滞后 1 天, 披露失真。统一按 UTC+8 取"今天"。
    _bj = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date()
    lag_days = (_bj - datetime.date.fromisoformat(bdates[-1])).days
    # [2026-10-08] 故障判据改用「缺失的交易日数」，不再用自然日差 —— 自然日差在长假
    #   必然误报：2026 国庆休市 7 天，asof 合法地停在 09-30，自然日差一路涨到 6~8 天，
    #   旧判据(lag_days > 5)会持续报"数据滞后 N 天"，而前端 qNote 会把它渲染成
    #   "发现 1 项问题"，把"休市"说成"故障"。交易日口径下长假缺失数 = 0（没有交易日可缺）。
    #   阈值 2 而非 1：交易日 16:00 后当天 K 线可能尚未发布（缺失 1 个属正常抖动）。
    #   lag_days 字段本身保留自然日语义（前端"数据滞后 N 日"展示口径不变，数值真实）。
    miss_td = missing_trade_days(bdates[-1], datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=8))))
    if miss_td >= 2:
        issues.append("连续缺失 %d 个交易日的数据（最后数据日 %s）" % (miss_td, bdates[-1]))
    # [日历过期预警] 预测窗口若超出交易日历覆盖年份，future_trade_dates 只会排除周末，
    # 真实节假日会被误当作交易日 -> 预测日期系统性错位。
    # 这里只追加 issue(=> WARN)，绝不 FAIL —— 绝不能因日历没及时更新而阻断每日更新。
    fc_last = ""
    try:
        fd = future_trade_dates(bdates[-1], HORIZON)
        if fd:
            fc_last = fd[-1]
    except Exception:
        fc_last = ""
    # [2026-09-05] 阈值必须用 CAL_FULL_UNTIL(官方安排完整的年份末), 不能用 CAL_COVER_UNTIL。
    #   后者由 max(HOLIDAYS 里的年份) 推导 —— HOLIDAYS_2027 只要塞了元旦/劳动/国庆这 13 天,
    #   CAL_COVER_UNTIL 就变成 2027-12-31, 于是"日历覆盖到 2027 年底", 预警要等到
    #   asof > 2027-11 才触发。可 2027 年缺的是春节/清明/端午/中秋, 预测窗口从
    #   asof≈2026-11-16 起就会跨进 2027 年并撞上这些缺失 —— 预警整整晚一年, 等于没有。
    #   CAL_FULL_UNTIL 是"官方安排已确定的年份末", 才对应"此后只剩元旦/劳动/国庆固定段"。
    if fc_last and fc_last > CAL_FULL_UNTIL:
        issues.append("预测窗口(%s)超出官方日历完整覆盖(%s)：此后年份仅含元旦/劳动节/国庆固定段，"
                      "春节/清明/端午/中秋会被当作交易日，预测日期系统性错位，"
                      "请补全 trading_calendar.py 的 HOLIDAYS_BY_YEAR 表" % (fc_last, CAL_FULL_UNTIL))
    # [2026-10-16] 与上面那条互补，且**互斥**（同一件事不能计两次，否则"发现 2 项问题"会虚高）：
    #   上面判的是「交付的预测日期是否会错位」—— 依赖 HORIZON 长度，是间接代理；
    #   这里判的是「CI 判据拿"今天"去比假日表会不会错」—— 与致灾路径一一对应的直接判据。
    #   2027 春节（2 月）就是活例子：那时 fc_last 还不一定越界，但 CI 已经开始把
    #   02-08~02-12 这些不存在的交易日当成"应到值"，重演 2026 国庆的误报/重建/红标。
    #   注：文案里刻意写出"改哪个文件"—— 假日表从 obos_core 迁到 trading_calendar.py 后，
    #   旧文案仍指 obos_core.HOLIDAYS_20XX，照着改会改错地方（本轮修复即此）。
    _lead = official_coverage_lead()
    if _lead < 0:
        issues.append("交易日历官方覆盖已于 %s 到期(距今 %d 天)：此后只能判周末，"
                      "春节/清明/端午/中秋会被当作交易日，CI 会把不存在的交易日当成应到值 -> "
                      "误报漏更并反复补跑(2026 国庆同类故障)。请补全 trading_calendar.py 的 "
                      "HOLIDAYS_BY_YEAR[%d] 并把 official 置为 True"
                      % (CAL_FULL_UNTIL, -_lead, int(CAL_FULL_UNTIL[:4]) + 1))
    # [A5] 复权口径断言: 复权序列会随未来除权事件整体重算历史 -> 历史指标不可复现(违背 PIT)
    bad_fq = sorted(k for k in fq_keys if k not in ("day", "unknown"))
    if bad_fq:
        issues.append("检测到复权序列 %s: 复权价会随未来除权事件重算历史, 历史指标不可复现" % ",".join(bad_fq))
    # [2026-09-05] asof 日无数据的行业: 看板会宣称一个自己没有数据的截止日。
    #   整体缺失 = 数据源整体延迟(重试可解) -> 按致命处理, 让 daily.yml 失败并 30 分钟后重试;
    #   个别缺失 = 该行业可能已停止发布(重试无解) -> 只点名披露, 不因此阻断整条流水线
    #   (否则一个停更的行业会让看板永久无法更新, 比披露出来更糟)。
    if miss_last and miss_last == n_ind:
        issues.append("全部 %d 个行业在 asof 日(%s) 无收盘数据：行业数据整体滞后于基准，"
                      "若按此发布，宣称的截止日与实际数据不符，且会被误判为已最新而停止重试"
                      % (miss_last, bdates[-1]))
    elif miss_last:
        issues.append("%d 个行业在 asof 日(%s) 无收盘数据(可能已停止发布)，其分数止于前一交易日：%s"
                      % (miss_last, bdates[-1], "、".join(sorted(miss_last_codes)[:8])
                         + ("等" if miss_last > 8 else "")))
    if flat_last:
        issues.append("%d 个行业末行为平线且量<前日5%%(未落定K线特征，疑竞价/盘中残留)：%s"
                      % (flat_last, "、".join(sorted(flat_last_codes)[:8])
                         + ("等" if flat_last > 8 else "")))
    cover = 1.0 - (miss / float(n_ind * n_dt)) if n_ind * n_dt else 0.0
    # [2026-09-05] 结构性/口径性问题必须 FAIL —— 它们不是"数据脏了一点"，而是"看板在说谎"：
    #   行业数残缺、复权口径污染(PIT 不可复现)、asof 日整体无数据。
    #   旧公式只把 dup / 零值 / 乱序 当 FAIL，这三类因此全部落进 WARN；而 WARN 不阻断部署
    #   （门禁只在 FAIL 时 SystemExit），等于这三条防御形同虚设。受控注入实测确认：
    #   26/31 行业、fq_key=qfq、全行业缺末日 三种故障注入后均为 WARN 放行。
    # [2026-09-30] fatal 追加: 系统性未落定平线(过半行业) —— 平线冒充收盘价发布后,
    #   asof 会变成当天, freshness gate 误判"已最新"而停止重试, 平线挂一整天。
    # [2026-10-21] 基准序列条数不得被静默截短。
    #   fetch 层已用 fetch_common.MIN_BARS 拦接口返回过短; 这里拦的是【另一条路径】——
    #   仓库里入库的 data/benchmark.json 是历史快照, 或某人手工替换了数据文件。
    #   后果不是崩溃而是"算完、格式正常、数字是错的": PIT 扩张阈值 expanding_quantile()
    #   从序列首个有效点起累积, 起点后移会改写全部历史阈值与 state 分档。
    #   实测(丢最前 K 个有效 score 后重算 OB/OS 阈值): K=40 -> 阈值最大偏 10.2 分、
    #   0.98% 的时点分档翻转; 而 score 自身前 144 个索引是预热期, 少 1~2 条无害。
    short_bars = n_dt < MIN_BARS
    if short_bars:
        issues.append("基准仅 %d 个交易日(< 契约下限 %d)：序列起点被截短会改写 PIT 扩张阈值"
                      "与历史 state 分档，且不会报错。请重跑 fetch_benchmark.py"
                      % (n_dt, MIN_BARS))
    fatal = bool(dup or zero_c or unsorted or n_ind != expect_n or bad_fq
                 or (miss_last and miss_last == n_ind)
                 or flat_last * 2 > n_ind
                 or empty_series
                 or short_bars
                 # [2026-10-16] "形态像口径真空期但未登记"不是"数据脏了一点"，而是
                 #   "很可能已回退到残缺源"。它必须 FAIL，不能只靠 cover>0.999 的容差
                 #   落进 WARN —— 该容差随行业数放大: 一级 31 个 -> 缺<=40 天放行,
                 #   二级 109 个 -> 缺<=141 天放行, 而东财实测最轻的残缺恰是 73 天,
                 #   正好落在二级的容差里(修复前实测 C1227 仅 WARN)。
                 or bool(vacuum_rejected))
    # [2026-10-16] 各行业历史起点的极差。回退源污染(某源只返回近几个月的K线)会让
    #   少数行业的起点晚别人几个月, 而 n_dates / span 都取自【基准】, 看不出来 ——
    #   这个字段是那条路径唯一的可见指纹。仅披露, 不设阈值判据: 二级管线的
    #   指数口径真空期(如 801179 铁路公路 2021-12-13 才按现口径发布)属合法晚起点，
    #   一刀切 FAIL 会误伤, 故交由 prefix_vacuum / missing_cells 各自表述。
    span_start_min = min(s[0] for s in spans) if spans else None
    span_start_max = max(s[0] for s in spans) if spans else None
    return {
        "n_industries": n_ind, "n_dates": n_dt,
        "span": [bdates[0], bdates[-1]],
        "span_start_min": span_start_min, "span_start_max": span_start_max,
        "empty_series": empty_series,
        "align_coverage": round(cover, 5),
        "missing_cells": miss, "dup_dates": dup,
        "missing_last_day": miss_last,
        "flat_last_day": flat_last,
        "prefix_vacuum": vacuum,
        "nonpositive_close": zero_c, "negative_volume": zero_v,
        "unsorted_industries": unsorted,
        "lag_days": lag_days,
        # [2026-10-08] 与 lag_days 并列披露：自然日差(展示口径) vs 缺失交易日数(故障口径)。
        # 两者在长假会明显分叉（自然日 6~8 天 / 交易日 0 天），同时可见即可自证"休市≠漏更"。
        "missing_trade_days": miss_td,
        "price_basis": "/".join(sorted(fq_keys)),
        "calendar_official_until": CAL_FULL_UNTIL,
        "calendar_cover_until": CAL_COVER_UNTIL,
        "forecast_last_date": fc_last,
        "issues": issues,
        # fatal 见上方说明：结构性/口径性问题一律 FAIL，不再降级为可被部署的 WARN。
        "status": "PASS" if not issues else ("WARN" if cover > 0.999 and not fatal else "FAIL"),
    }


# ---------------- 辅助 ----------------
def ret(closes, n):
    if len(closes) <= n or closes[-1] is None or closes[-1 - n] in (None, 0):
        return None
    return round((closes[-1] / closes[-1 - n] - 1) * 100, 2)


def vol_ratio_state(vol):
    """[H7] 基准均量剔除当日, 避免自我污染"""
    if not vol or vol[-1] is None:
        return None, "-"
    cur = vol[-1]
    prev = [x for x in vol[:-1] if isinstance(x, (int, float)) and x > 0]
    if not isinstance(cur, (int, float)) or cur <= 0 or len(prev) < VOL_WIN:
        return None, "-"
    ma_prev = sum(prev[-VOL_WIN:]) / VOL_WIN
    if not ma_prev:
        return None, "-"
    r = round(cur / ma_prev, 2)
    return r, ("放量" if r >= 1.5 else ("缩量" if r <= 0.7 else "平量"))


def daily_returns(close):
    out = []
    for i in range(len(close)):
        if i == 0 or close[i] is None or close[i - 1] in (None, 0):
            out.append(None)
        else:
            out.append(close[i] / close[i - 1] - 1)
    return out


def corr_matrix(rets_list):
    N = len(rets_list)
    C = [[0.0] * N for _ in range(N)]
    for i in range(N):
        for j in range(i + 1, N):
            pair = [(rets_list[i][k], rets_list[j][k]) for k in range(len(rets_list[i]))
                    if rets_list[i][k] is not None and rets_list[j][k] is not None]
            if len(pair) < 60:
                continue
            va = [p[0] for p in pair]
            vb = [p[1] for p in pair]
            m1 = sum(va) / len(va)
            m2 = sum(vb) / len(vb)
            num = sum((va[k] - m1) * (vb[k] - m2) for k in range(len(va)))
            d1 = sum((x - m1) ** 2 for x in va) ** 0.5
            d2 = sum((x - m2) ** 2 for x in vb) ** 0.5
            v = num / (d1 * d2) if d1 and d2 else 0.0
            C[i][j] = C[j][i] = round(max(-1.0, min(1.0, v)), 3)
    return C


def hclust(C):
    N = len(C)
    nodes = [{"members": [i], "left": None, "right": None, "height": 0.0, "is_leaf": True} for i in range(N)]
    D = {}
    for i in range(N):
        for j in range(i + 1, N):
            D[(i, j)] = 1.0 - C[i][j]

    def dist(a, b):
        s = 0.0
        c = 0
        for x in a["members"]:
            for y in b["members"]:
                i, j = (x, y) if x < y else (y, x)
                s += D.get((i, j), 0.0)
                c += 1
        return s / c if c else 1.0

    while len(nodes) > 1:
        bi = bj = None
        bd = 1e18
        for a in range(len(nodes)):
            for b in range(a + 1, len(nodes)):
                dd = dist(nodes[a], nodes[b])
                if dd < bd:
                    bd, bi, bj = dd, a, b
        na, nb = nodes[bi], nodes[bj]
        new = {"members": na["members"] + nb["members"], "left": na, "right": nb,
               "height": bd, "is_leaf": False}
        nodes = [nodes[k] for k in range(len(nodes)) if k not in (bi, bj)]
        nodes.append(new)
    return nodes[0]


def dendro_layout(root):
    leaf_pos = {}
    counter = [0]

    def assign(node):
        if node["is_leaf"]:
            p = counter[0]
            counter[0] += 1
            leaf_pos[id(node)] = p
            return p
        lp = assign(node["left"])
        rp = assign(node["right"])
        node["x"] = (lp + rp) / 2.0
        node["xl"], node["xr"] = lp, rp
        return node["x"]

    assign(root)
    order = [0] * counter[0]

    def place(node):
        if node["is_leaf"]:
            order[leaf_pos[id(node)]] = node["members"][0]
            return
        place(node["left"])
        place(node["right"])

    place(root)
    segs = []

    def collect(node):
        if node["is_leaf"]:
            return
        segs.append({"lx": node["xl"], "lh": node["left"]["height"],
                     "rx": node["xr"], "rh": node["right"]["height"], "h": node["height"]})
        collect(node["left"])
        collect(node["right"])

    collect(root)
    return order, segs


def cut_k(node, K):
    internal = []

    def collect(n):
        if not n["is_leaf"]:
            internal.append(n)
            collect(n["left"])
            collect(n["right"])

    collect(node)
    hs = sorted((n["height"] for n in internal), reverse=True)
    if K - 1 >= len(hs):
        thr = -1.0
    else:
        hi = hs[K - 1]
        lo = hs[K] if K < len(hs) else 0.0
        thr = (hi + lo) / 2.0
    keep = set(id(n) for n in internal if n["height"] > thr)

    def cut(n):
        if n["is_leaf"]:
            return [[n["members"][0]]]
        if id(n) in keep:
            return cut(n["left"]) + cut(n["right"])
        return [n["members"]]

    return cut(node)


def detect_divergence(close, score, win=120):
    n = len(close)
    if n < win * 2:
        return "none"
    p1, p2 = close[n - 2 * win:n - win], close[n - win:n]
    s1, s2 = score[n - 2 * win:n - win], score[n - win:n]

    def mn(a):
        v = [x for x in a if isinstance(x, (int, float))]
        return min(v) if v else None

    def mx(a):
        v = [x for x in a if isinstance(x, (int, float))]
        return max(v) if v else None

    pl1, pl2, ph1, ph2 = mn(p1), mn(p2), mx(p1), mx(p2)
    sl1, sl2, sh1, sh2 = mn(s1), mn(s2), mx(s1), mx(s2)
    if None not in (pl1, pl2, sl1, sl2) and pl2 < pl1 * 0.985 and sl2 > sl1 + 3:
        return "bullish"
    if None not in (ph1, ph2, sh1, sh2) and ph2 > ph1 * 1.015 and sh2 < sh1 - 3:
        return "bearish"
    return "none"


def r1(x):
    return round(x, 1) if isinstance(x, (int, float)) and math.isfinite(x) else None


def pit_lines(score):
    """按 PIT 扩张分位给出 (ob_series, os_series, ob_line, os_line, hot_line, cold_line)。

    [2026-09-12] 从行业循环里提取, 供"行业"与"市场(沪深300)"两条链路共用。
    理由: 加市场维度时若另抄一份阈值逻辑, 两条链路的"偏热/超买"边界迟早会漂移,
    用户就会在同一个页面上看到两套口径(行业说偏热、市场说中性, 而两者分数相同)。
    调用方传入的 score 必须是**全精度**序列(不是 r1 后的展示值)。
    """
    ob_s = expanding_quantile(score, OB_Q)
    os_s = expanding_quantile(score, OS_Q)
    hot_s = expanding_quantile(score, HOT_Q)
    cold_s = expanding_quantile(score, COLD_Q)
    # 偏热/偏冷边界同样走 PIT 分位(75/25), 而不是 (ob+os)/2 中点二分.
    # 中点二分会让"中性"档永远为空, 且普跌行情下 20+ 个行业全被压进"偏冷", 分档失去信息量.
    ob_line, os_line = ob_s[-1], os_s[-1]
    hot_line, cold_line = hot_s[-1], cold_s[-1]
    svals = [x for x in score if x is not None]
    if ob_line is None or os_line is None:
        ob_line = ob_line or (max(svals) if svals else 80)
        os_line = os_line or (min(svals) if svals else 20)
    if hot_line is None:
        hot_line = ob_line - (ob_line - os_line) * 0.25
    if cold_line is None:
        cold_line = os_line + (ob_line - os_line) * 0.25
    # 保证 os <= cold < hot <= ob, 避免样本不足期出现倒挂
    cold_line = min(max(cold_line, os_line), ob_line)
    hot_line = min(max(hot_line, cold_line), ob_line)
    return ob_s, os_s, ob_line, os_line, hot_line, cold_line


def state_of(cs, ob_line, os_line, hot_line, cold_line):
    """状态判定, 与上面四条线同源(同一份阈值 -> 同一个分档)。

    ⚠️ cs 必须传**全精度**值: 四条线由全精度序列算出, 若拿 r1 后的展示值来比,
    就会出现"分数 60.8 与偏热线 60.8 相等却被判成中性"这类自相矛盾(2026-09-09 血泪契约)。
    """
    if cs is None:
        return "-"
    if cs >= ob_line:
        return "超买"
    if cs <= os_line:
        return "超卖"
    if cs >= hot_line:
        return "偏热"
    if cs <= cold_line:
        return "偏冷"
    return "中性"


# ---------------- 主流程 ----------------
def main(sub_mode=False):
    # [2026-09-03] 二级行业模式: 同一条 PIT/回测/校准管线跑申万二级 109 个,
    # 输入 data/sub_klines.json(fetch_sub_data.py), 输出 data/sub_obos.json.
    # 数据源契约与一级完全一致(不复权日K/沪深300基准/同一套质量门禁),
    # 优化纪律(拉伸度 C11 启用、E2/E3 停用)自动继承.
    klines_file = "sub_klines.json" if sub_mode else "industry_klines.json"
    out_file = "sub_obos.json" if sub_mode else "industry_obos.json"
    expect_n = 109 if sub_mode else 31
    with open(os.path.join(BASE, "data", klines_file), encoding="utf-8") as f:
        raw = json.load(f)
    with open(os.path.join(BASE, "data", "benchmark.json"), encoding="utf-8") as f:
        hs = json.load(f)
    ref_dates = hs["dates"]
    bclose = hs["close"]
    bfq = hs.get("fq_key")  # [E] 基准复权口径(对齐行业 fq_key 透明度)
    asof = ref_dates[-1]
    n_t = len(ref_dates)

    quality = quality_gate(raw, ref_dates, bclose, expect_n=expect_n,
                           relax_prefix_vacuum=sub_mode)
    # [E] 跨基准一致性软告警: 基准前复权而行业未复权 -> rs_pct 相对强度跨基准偏估
    # [2026-09-05] 基准口径缺失时不能静默：data/benchmark.json 是入库的历史快照，
    #   仓库里那份没有 fq_key（字段是后来加的）。用它跑 compute 会让下面的跨基准一致性
    #   告警永远不可能触发（bfq=None 恒不等于 "qfq"）—— 防御形同虚设且毫无提示。
    if bfq is None:
        quality["issues"].append(
            "基准 benchmark.json 缺 fq_key 字段，无法核验跨基准复权口径一致性"
            "（多半用的是仓库内的历史快照，而非 fetch_benchmark.py 当次产物）")
        if quality["status"] == "PASS":
            quality["status"] = "WARN"
    if bfq == "qfq" and "day" in (quality.get("price_basis") or ""):
        quality["issues"].append(
            "基准沪深300为前复权(fq_key=qfq)，与行业未复权(day)口径不一致，rs_pct 相对强度将跨基准偏估")
        if quality["status"] == "PASS":
            quality["status"] = "WARN"
    quality["benchmark_fq_key"] = bfq  # [E] 基准复权口径透明度(持久化进 artifact, 供下游/审计核对)
    print("QUALITY:", json.dumps(quality, ensure_ascii=False))
    if quality["status"] == "FAIL":
        raise SystemExit("数据质量门禁 FAIL, 拒绝产出: %s" % quality["issues"])

    # 阶段1: 子指标
    base = []
    ind_meta = []
    closes_all = []
    for code, v in raw.items():
        cmap = {r[0]: r[2] for r in v["rows"]}
        vmap = {r[0]: r[5] for r in v["rows"]}
        close = [cmap.get(d) for d in ref_dates]
        vol = [vmap.get(d) for d in ref_dates]
        rs, p_close, p_bias = sub_indicators(close)
        rel = [close[i] / bclose[i] if (close[i] and bclose[i]) else None for i in range(n_t)]
        ind_meta.append({"rs": rs, "pos": p_close, "bias": p_bias})
        closes_all.append(close)
        base.append({"code": code, "name": v["name"], "sw": v.get("sw", code.replace("pt01", "")),
                     "parent": v.get("parent"), "n_constituents": v.get("n_constituents"),
                     "close": close, "vol": vol, "rs": rs,
                     "rs_pct": pct_rank_series(rel), "m200": ma(close, 200),
                     "rets": daily_returns(close)})

    # 阶段2: walk-forward IC 权重 (PIT, 非重叠采样)
    print("calibrating walk-forward IC weights ...", flush=True)
    segs = walkforward_weights(ind_meta, closes_all, n_t)
    ic_full = ic_on_range(ind_meta, closes_all, 60, n_t - 1)
    _, flip_full, lam_full, t_full = weights_from_ic(ic_full)
    w_now = segs[-1]["w"]
    flip_now = segs[-1]["flip"]
    w_hist = [{"from": ref_dates[min(s["start"], n_t - 1)], "w": s["w"], "lam": s["lam"]}
              for s in segs]
    print("weight windows: %d, latest=%s lam=%s" %
          (len(segs), json.dumps(w_now, ensure_ascii=False), segs[-1]["lam"]))

    for i, b in enumerate(base):
        b["score"] = make_score_pit(ind_meta[i]["rs"], ind_meta[i]["pos"],
                                    ind_meta[i]["bias"], segs, n_t, smooth=True)

    # [H9] 纯权重伪影: 固定当日指标值, 只把权重从 w[t-1] 换成 w[t] 产生的分数差.
    # 这样剔除了市场自身波动, 度量的完全是"重算日造成的历史读数被改写"的幅度.
    def _artifact(wpath, spath):
        js = []
        for t in range(1, n_t):
            dw = {k: wpath[t][k] - wpath[t - 1][k] for k in wpath[t]}
            ds = {k: spath[t][k] - spath[t - 1][k] for k in spath[t]}
            if all(abs(dw[k]) < 1e-12 for k in dw) and all(abs(ds[k]) < 1e-12 for k in ds):
                continue
            for i in range(len(base)):
                a, b_, c_ = ind_meta[i]["rs"][t], ind_meta[i]["pos"][t], ind_meta[i]["bias"][t]
                if None in (a, b_, c_):
                    continue
                x = {"rsi": a - 50.0, "pos": b_ - 50.0, "bias": c_ - 50.0}
                now = sum(wpath[t][k] * (50.0 + spath[t][k] * x[k]) for k in x)
                prev = sum(wpath[t - 1][k] * (50.0 + spath[t - 1][k] * x[k]) for k in x)
                js.append(abs(now - prev))
        if not js:
            return 0.0, 0.0
        return round(float(np.median(js)), 3), round(max(js), 2)

    keys_w = list(DEFAULT_W.keys())
    raw_w_path, raw_s_path = [], []
    _si = 0
    for t in range(n_t):
        while _si + 1 < len(segs) and segs[_si + 1]["start"] <= t:
            _si += 1
        if t < segs[0]["start"]:
            _w, _f = DEFAULT_W, {k: False for k in keys_w}
        else:
            _w, _f = segs[_si]["w"], segs[_si]["flip"]
        raw_w_path.append({k: float(_w.get(k, DEFAULT_W[k])) for k in keys_w})
        raw_s_path.append({k: (-1.0 if _f.get(k) else 1.0) for k in keys_w})
    sm_w_path, sm_s_path = pit_weight_path(segs, n_t)
    med_jump_raw, max_jump_raw = _artifact(raw_w_path, raw_s_path)
    med_jump, max_jump = _artifact(sm_w_path, sm_s_path)

    # 阶段3: 相关性聚类
    Cm = corr_matrix([b["rets"] for b in base])
    root = hclust(Cm)
    order_idx, dsegs = dendro_layout(root)
    groups_idx = cut_k(root, 6)
    cluster_data = {"order": [base[k]["code"] for k in order_idx],
                    "names": [base[k]["name"] for k in order_idx],
                    "segs": dsegs,
                    "corr": [[Cm[order_idx[i]][order_idx[j]] for j in range(len(order_idx))]
                             for i in range(len(order_idx))],
                    "groups": [[base[i]["code"] for i in g] for g in groups_idx],
                    "n_groups": len(groups_idx)}

    # 阶段4: score 矩阵 + 类比库
    # [C4] 市场因子分解: 行业分 = β·市场(沪深300)分 + 截距 + 特质残差.
    # 把市场分与各行业特质残差作为额外行并入 S, 使类比库能分别推演"系统性"与"特质"两路再重构.
    K = len(base)
    S = np.full((K, n_t), np.nan)
    for k, b in enumerate(base):
        for i, v in enumerate(b["score"]):
            if v is not None:
                S[k, i] = v
    m_rs, m_pos, m_bias = sub_indicators(bclose)
    mkt_score = np.array([x if x is not None else np.nan for x in
                          make_score_pit(m_rs, m_pos, m_bias, segs, n_t, smooth=True)], dtype=float)
    S2 = np.full((2 * K + 1, n_t), np.nan)
    for k in range(K):
        S2[k] = S[k]
    S2[K] = mkt_score
    beta_map = {}
    for k in range(K):
        a = S[k]; b = mkt_score
        msk = np.isfinite(a) & np.isfinite(b)
        if msk.sum() < 120:
            S2[K + 1 + k] = np.full(n_t, np.nan)
            beta_map[k] = (0.0, float(np.nanmean(a)) if msk.any() else 0.0)
        else:
            bv = b[msk] - np.nanmean(b[msk]); av = a[msk] - np.nanmean(a[msk])
            den = float(np.nansum(bv ** 2))
            beta = float(np.nansum(bv * av) / den) if den > 1e-12 else 0.0
            Cc = float(np.nanmean(a[msk])) - beta * float(np.nanmean(b[msk]))
            S2[K + 1 + k] = a - beta * b - Cc
            beta_map[k] = (beta, Cc)
    print("building analog libraries ...", flush=True)
    lib_ind = AnalogLib(S)  # [C4] 行业专属池(不含市场/残差行): 现有 combo/knn 预测不受影响, 避免池污染
    lib = AnalogLib(S2, mkt_idx=K, idio_of=lambda kk: K + 1 + kk, beta_map=beta_map)  # 含市场+特质残差, 仅供 combo_mkt 分解推演
    print("segments ind/mkt:", lib_ind.M, "/", lib.M, "| mkt_idx:", K, flush=True)

    # 阶段5: 无重叠回测 + 区间自动校准
    print("running walk-forward backtest (non-overlapping) ...", flush=True)
    bt, cals = run_backtest(S, lib_ind, lib_mkt=lib, dates=ref_dates, industry_rows=range(K))
    MAIN = bt.get("diag_on", "knn")          # [A6] 主推演方法(组合优先)
    _cm = cals.get(MAIN, {})
    cal = np.asarray(_cm.get("h", np.ones(HORIZON)), dtype=float)   # [A7] 逐步长
    cal_reg = _cm.get("reg", {})                                     # [A8] 分区乘子
    print("main forecaster:", MAIN, "| cal h1=%.3f h30=%.3f | reg=%s"
          % (float(cal[0]), float(cal[-1]), json.dumps(cal_reg)), flush=True)
    print("dm knn vs persist:", bt.get("dm_vs_baseline", {}).get("persist"), flush=True)
    print("dm combo vs knn  :", bt.get("dm_combo_vs_knn"), flush=True)
    print("dm combo vs persist:", bt.get("dm_combo_vs_persist"), flush=True)
    print("dm combo_mkt vs persist:", bt.get("dm_combo_mkt_vs_persist"), flush=True)
    print("worst year:", bt.get("worst_year"), "| year win rate:", bt.get("year_win_rate"), flush=True)
    print("cov diag worst:", (bt.get("cov_diag") or [{}])[0], flush=True)

    # [E2][E3] 深度回测产出的两套校准(全部由历史回测窗口拟合, PIT 安全) —— 2026-09-03 起仅诊断存档:
    #   pup_calib: p_up 分箱保序映射. 样本外 walk-forward 验证无一配置改善 -> 交付原始 p_up.
    #   mbias:     median 分区偏差. 样本外验证半量/全量平移均无改善(+0.34%/+2.52%) -> 交付原始 median.
    #   读取仅用于打印存档, 不再应用于主流程交付(详见下方交付段与 obos_core.py [E2][E3] 注).
    pup_calib = bt.get("p_up_calib")
    mbias = bt.get("median_bias")
    print("p_up calib:", json.dumps(pup_calib, ensure_ascii=False)[:200] if pup_calib else "none", flush=True)
    print("median bias:", json.dumps(mbias, ensure_ascii=False)[:240] if mbias else "none", flush=True)

    # 阶段6: PIT 阈值 / 状态 / 推演 / 量能
    t_last = n_t - 1
    industries = []
    # [2026-09-09] 与 industries 同序保存**未舍入**的 (cur_score, ob_line, os_line)。
    #   输出的 cur_score/阈值线都是 r1 (round 1 位), 而 state 是按全精度判的;
    #   若显著超买/超卖标签也拿舍入值去比, 就会出现"state=偏热 却标 显著超买"的自相矛盾
    #   (cur 与 ob 真值相差 <0.05 时, 舍入后可能相等甚至反向)。故此处留一份真值。
    raw_lines = []
    for k, b in enumerate(base):
        score = b["score"]
        # [2026-09-12] 阈值与分档统一走 pit_lines/state_of: 与下方"市场(沪深300)"块同一份实现,
        #   两条链路口径不可能分叉. 行为与提取前的内联版本逐字等价(A/B 已验证产物零差异).
        ob_s, os_s, ob_line, os_line, hot_line, cold_line = pit_lines(score)
        cs = score[-1]
        svals = [x for x in score if x is not None]
        state = state_of(cs, ob_line, os_line, hot_line, cold_line)
        if cs is not None and svals:
            p_ob = sum(1 for x in svals if x >= cs) / len(svals)
            p_os = sum(1 for x in svals if x <= cs) / len(svals)
            p_extreme, extreme_dir = min(p_ob, p_os), ("ob" if p_ob <= p_os else "os")
        else:
            p_extreme, extreme_dir = 1.0, "-"

        # [A7][A8] 交付带宽 = 逐步长系数 x 当前所处区间的乘子(区间由已知的当日分数决定, PIT 安全)
        ca = cal * cal_reg.get(regime_of(cs), 1.0)
        if MAIN == "combo":
            cb = base_combo(S, lib_ind, k, t_last)
            r0 = lib_ind.forecast(k, t_last)
            if cb is None:
                fc = None
            else:
                med0, q25_0, q75_0, pup0 = cb
                fc = {"median": med0,
                      "p25": np.clip(med0 - (med0 - q25_0) * ca, 0, 100),
                      "p75": np.clip(med0 + (q75_0 - med0) * ca, 0, 100),
                      "p_up": pup0,
                      "pool": (r0 or {}).get("pool", 0),
                      "n_used": (r0 or {}).get("n_used", 0)}
        elif MAIN == "combo_mkt":
            cb = base_combo_mkt(S, lib, k, t_last)
            r0 = lib.forecast(lib.idio_of(k), t_last, clip=False)
            if cb is None:
                fc = None
            else:
                med0, q25_0, q75_0, pup0 = cb
                fc = {"median": [r1(x) for x in med0],
                      "p25": [r1(x) for x in np.clip(med0 - (med0 - q25_0) * ca, 0, 100)],
                      "p75": [r1(x) for x in np.clip(med0 + (q75_0 - med0) * ca, 0, 100)],
                      "p_up": round(float(pup0), 3),
                      "pool": (r0 or {}).get("pool", 0),
                      "n_used": (r0 or {}).get("n_used", 0)}
        else:
            fc = lib.forecast(k, t_last, cal=ca)
        if fc is None:
            fdict = {"median": None, "p25": None, "p75": None, "pool": 0, "n_used": 0,
                     "p_up": None, "future_dates": future_trade_dates(asof, HORIZON)}
        else:
            # [E3][E2 停用(2026-09-03 样本外否决)] median 平移与 p_up isotonic 映射经 walk-forward
            # 滚动验证均无样本外改善(median MAE 16.927->16.985 +0.34%; p_up Brier 0.2003->0.2003~0.2274),
            # 样本内收益为拟合窗口假象 —— 偏差/概率-频率关系随市场 regime 漂移, 固定映射无法外推.
            # 故交付原始 median 与原始 p_up(AUC 排序能力不受影响), 两表仅存档诊断供审计.
            adj = 0.0
            pup = fc["p_up"]
            fdict = {"median": [r1(min(max(x + adj, 0), 100)) for x in fc["median"]],
                     "p25": [r1(min(max(x + adj, 0), 100)) for x in fc["p25"]],
                     "p75": [r1(min(max(x + adj, 0), 100)) for x in fc["p75"]],
                     "pool": fc["pool"], "n_used": fc["n_used"],
                     "p_up": round(pup, 3) if pup is not None else None,
                     "future_dates": future_trade_dates(asof, HORIZON)}
        above = (b["close"][-1] is not None and b["m200"][-1] is not None
                 and b["close"][-1] >= b["m200"][-1])
        vr, vst = vol_ratio_state(b["vol"])
        industries.append({
            "code": b["code"], "name": b["name"], "sw": b["sw"],
            "parent": b.get("parent"), "n_constituents": b.get("n_constituents"),
            "close": [round(c, 2) if c is not None else None for c in b["close"]],
            "vol": [round(x, 0) if isinstance(x, (int, float)) else None for x in b["vol"]],
            "score": [r1(x) for x in score],
            "rs_pct": [r1(x) for x in b["rs_pct"]],
            "rel_now": round(b["close"][-1] / bclose[-1], 4) if (b["close"][-1] and bclose[-1]) else None,
            "ma200": b["m200"], "above_ma200": above,
            "ob_line": r1(ob_line), "os_line": r1(os_line),
            "hot_line": r1(hot_line), "cold_line": r1(cold_line),
            "ob_series": [r1(x) for x in ob_s], "os_series": [r1(x) for x in os_s],
            "forecast": fdict,
            "cur_score": r1(cs), "cur_rsi": r1(b["rs"][-1]),
            "rs_pct_now": r1(b["rs_pct"][-1]),
            "p_extreme": round(p_extreme, 3), "extreme_dir": extreme_dir, "state": state,
            "chg5": r1(cs - score[-6]) if (len(score) > 5 and score[-6] is not None and cs is not None) else None,
            "ret20": ret(b["close"], 20), "ret60": ret(b["close"], 60), "ret250": ret(b["close"], 250),
            "vol_ratio": vr, "vol_state": vst, "valuation": None,
        })
        raw_lines.append((cs, ob_line, os_line))

    # FDR (BH) — 标准算法: 排序后从后往前累积 min。
    # 原实现从前往后累积 max，方向反了，导致 q 恒等于 1.0、显著标签永不触发。
    ps = [x["p_extreme"] for x in industries]
    order = sorted(range(len(industries)), key=lambda i: ps[i])
    m = len(industries)
    q = [1.0] * m
    prev = 1.0
    for rank in range(m - 1, -1, -1):
        prev = min(prev, ps[order[rank]] * m / (rank + 1))
        q[order[rank]] = min(prev, 1.0)
    for i, ind in enumerate(industries):
        ind["fdr_q"] = round(q[i], 3)
        sig = "-"
        # 用 raw_lines 的全精度值判定: 与 state 同源, 避免"舍入后越线、真值未越线"的矛盾标签
        cs_r, ob_r, os_r = raw_lines[i]
        if cs_r is not None and q[i] < 0.05:
            if ind["extreme_dir"] == "ob" and cs_r >= ob_r:
                sig = "显著超买"
            elif ind["extreme_dir"] == "os" and cs_r <= os_r:
                sig = "显著超卖"
        ind["sig"] = sig

    # 市场宽度
    breadth_pct, hot_cnt, cold_cnt, above_cnt = [], [], [], []
    for i in range(n_t):
        an = sum(1 for x in industries
                 if x["close"][i] is not None and x["ma200"][i] is not None and x["close"][i] >= x["ma200"][i])
        sc = [x["score"][i] for x in industries if x["score"][i] is not None]
        breadth_pct.append(round(an / len(industries) * 100, 1))
        hot_cnt.append(sum(1 for s in sc if s >= 65))
        cold_cnt.append(sum(1 for s in sc if s <= 35))
        above_cnt.append(an)

    # 综合信号 + 背离
    breadth_now = breadth_pct[-1] if breadth_pct else 50
    macro = max(0.0, (50 - breadth_now) / 100.0)
    bmap = {b["code"]: b for b in base}
    for ind in industries:
        b = bmap.get(ind["code"])
        ind["divergence"] = detect_divergence(b["close"], ind["score"]) if b else "none"
        cs = ind["cur_score"]
        if cs is None:
            ind.update({"opp_score": None, "risk_score": None, "sig_kind": "neutral",
                        "sig_label": "-", "sig_score": None})
            continue
        sig_b = 1.0 if ind["sig"] != "-" else 0.0
        # [2026-09-04] 量能方向翻转(深度回测 2021-04→2026-09 定界, 见 docs/deep_backtest2):
        # 原规则"缩量+偏冷=机会加分 / 放量+偏热=风险减分"与 31 行业 × 1301 日实测相反:
        #   深冷(<=20) 放量 → 20d 超额 +3.46%(胜率66%) vs 缩量 +0.46%(≈无反弹) vs 平量 +0.19%
        #   偏热(50-65) 放量 → +1.10% vs 缩量 -0.70%   (放量=资金活跃代理, 全分数段成立)
        # 综合信号据此修正: 放量超卖=资金进场确认(机会加分), 偏热缩量=滞涨(风险微加分)。
        # 系数 0.3→1.0: 原 vol 项仅 ±0.09 分, 远不足以影响"机会/风险"边界, 属死权重。
        vol_conf = 0.0
        if ind["vol_state"] == "放量" and cs < 50:
            vol_conf = 0.3
        elif ind["vol_state"] == "缩量" and cs > 50:
            vol_conf = -0.2
        rs_now = ind["rs_pct_now"]
        rs_opp = (50 - rs_now) / 100.0 if (rs_now is not None and cs < 50) else 0.0
        rs_risk = (rs_now - 50) / 100.0 if (rs_now is not None and cs > 50) else 0.0
        opp = max(0.0, 50 - cs) / 50.0 * (0.6 + 0.4 * sig_b) + vol_conf + rs_opp * 0.2 \
            + (macro * 0.1 if cs < 50 else 0)
        risk = max(0.0, cs - 50) / 50.0 * (0.6 + 0.4 * sig_b) - vol_conf + rs_risk * 0.2
        opp = max(0.0, min(1.0, opp))
        risk = max(0.0, min(1.0, risk))
        opp_s, risk_s = round(opp * 100), round(risk * 100)
        if cs <= 35:
            kind, s = "opportunity", opp_s
            label = "强机会" if s >= 70 else ("机会" if s >= 50 else "中性")
        elif cs >= 65:
            kind, s = "risk", risk_s
            label = "强风险" if s >= 70 else ("风险" if s >= 50 else "中性")
        else:
            kind, s, label = "neutral", max(opp_s, risk_s), "中性"
        ind.update({"opp_score": opp_s, "risk_score": risk_s, "sig_kind": kind,
                    "sig_label": label, "sig_score": s})

    industries.sort(key=lambda x: -(x["cur_score"] or 0))

    mm = bt.get(MAIN, {})
    pst = bt.get("persist", {})
    edge = None
    if mm.get("mae_end") and pst.get("mae_end"):
        edge = round((pst["mae_end"] - mm["mae_end"]) / pst["mae_end"] * 100, 1)
    # [2026-11-06] 方向优势必须扣掉「向历史均值回归」这一朴素基准再谈:
    #   分数是 RSI/位置/乖离的分位合成, 均值回复是它的内生性质, 所以 meanrev 基准
    #   天然能拿到同量级的方向准确率(2026-11-06 实测: 主推演 0.694, meanrev 0.706)。
    #   只报 dir_acc 与 50% 比, 等于把"分数会回归"当成"模型会预测"。此处落盘差值,
    #   结论与前端必须同时给出这两个数, 否则数字会被读成选行业能力。
    _mr = (bt.get("meanrev") or {}).get("dir_acc")
    bt["dir_acc_meanrev"] = _mr
    bt["dir_edge_vs_meanrev"] = (round(mm.get("dir_acc") - _mr, 3)
                                if (mm.get("dir_acc") is not None and _mr is not None) else None)
    # [2026-11-06] 经济含义: Δ 分数与未来超额收益的横截面 IC / 多空价差。
    #   方向准确率回答"分数往哪走", 这一项回答"钱往哪走" —— 两者可以完全脱钩。
    try:
        _fc_main = {"combo_mkt": lambda k, t: base_combo_mkt(S, lib, k, t),
                    "combo": lambda k, t: base_combo(S, lib_ind, k, t),
                    "knn": lambda k, t: (lambda r: None if r is None else
                                         (r["median"], r["p25"], r["p75"], r["p_up"]))(
                                             lib_ind.forecast(k, t))}.get(MAIN)
        if _fc_main is not None:
            bt["econ"] = econ_diag(S, _fc_main, [b["close"] for b in base], bclose,
                                   dates=ref_dates, industry_rows=range(K))
            print("econ diag:", json.dumps(bt["econ"], ensure_ascii=False), flush=True)
    except Exception as _e:      # 诊断失败不得拖垮主流程
        print("econ diag failed:", repr(_e), flush=True)
        bt["econ"] = {"error": repr(_e)[:120]}
    dmv = (bt.get("dm_%s_vs_persist" % MAIN) if MAIN in ("combo", "combo_mkt")
           else (bt.get("dm_vs_baseline", {}) or {}).get("persist")) or {}
    dp = dmv.get("dm_p")
    sig = "统计显著" if (dp is not None and dp < 0.05) else "统计上不显著"
    wy = bt.get("worst_year") or {}
    cd = (bt.get("cov_diag") or [{}])[0]
    bt["edge_pct"] = edge  # [B] 单源真值: 点位优势真实值写入 JSON, 前端不再硬编码 8.5%
    _auc = bt.get("p_up_auc")
    auc_txt = ("%.3f" % _auc) if isinstance(_auc, (int, float)) else "N/A"  # [D] 缺失显 N/A 而非 nan
    _pc = bt.get("p_up_calib") or {}
    _pb_raw = _pc.get("brier_raw")
    # [2026-09-03] 不再声称"已保序校准(Brier x->y)": isotonic 映射样本外无改善(见 obos_core [E2] 注),
    # 交付为原始概率. Brier raw 若可得则如实披露, 便于读者判断概率校准质量.
    # [2026-11-06] 结论必须自带三句"刹车", 否则数字会被读成它并不具备的能力:
    #   ① 与 50% 比是虚的, 与「向均值回归」基准比才是真的;
    #   ② coverage_cal 是样本内拟合值(恒≈50%), 留出覆盖率才是验证;
    #   ③ 方向准确率(分数往哪走)与经济价值(超额收益往哪走)是两件事。
    _mr = bt.get("dir_acc_meanrev")
    _edge_dir = bt.get("dir_edge_vs_meanrev")
    _econ = bt.get("econ") or {}
    _ht = (mm.get("coverage_holdout") or 0) * 100
    bt["conclusion"] = (
        "方向准确率 %.1f%%（块级 t 检验 p=%s，已按“%d行业同期算1块”消除横截面相关导致的显著性夸大），"
        "但“向历史均值回归”这一朴素基准同期为 %s%%，净优势 %s pp——即该准确率主要来自分数的内生回归，"
        "不是选行业能力。升温概率 AUC %s%s。点位误差比“持平”基线好 %s%%，Diebold-Mariano 块级检验 t=%s、p=%s，"
        "该点位优势%s。区间：折外覆盖率 %s%%（目标 50%%；“校准后”列是样本内拟合值，恒等于 50%%，不含验证信息）。"
        "经济含义：按预期分数变化买高卖低，未来 30 日超额收益的横截面 IC 均值 %s（t=%s），"
        "三分位多空 %s%%，%s——方向准确率不等于超额收益。"
        "稳健性：%d 个可比年份中 %s 年方向有效，最差年份 %s 仅 %.1f%%；"
        "条件覆盖最偏的一档是「%s」实测 %.1f%%（目标 50%%）。"
        % ((mm.get("dir_acc") or 0) * 100, mm.get("block_p"), expect_n,
           ("%.1f" % (_mr * 100)) if _mr is not None else "N/A",
           ("%+.1f" % (_edge_dir * 100)) if _edge_dir is not None else "-",
           auc_txt,
           (", Brier %.3f（概率未做后验映射，样本外验证无改善）" % _pb_raw
            if _pb_raw is not None else ""),
           edge if edge is not None else "-", dmv.get("dm_t"), dp, sig,
           ("%.1f" % _ht) if mm.get("coverage_holdout") is not None else "-",
           ("%+.3f" % _econ["ic_mean"]) if _econ.get("ic_mean") is not None else "N/A",
           _econ.get("ic_t") if _econ.get("ic_t") is not None else "-",
           ("%+.2f" % _econ["spread_pct"]) if _econ.get("spread_pct") is not None else "-",
           ("统计上不显著，不能当超额收益信号" if (_econ.get("spread_t") is None or abs(_econ.get("spread_t") or 0) < 2)
            else "量级虽可观但需持续观察"),
           len(bt.get("year_stability") or []),
           ("%.0f%%" % ((bt.get("year_win_rate") or 0) * 100)),
           wy.get("year", "-"), (wy.get("dir_acc") or 0) * 100,
           cd.get("bin", "-"), (cd.get("cov") or 0) * 100)
    )
    bt["main_method"] = MAIN
    bt["combo_w"] = COMBO_W
    bt["industries_tested"] = len(industries)

    # [2026-11-06] 真样本外对账: 唯一"当时写下、事后不能改"的证据。
    #   上面的 walk-forward 是"用现在的模型回放历史", 天然比真实前瞻乐观 —— 2026-11-06
    #   实测差 12.7pp(walk-forward 69.9% vs 首批成熟 57.2%)。不把这条摆上板, 用户会拿
    #   69.9% 当预期准确率。样本不足时 matured=0, 前端自动隐藏这一段。
    try:
        from oos_audit import audit_rows, load_log
        # [2026-11-06] 二级模式读二级日志(代码空间不同, 不能混)
        _pred_log = SUB_PRED_LOG if sub_mode else PRED_LOG
        if os.path.exists(_pred_log):
            _sc = {ind["code"]: ind["score"] for ind in industries}
            bt["oos"] = audit_rows(load_log(_pred_log), ref_dates, _sc, horizon=HORIZON)
            if bt["oos"].get("matured"):
                print("OOS audit:", json.dumps(bt["oos"], ensure_ascii=False), flush=True)
                _o = bt["oos"]
                # [2026-11-06] 口径必须写全, 否则板上 56.7 与报告 57.2 对不上账:
                #   dir_all = 剔除"预测持平"(med==s_t, 无从判定对错)后的全样本方向命中;
                #   dir_big = 再剔除 |实际变动|<1 的样本 —— 与看板 walk-forward 同口径。
                #   两个数都摆出来并标注分母, 比只报一个更诚实。
                _mrow = _o.get("n_mature_rows") or _o["matured"]
                _drop = max(0, _mrow - _o["matured"])
                bt["conclusion"] += (
                    "【真样本外】%s 起 %d 个 asof 共 %d 行预测已成熟，其中 %d 行预测中位数与当日分数相同"
                    "（预测持平，方向无定义）已剔除，按 %d 行计：方向 %s%%（与 walk-forward 同口径为 %s%%）；"
                    "再剔除 |Δ分数|<1 的近似持平样本后剩 %s 行、方向 %s%%；区间覆盖 %s%%、Brier %s。"
                    "—— walk-forward 与真样本外的差距就是「回放历史」与「真前瞻」的差距，规划时请按后者估。"
                    % (_o["span"][0], _o["n_asof"], _mrow, _drop, _o["matured"],
                       "%.1f" % (_o["dir_all"] * 100),
                       "%.1f" % ((mm.get("dir_acc") or 0) * 100),
                       _o.get("n_big", "N/A"),
                       ("%.1f" % (_o["dir_big"] * 100)) if _o.get("dir_big") is not None else "N/A",
                       ("%.1f" % (_o["coverage"] * 100)) if _o.get("coverage") is not None else "N/A",
                       _o.get("brier")))
                # [2026-12-31] R18: 落实 R8 既定纪律 —— "与 50% 比是虚的, 与 meanrev
                #   比才是真的"。此前 walk-forward 段带了基准、真样本外段只报裸 dir_all,
                #   62% 会被读成选行业能力。补同子集对照, 明确净优势来自何处。
                _mrv = _o.get("meanrev") or {}
                if _mrv.get("dir") is not None and _mrv.get("edge") is not None:
                    _e = _mrv["edge"]
                    _judge = ("主推演有增量优势" if _e > 0
                              else "主推演未超越朴素基准, 该准确率仍主要来自分数的内生回归, 不是选行业能力")
                    bt["conclusion"] += (
                        " 真样本外基准对照：同 %d 行上「向历史均值回归」朴素基准方向 %.1f%%，"
                        "主推演 %.1f%%，净优势 %+.1fpp —— %s。"
                        % (_mrv["n"], _mrv["dir"] * 100,
                           (_mrv.get("dir_model") or 0) * 100, _e * 100, _judge))
                # [2026-11-14] R10：补上 regime 分解。465 行成熟样本显示总体 57.9%
                #   是「热区 80.5% / 中区 61.4% / 冷区 50.7%」的混合 —— 聚合数掩盖了
                #   信号几乎全来自热区回落这一事实；冷区（逆向投资者最关心的反弹带）
                #   在当前 regime 等同抛硬币。不披露就是误导。
                _rg = _o.get("by_regime") or {}
                if _rg and any(isinstance(v, dict) and v.get("n") for v in _rg.values()):
                    _CN = {"cold": "冷区<40", "mid": "中区40-60", "hot": "热区>60"}
                    _parts = []
                    for _g in ("cold", "mid", "hot"):
                        _v = _rg.get(_g)
                        if isinstance(_v, dict) and _v.get("n"):
                            _seg = "%s(n=%d) 方向 %s%%" % (
                                _CN[_g], _v["n"],
                                "%.1f" % (_v["dir"] * 100) if _v.get("dir") is not None else "N/A")
                            if _v.get("cov") is not None:
                                _seg += "/覆盖 %.1f%%" % (_v["cov"] * 100)
                            _parts.append(_seg)
                    if _parts:
                        bt["conclusion"] += (" 分 regime：" + "，".join(_parts) +
                            " —— 信号强弱的分布比聚合数更重要。")
                # [2026-11-20] R11/B2+B3：按实际变动幅度分档披露覆盖。589 行成熟样本显示
                #   聚合覆盖 39.9% 的根因是「|Δ分数|>=20 的剧烈行情档覆盖仅 8.4%」——
                #   区间校准基于历史波动分位, 对 regime 级大波动系统性失效, 且任何
                #   "用历史再选一个更宽乘子"的修法都必然滞后于下一次 regime 切换
                #   (R8/R9 已两次实证历史选参无法外推)。因此修披露不修参数:
                #   把"剧烈行情下区间不可作交易依据"这句实话摆上板, 由使用者自行降权。
                _mg = _o.get("by_mag") or {}
                if _mg:
                    _CN_M = {"<10": "|Δ|<10", "10-20": "|Δ|10-20", ">=20": "|Δ|>=20"}
                    _mparts = []
                    for _b in ("<10", "10-20", ">=20"):
                        _v = _mg.get(_b)
                        if isinstance(_v, dict) and _v.get("n"):
                            _mparts.append("%s(n=%d) 覆盖 %s%%" % (
                                _CN_M[_b], _v["n"],
                                "%.1f" % (_v["cov"] * 100) if _v.get("cov") is not None else "N/A"))
                    if _mparts:
                        bt["conclusion"] += (" 覆盖按变动幅度分档：" + "，".join(_mparts) +
                            " —— 剧烈行情(|Δ|>=20)档覆盖大幅低于 50% 目标, 该档区间不可作交易依据。")
                # [2026-11-27] R12: p_up 校准对照。真样本外概率值已失效(偏差 +27.5pp,
                #   Brier 0.282 > 瞎猜 0.25 > 恒定基准率 0.216), 只报裸数字会让人误读。
                _pu = _o.get("pup") or {}
                if _pu.get("mean") is not None and _pu.get("realized_up") is not None:
                    # [2026-12-10] R14: Brier 略优不等于概率可用。当前 Brier 0.2335
                    #   已优于基准 0.2473, 但 p_up 均值 0.634 vs 实际升温 0.448,
                    #   仍系统性高估 18.6pp —— 只报"仍有校准价值"会让用户把 63% 当 63%。
                    _bias = _pu.get("bias", 0) or 0
                    if ((_pu.get("brier") or 1) > 0.25
                            and (_pu.get("brier") or 1) > (_pu.get("base_brier") or 0)):
                        _calFail = "差于瞎猜与恒定基准率, 概率值无校准价值(排序 AUC 仍有效)"
                    elif abs(_bias) >= 0.10:
                        _calFail = ("Brier 虽略优于基准, 但仍系统性%s %.1fpp, 概率值只能作序参考, "
                                    "不可当真实概率" % ("高估" if _bias > 0 else "低估", abs(_bias) * 100))
                    else:
                        _calFail = "校准偏差在 10pp 内, 概率值可作参考"
                    bt["conclusion"] += (
                        " 升温概率校准：p_up 均值 %.3f vs 实际上升率 %.3f（偏差 %+.1f%%），"
                        "Brier %.4f vs 恒定基准率 %.4f / 瞎猜 0.2500 —— %s，请以中位升降方向为主。"
                        % (_pu["mean"], _pu["realized_up"], _bias * 100,
                           _pu.get("brier") or 0, _pu.get("base_brier") or 0, _calFail))
                # [2026-12-04] R13: 分方法方向必须带块级统计。
                # [2026-12-10] R14 修正: 相邻 asof 的结果窗口重叠 29/30, 不是独立块。
                #   只有间隔 >=30 交易日的非重叠队列才可用于符号检验; combo 的 7 个
                #   相邻 asof 实际只构成 1 个完整队列, R13 的 p=0.016 属高估显著性。
                _mm = _o.get("by_method") or {}
                if _mm:
                    _mparts = []
                    for _mk in ("combo", "combo_mkt"):
                        _v = _mm.get(_mk)
                        if isinstance(_v, dict) and _v.get("n"):
                            _mparts.append("%s 方向 %.1f%%(n=%d, %d个asof仅%d个非重叠队列, 队列检验p=%.3f)" % (
                                _mk, _v["dir"] * 100, _v["n"], _v["n_asof"],
                                _v.get("n_cohort", 0), _v.get("sign_p", 1.0)))
                    if _mparts:
                        bt["conclusion"] += (" 分主推演真样本外：" + "，".join(_mparts) +
                            " —— 相邻asof的前瞻窗口高度重叠，不能当独立证据；非重叠队列不足6个时，"
                            "双侧精确符号检验无法达到 p<0.05，方向优势仅为待验证。")
    except Exception as _e:
        print("oos audit failed:", repr(_e), flush=True)
        bt["oos"] = {"error": repr(_e)[:120]}

    # [2026-09-12] 市场维度(沪深300 自身 OBOS 分)首次进入产物与前端。
    #   此前 mkt_score 造出来后只当作 combo_mkt 的分解输入, 从未落盘 —— 前端能看到的
    #   只有"行业自身"状态, 而第三轮深回测(docs/deep_backtest3_2026-09-12.md)恰好指出
    #   判据里缺的就是这一维(同一行业状态在不同市场环境下含义相反):
    #     市场偏热 + 行业深热: 绝对 +1.50% / 超额 +1.19%, 胜率 56.5%, n=1814
    #                          —— 唯一额与绝对两端同时为正且样本充足的组合
    #     市场偏热 + 行业深冷: 绝对 -3.17% / 超额 -0.20%(**绝对收益口径**, 即跑输大盘的
    #                          机会成本, 不是本金下跌风险; 首轮报告未写口径, 引用时务必带上)
    #   展示口径与回测一致: 阈值线仍走同一套 PIT 扩张分位(pit_lines), regime 用 E3 口径 A
    #   的 40/60 分界, 只用当日及之前数据 —— 页面上不会出现"回测说偏热、页面说中性"。
    mkt_raw = [float(x) if np.isfinite(x) else None for x in mkt_score]
    _, _, mob, mos, mhot, mcold = pit_lines(mkt_raw)
    mcur = mkt_raw[-1]
    market = {
        "name": hs["name"], "code": hs.get("code"),
        "cur_score": r1(mcur),
        "ob_line": r1(mob), "os_line": r1(mos),
        "hot_line": r1(mhot), "cold_line": r1(mcold),
        "state": state_of(mcur, mob, mos, mhot, mcold),
        "regime": regime_of(mcur),   # <40 偏冷 / 40-60 中性 / >60 偏热 (与回测分层口径 A 一致)
        "recent_dates": ref_dates[-60:],
        "recent": [r1(x) for x in mkt_raw[-60:]],   # 近 60 日迷你趋势(纯展示, 不参与判定)
        # [2026-09-12] 披露"两条管线各自拟合"这一事实。市场分依赖 PIT 权重, 而权重是由
        #   本管线的行业样本(31 个一级 / 109 个二级)拟合出来的 —— 同一交易日两条链路的
        #   市场分并不相等(实测 22.9 vs 20.1, hot_line 62.9 vs 65.3), 档位通常一致但
        #   边界附近可能不同。用户在看板间来回切时会同时看到这两个数字, 不写明就是"数据打架"。
        "scope": "sub" if sub_mode else "main",
        "scope_note": ("" if not sub_mode else
                       "市场分与阈值线按本管线 PIT 权重重算：二级（109 个）与主看板（31 个）"
                       "互相独立，同一日可能相差数分，档位在边界附近可能不同。"),
        "method": ("沪深300 自身 OBOS 分(与行业同算法同参数, 含形态/乖离/相对强度三因子与 PIT 权重), "
                   "分档线同为 PIT 扩张分位(%d obs 起): %d/%d 分位定超买超卖、%d/%d 分位定偏热偏冷; "
                   "只用当日及之前数据"
                   % (PIT_MIN_N, int(OB_Q * 100), int(OS_Q * 100), int(HOT_Q * 100), int(COLD_Q * 100))),
    }

    out = {
        "asof": asof, "win": WIN, "horizon": HORIZON,
        "quality": quality,
        "weights": {"rsi": w_now["rsi"], "pos": w_now["pos"], "bias": w_now["bias"],
                    "ic": ic_full, "flip": flip_now, "wf": w_hist,
                    "wf_windows": len(segs), "rebal": IC_REBAL, "fwd": FWD,
                    "pit_jump_max": max_jump, "pit_jump_median": med_jump,
                    "pit_jump_max_raw": max_jump_raw, "pit_jump_median_raw": med_jump_raw,
                    "w_smooth": W_SMOOTH,
                    "smooth_note": ("纯权重伪影（固定当日指标、只换权重）：硬切换单日最大 %.2f 分、"
                                    "中位 %.3f 分；改为 %d 日因果 EMA 平滑后降至最大 %.2f 分、中位 %.3f 分，"
                                    "平滑只改权重的时间路径，不使用任何未来信息"
                                    % (max_jump_raw, med_jump_raw, W_SMOOTH, max_jump, med_jump)),
                    "lam": segs[-1]["lam"], "lam_full": lam_full,
                    "t_abs": t_full, "t_full_gate": T_FULL, "prior": DEFAULT_W,
                    "shrink_note": ("IC 非重叠采样后 |t| 分别为 %s（阈值 %.1f），均与 0 无法区分；"
                                    "故权重按 λ=%.3f 向先验 %s 收缩，避免拟合噪声"
                                    % (json.dumps(t_full, ensure_ascii=False), T_FULL,
                                       lam_full, json.dumps(DEFAULT_W, ensure_ascii=False)))},
        "method": {"pit_threshold": "扩张窗口(min %d obs): %d/%d 分位定超买超卖线, %d/%d 分位定偏热偏冷线; "
                                    "历史每一天只用当日及之前数据"
                                    % (PIT_MIN_N, int(OB_Q * 100), int(OS_Q * 100),
                                       int(HOT_Q * 100), int(COLD_Q * 100)),
                   "forecaster": "跨行业类比池 K=%d 多尺度%s 核加权 mode=%s 同行业最小间隔%d 每行业上限%d"
                                 % (FC_K, str(list((10, 20, 40))), FC_MODE, FC_SEP, FC_MPI),
                   "forecast_main": ("市场因子分解推演：行业分=β·沪深300分+截距+特质残差，系统性(β·大盘)与特质(残差)分别用各自类比池推演后重构"
                                     if MAIN == "combo_mkt" else
                                     ("类比池与「持平」基线按 %.0f/%.0f 等权组合（收缩保号，方向不变）"
                                      % (COMBO_W * 100, (1 - COMBO_W) * 100)) if MAIN == "combo"
                                     else "纯跨行业类比池"),
                   "cal_factor": round(float(np.mean(cal)), 3),
                   "cal_curve": [round(float(x), 3) for x in np.asarray(cal).ravel()],
                   "cal_reg": {REGIME_CN.get(g, g): round(v, 3) for g, v in cal_reg.items()},
                   "cal_note": ("两层条件校准：① 按预测步长分别反解半宽系数（第1日 %.3f → 第%d日 %.3f），"
                                "单一全局系数只能让平均覆盖率达标、实测长步长系统性偏窄；"
                                "② 再按当日所处区间缩放（%s），因为分数处于中枢时后续波动比模型预期更大"
                                % (float(cal[0]), HORIZON, float(cal[-1]),
                                   json.dumps({REGIME_CN.get(g, g): round(v, 2)
                                               for g, v in cal_reg.items()}, ensure_ascii=False))),
                   "price_basis": "板块指数点位，未做复权（接口对 qfq 参数无响应，已实测与未复权逐日完全一致）",
                   "analog_pool": lib.M},
        "benchmark": {"name": hs["name"], "dates": ref_dates, "close": bclose, "fq_key": bfq},
        "market": market,
        "breadth": {"dates": ref_dates, "pct": breadth_pct, "hot_cnt": hot_cnt,
                    "cold_cnt": cold_cnt, "above_cnt": above_cnt, "n_ind": len(industries)},
        "backtest": bt,
        "fdr_note": "BH法多重比较校正，q<0.05 视为统计显著",
        "cluster": cluster_data,
        "industries": industries,
    }
    path = os.path.join(BASE, "data", out_file)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)

    # [2026-11-06] 主/二级都记预测快照(各自的日志文件); 指标漂移日志仍只记主模式
    append_prediction_log(asof, industries, MAIN,
                          path=(SUB_PRED_LOG if sub_mode else PRED_LOG))
    if not sub_mode:
        append_metrics_log(asof, out)
    print("market(%s): score=%s lines ob/os/hot/cold=%s/%s/%s/%s state=%s regime=%s"
          % (market["name"], market["cur_score"], market["ob_line"], market["os_line"],
             market["hot_line"], market["cold_line"], market["state"], market["regime"]), flush=True)

    print("asof:", asof, "industries:", len(industries),
          "with_forecast:", sum(1 for x in industries if x["forecast"]["median"]))
    print("weights(PIT latest):", json.dumps(w_now, ensure_ascii=False), "flip:", flip_now)
    print("IC(full, non-overlap):", json.dumps(ic_full, ensure_ascii=False))
    print("weight artifact (pure): hard-switch max %.2f med %.3f -> EMA%d max %.2f med %.3f"
          % (max_jump_raw, med_jump_raw, W_SMOOTH, max_jump, med_jump))
    print("breadth now:", breadth_pct[-1], "% above200:", above_cnt[-1], "/", len(industries))
    print("FDR 显著超买:", [x["name"] for x in industries if x["sig"] == "显著超买"],
          " 显著超卖:", [x["name"] for x in industries if x["sig"] == "显著超卖"])
    print("BACKTEST:")
    for kk in ("knn", "persist", "meanrev", "momentum", "randomwalk"):
        if kk in bt:
            print("  %-11s" % kk, json.dumps(bt[kk], ensure_ascii=False))
    print("  p_up_auc:", bt.get("p_up_auc"), " cal h1/h30: %.3f/%.3f" % (float(cal[0]), float(cal[-1])))
    print("YEAR STABILITY:", json.dumps(bt.get("year_stability"), ensure_ascii=False))
    print("COV DIAG:", json.dumps(bt.get("cov_diag"), ensure_ascii=False))
    print("CONCLUSION:", bt["conclusion"])


if __name__ == "__main__":
    import sys
    main(sub_mode=("--sub" in sys.argv))
