# -*- coding: utf-8 -*-
"""概念板块 30 日推演的历史回测审计（只读 data/，不写任何产物，不触碰主/二级链路）。

为什么需要它：概念面板此前只做了"当前截面 score 与 ret20 一致性"检查，从未
回测过**真正写下的 30 日推演路径**在历史上准不准。本脚本以严格 PIT 的方式
回放核心轨 324 个概念（1300 日共同日历）的非重叠 30 交易日队列：

  · 查询时点 t 的候选类比片段只取 end+30 <= t（AnalogLib._fc_raw 已保证），
    归一化尺度只用 <=t 的已完结片段（_nrm_pit），权重路径只用 <t 的 IC（PIT）；
  · 目标：实际 S[k,t+30] 相对 S[k,t] 的变动，与 t 时点推演中位末值的方向对比；
  · 对照：meanrev（历史 252 日均值回归）、persist（持平基线）在同一子集上计算，
    避免"只报模型 60% 让人误以为有选概念能力"；
  · 显著性：按 asof 分块（同一天 324 概念算 1 块，非重叠间隔 >=30 交易日），
    用精确双侧符号检验，杜绝横截面/重叠窗口导致的显著性夸大（R13/R14 纪律）；
  · 附加：p_up Brier 对恒定基准率、P25-P75 区间覆盖、状态分档、价格收益 IC。

用法：python3 backtest_concept.py [--step 30] [--t0 700]
退出码：0 = 正常完成；1 = 数据契约破损或 PIT 自检失败。
"""
import json
import math
import os
import sys
import time

import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from concept_list import CONCEPTS  # noqa: E402
from obos_core import HORIZON, AnalogLib, base_combo, base_meanrev, base_persist  # noqa: E402


def sign_p(pos, n):
    if n <= 1:
        return 1.0
    k = min(pos, n - pos)
    return min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n))


def spearman(a, b):
    def rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2.0 + 1.0
            i = j + 1
        return r
    ra, rb = rank(a), rank(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return num / den if den else 0.0


def main():
    t0 = time.time()
    step = int(os.environ.get("BT_STEP", "30"))
    start = int(os.environ.get("BT_T0", "700"))
    out = json.load(open(os.path.join(BASE, "data", "concept_obos.json"), encoding="utf-8"))
    klines = json.load(open(os.path.join(BASE, "data", "concept_klines.json"), encoding="utf-8"))
    raw = klines["concepts"]
    codes = [c for c, _, _ in CONCEPTS]
    inds = [x for x in out["concepts"] if x["code"] in set(codes)]
    if len(inds) != len(codes):
        raise SystemExit("核心轨产物不完整: %d != %d" % (len(inds), len(codes)))
    dates = out["benchmark"]["dates"]
    n_t = len(dates)
    S = np.array([x["score"] for x in inds], dtype=float)
    CLOSE = np.array([[float(r[2]) for r in raw[x["code"]]["rows"]] for x in inds], dtype=float)
    if S.shape != (len(codes), n_t) or CLOSE.shape != S.shape:
        raise SystemExit("矩阵形状不一致")
    # 收盘价与产物 close 字段一致性（发布精度 0.1）
    for i, x in enumerate(inds):
        if np.max(np.abs(CLOSE[i] - np.array(x["close"], dtype=float))) > 0.051:
            raise SystemExit("收盘价与产物不一致: %s" % x["code"])
    print("[1/4] 数据契约 PASS: %d 概念 x %d 交易日 (%s~%s)" %
          (S.shape[0], n_t, dates[0], dates[-1]), flush=True)

    lib = AnalogLib(S, horizon=HORIZON)
    T = list(range(start, n_t - HORIZON, step))
    if len(T) < 6:
        raise SystemExit("非重叠队列不足: %d" % len(T))
    print("[2/4] AnalogLib M=%d, 非重叠队列 %d 个时点 %s~%s (%.1fs)" %
          (lib.M, len(T), dates[T[0]], dates[T[-1]], time.time() - t0), flush=True)

    rows = []
    for ti, t in enumerate(T):
        for k, x in enumerate(inds):
            cb = base_combo(S, lib, k, t)
            if cb is None:
                continue
            mr = base_meanrev(S, k, t)
            ps = base_persist(S, k, t)
            if mr is None or ps is None:
                continue
            med, q25, q75, pup = cb
            s_t = float(S[k, t])
            s_30 = float(S[k, t + HORIZON])
            d_actual = s_30 - s_t
            d_pred = float(med[-1]) - s_t
            # 方向：预测中位末值与当前分相同则无定义，剔除（与主/二级 OOS 同口径）
            if abs(d_pred) < 1e-9 or abs(d_actual) < 1e-9:
                continue
            mr_dir = 1.0 if float(mr[0][-1]) - s_t > 0 else -1.0
            hit = (1 if (d_pred > 0) == (d_actual > 0) else 0)
            mr_hit = 1 if (mr_dir > 0) == (d_actual > 0) else 0
            cov = 1 if (q25[-1] - 1e-9 <= s_30 <= q75[-1] + 1e-9) else 0
            ret30 = float(CLOSE[k, t + HORIZON] / CLOSE[k, t] - 1.0) * 100.0
            rows.append({
                "t": t, "date": dates[t], "code": x["code"], "name": x["name"],
                "state": x["state"], "s_t": s_t, "s_30": s_30, "d_pred": d_pred,
                "d_actual": d_actual, "pup": float(pup), "up": 1 if d_actual > 0 else 0,
                "hit": hit, "mr_hit": mr_hit, "cov": cov,
                "mae": abs(float(med[-1]) - s_30), "mae_persist": abs(s_t - s_30),
                "mae_mr": abs(float(mr[0][-1]) - s_30), "ret30": ret30,
            })
        if (ti + 1) % 5 == 0 or ti + 1 == len(T):
            print("  [3/4] %d/%d 时点, 样本 %d 行 (%.1fs)" %
                  (ti + 1, len(T), len(rows), time.time() - t0), flush=True)

    n = len(rows)
    if n < 100:
        raise SystemExit("有效样本不足: %d" % n)
    hit = sum(r["hit"] for r in rows)
    mrhit = sum(r["mr_hit"] for r in rows)
    cov = sum(r["cov"] for r in rows)
    brier = sum((r["pup"] - r["up"]) ** 2 for r in rows) / n
    base_rate = sum(r["up"] for r in rows) / n
    brier_base = base_rate * (1 - base_rate)
    mae = sum(r["mae"] for r in rows) / n
    mae_p = sum(r["mae_persist"] for r in rows) / n
    mae_mr = sum(r["mae_mr"] for r in rows) / n

    # 块级统计：每个非重叠 asof 算 1 块（同日 324 概念不独立）
    by_t = {}
    for r in rows:
        by_t.setdefault(r["t"], []).append(r)
    model_rates, mr_rates = [], []
    for t in sorted(by_t):
        rr = by_t[t]
        model_rates.append(sum(x["hit"] for x in rr) / len(rr))
        mr_rates.append(sum(x["mr_hit"] for x in rr) / len(rr))
    nm = len(model_rates)
    model_mean = sum(model_rates) / nm
    mr_mean = sum(mr_rates) / nm
    edge_rates = [a - b for a, b in zip(model_rates, mr_rates)]
    edge_mean = sum(edge_rates) / nm
    edge_sd = (sum((x - edge_mean) ** 2 for x in edge_rates) / (nm - 1)) ** 0.5
    edge_t = edge_mean / (edge_sd / math.sqrt(nm)) if edge_sd > 0 else 0.0
    pos = sum(1 for x in model_rates if x > 0.5)
    mrpos = sum(1 for x in mr_rates if x > 0.5)
    sign_p_val = sign_p(pos, nm)
    sign_p_edge = sign_p(sum(1 for x in edge_rates if x > 0), nm)

    # 按【当前截面状态标签】分组历史样本，仅作描述性参考（不是历史 PIT 状态，不可用于绩效结论；
    # 严格 PIT 分档见下方 by_bin，按查询时点分数 s_t 划分）
    by_state = {}
    for r in rows:
        by_state.setdefault(r["state"], []).append(r)
    # 按 s_t 五档
    bins = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 101)]
    by_bin = []
    for lo, hi in bins:
        rr = [r for r in rows if lo <= r["s_t"] < hi]
        if not rr:
            continue
        by_bin.append({
            "bin": "%d-%d" % (lo, hi), "n": len(rr),
            "dir": round(sum(x["hit"] for x in rr) / len(rr), 3),
            "meanrev": round(sum(x["mr_hit"] for x in rr) / len(rr), 3),
            "up_rate": round(sum(x["up"] for x in rr) / len(rr), 3),
            "coverage": round(sum(x["cov"] for x in rr) / len(rr), 3),
        })

    # 经济检验：每个 asof 截面上，预测分数变化 vs 未来30日价格收益的秩相关与三分位多空
    ics, spreads = [], []
    for t in sorted(by_t):
        rr = by_t[t]
        a = [x["d_pred"] for x in rr]
        b = [x["ret30"] for x in rr]
        ics.append(spearman(a, b))
        order = sorted(rr, key=lambda x: x["d_pred"])
        k3 = max(1, len(order) // 3)
        lo = sum(x["ret30"] for x in order[:k3]) / k3
        hi = sum(x["ret30"] for x in order[-k3:]) / k3
        spreads.append(hi - lo)
    ic_mean = sum(ics) / len(ics)
    ic_sd = (sum((x - ic_mean) ** 2 for x in ics) / (len(ics) - 1)) ** 0.5
    ic_t = ic_mean / (ic_sd / math.sqrt(len(ics))) if ic_sd > 0 else 0.0
    spread_mean = sum(spreads) / len(spreads)
    spread_sd = (sum((x - spread_mean) ** 2 for x in spreads) / (len(spreads) - 1)) ** 0.5
    spread_t = spread_mean / (spread_sd / math.sqrt(len(spreads))) if spread_sd > 0 else 0.0

    res = {
        "asof": out["asof"], "n_concepts": len(inds), "horizon": HORIZON,
        "n_cohort": nm, "dates": [dates[t] for t in T], "n_rows": n,
        "dir": round(hit / n, 4), "meanrev": round(mrhit / n, 4),
        "edge_pp": round(100 * (hit - mrhit) / n, 2),
        "block_dir": round(model_mean, 4), "block_mr": round(mr_mean, 4),
        "block_edge_pp": round(100 * edge_mean, 2), "block_edge_t": round(edge_t, 3),
        "block_pos": pos, "block_n": nm, "sign_p": round(sign_p_val, 4),
        "sign_p_edge": round(sign_p_edge, 4),
        "coverage": round(cov / n, 4),
        "p_up_mean": round(sum(r["pup"] for r in rows) / n, 4),
        "up_rate": round(base_rate, 4), "brier": round(brier, 4),
        "brier_base": round(brier_base, 4),
        "mae": round(mae, 3), "mae_persist": round(mae_p, 3), "mae_meanrev": round(mae_mr, 3),
        "econ_ic": round(ic_mean, 4), "econ_ic_t": round(ic_t, 3),
        "econ_spread_pct": round(spread_mean, 3), "econ_spread_t": round(spread_t, 3),
        "by_bin": by_bin,
        "by_current_state_descriptive_only": {k: {"n": len(v), "dir": round(sum(x["hit"] for x in v) / len(v), 3),
                         "meanrev": round(sum(x["mr_hit"] for x in v) / len(v), 3),
                         "coverage": round(sum(x["cov"] for x in v) / len(v), 3)}
                     for k, v in sorted(by_state.items())},
        "elapsed_sec": round(time.time() - t0, 1),
    }
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print("\n=== 概念核心轨 %d 个 · 30日推演历史回测 (非重叠 %d 时点 / %d 行) ===" %
              (len(inds), nm, n))
        print("方向命中 %.1f%% | meanrev 基准 %.1f%% | 净优势 %+.1f pp | 块级 t=%.2f | 符号检验 p=%.4f" %
              (100 * res["dir"], 100 * res["meanrev"], res["edge_pp"], edge_t, sign_p_val))
        print("区间覆盖 %.1f%% | p_up 均值 %.3f vs 实际上升率 %.3f | Brier %.4f vs 恒定基准 %.4f" %
              (100 * res["coverage"], res["p_up_mean"], res["up_rate"], brier, brier_base))
        print("点位 MAE: 模型 %.2f / 持平 %.2f / meanrev %.2f" % (mae, mae_p, mae_mr))
        print("经济检验: IC %+.4f (t=%.2f) | 三分位多空 %+.3f%% (t=%.2f)" %
              (ic_mean, ic_t, spread_mean, spread_t))
        print("分档:", json.dumps(by_bin, ensure_ascii=False))
        print("按当前状态标签(描述性, 非PIT):", json.dumps(res["by_current_state_descriptive_only"], ensure_ascii=False))
        print("耗时 %.1fs" % res["elapsed_sec"])


if __name__ == "__main__":
    main()
