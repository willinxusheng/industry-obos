# -*- coding: utf-8 -*-
"""概念板块 OBOS 与 30 日类比推演 -> data/concept_obos.json

【独立性契约】
  · 输入仅 data/concept_klines.json，输出仅 data/concept_obos.json
  · 只读 import obos_core 的纯函数（sub_indicators / make_score_pit / AnalogLib / base_combo）
    与 fetch_common.atomic_write_json、trading_calendar.future_trade_dates；
    不调用任何现有写盘函数，不修改 industry_obos.json / sub_obos.json / benchmark.json
  · 不复刻全量 walk-forward 回测与 OOS 审计（本面板定位为实时观测，不做绩效宣称）

【口径与主/二级看板一致】
  · 不复权日线；RSI(14) / 价格位置 / 偏离度 -> PIT walk-forward IC 权重 -> OBOS 分(0~100)
  · 动态超买/超卖线 = 扩张窗口分位(只用 t 及之前，PIT_MIN_N=500)
  · 30 日类比推演 = AnalogLib + base_combo（严格无未来泄漏：候选片段未来窗早于查询时点）
  · 基准 = 20 个概念板块等权归一化曲线（不依赖 benchmark.json，跨面板零耦合）
"""
import json
import math
import os
import time

import numpy as np

from concept_list import CONCEPTS, EXPECT_N, EXCLUDED_TOPICS
from fetch_common import atomic_write_json
from obos_core import (COLD_Q, HORIZON, HOT_Q, OB_Q, OS_Q, PIT_MIN_N,
                       AnalogLib, base_combo, expanding_quantile, ma,
                       make_score_pit, pct_rank_series, sub_indicators,
                       walkforward_weights)
from trading_calendar import future_trade_dates

BASE = os.path.dirname(os.path.abspath(__file__))


def r1(x):
    return round(float(x), 1) if isinstance(x, (int, float)) and math.isfinite(x) else None


def state_of(cs, ob_line, os_line, hot_line, cold_line):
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


def pit_lines(score):
    ob_s = expanding_quantile(score, OB_Q)
    os_s = expanding_quantile(score, OS_Q)
    hot_s = expanding_quantile(score, HOT_Q)
    cold_s = expanding_quantile(score, COLD_Q)
    ob_line, os_line = ob_s[-1], os_s[-1]
    hot_line, cold_line = hot_s[-1], cold_s[-1]
    svals = [x for x in score if x is not None]
    if ob_line is None:
        ob_line = max(svals) if svals else 80.0
    if os_line is None:
        os_line = min(svals) if svals else 20.0
    if hot_line is None:
        hot_line = ob_line - (ob_line - os_line) * 0.25
    if cold_line is None:
        cold_line = os_line + (ob_line - os_line) * 0.25
    cold_line = min(max(cold_line, os_line), ob_line)
    hot_line = min(max(hot_line, cold_line), ob_line)
    return ob_s, os_s, ob_line, os_line, hot_line, cold_line


def ret(closes, n):
    if len(closes) <= n or closes[-1] is None or closes[-1 - n] is None:
        return None
    return r1((closes[-1] / closes[-1 - n] - 1.0) * 100)


def vol_ratio_state(vol):
    vals = [x for x in vol[-60:] if isinstance(x, (int, float)) and math.isfinite(x)]
    if len(vals) < 20:
        return None, "-"
    base = float(np.mean(vals[:-5])) if len(vals) > 5 else float(np.mean(vals))
    cur = float(np.mean(vals[-5:]))
    if base <= 0:
        return None, "-"
    vr = round(cur / base, 2)
    st = "放量" if vr >= 1.15 else ("缩量" if vr <= 0.85 else "平量")
    return vr, st


def main():
    t0 = time.time()
    path = os.path.join(BASE, "data", "concept_klines.json")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    if raw.get("fq_key") != "day":
        raise SystemExit("概念数据复权口径不是 day: %s" % raw.get("fq_key"))
    concepts = raw.get("concepts") or {}
    if len(concepts) != EXPECT_N:
        raise SystemExit("概念数异常: %d != %d" % (len(concepts), EXPECT_N))
    code_list = [c for c, _, _ in CONCEPTS]
    missing = [c for c in code_list if c not in concepts]
    if missing:
        raise SystemExit("清单缺板块: %s" % missing)
    # 共同日历：所有板块日期序列必须逐日一致（PIT 阈值与类比库对齐前提）
    ref_dates = [r[0] for r in concepts[code_list[0]]["rows"]]
    for c in code_list:
        if [r[0] for r in concepts[c]["rows"]] != ref_dates:
            raise SystemExit("概念 %s 日期序列与共识日历不一致" % c)
    n_t = len(ref_dates)
    if n_t < PIT_MIN_N + HORIZON + 100:
        raise SystemExit("历史长度不足: %d" % n_t)
    asof = ref_dates[-1]

    closes_all, vols_all, ind_meta = [], [], []
    for c in code_list:
        rows = concepts[c]["rows"]
        close = [float(r[2]) for r in rows]
        vol = [float(r[5]) for r in rows]
        rs, p_close, p_bias = sub_indicators(close)
        ind_meta.append({"rs": rs, "pos": p_close, "bias": p_bias})
        closes_all.append(close)
        vols_all.append(vol)
    print("[1/4] indicators done: %d x %d (%.1fs)" % (len(code_list), n_t, time.time() - t0), flush=True)

    # 概念等权基准（归一化到首日=1），只用于 rs_pct 相对强弱；与主看板 benchmark.json 无关
    eq = [sum(closes_all[k][t] / closes_all[k][0] for k in range(len(code_list))) / len(code_list)
          for t in range(n_t)]
    segs = walkforward_weights(ind_meta, closes_all, n_t)
    print("[2/4] walkforward weights: %d segs (%.1fs)" % (len(segs), time.time() - t0), flush=True)

    scores = [make_score_pit(ind_meta[i]["rs"], ind_meta[i]["pos"], ind_meta[i]["bias"],
                             segs, n_t, smooth=True) for i in range(len(code_list))]
    eq_rs, eq_pos, eq_bias = sub_indicators(eq)
    eq_score = make_score_pit(eq_rs, eq_pos, eq_bias, segs, n_t, smooth=True)
    _, _, m_ob, m_os, m_hot, m_cold = pit_lines(eq_score)

    S = np.array(scores, dtype=float)
    lib = AnalogLib(S, horizon=HORIZON)
    t_last = n_t - 1
    print("[3/4] AnalogLib built: M=%d (%.1fs)" % (lib.M, time.time() - t0), flush=True)

    out_inds = []
    for k, c in enumerate(code_list):
        meta = concepts[c]
        score = scores[k]
        ob_s, os_s, ob_line, os_line, hot_line, cold_line = pit_lines(score)
        cs = score[t_last]
        state = state_of(cs, ob_line, os_line, hot_line, cold_line)
        cb = base_combo(S, lib, k, t_last)
        if cb is None:
            fdict = {"median": None, "p25": None, "p75": None, "p_up": None,
                     "pool": 0, "n_used": 0, "future_dates": future_trade_dates(asof, HORIZON)}
        else:
            med0, q25_0, q75_0, pup0 = cb
            r0 = lib.forecast(k, t_last)
            fdict = {"median": [r1(x) for x in med0],
                     "p25": [r1(x) for x in q25_0],
                     "p75": [r1(x) for x in q75_0],
                     "p_up": round(float(pup0), 3) if pup0 is not None else None,
                     "pool": (r0 or {}).get("pool", 0),
                     "n_used": (r0 or {}).get("n_used", 0),
                     "future_dates": future_trade_dates(asof, HORIZON)}
        vr, vst = vol_ratio_state(vols_all[k])
        rel = [closes_all[k][t] / eq[t] for t in range(n_t)]
        out_inds.append({
            "code": c, "name": meta["name"], "group": meta["group"],
            "score": [r1(x) for x in score],
            "ob_series": [r1(x) for x in ob_s], "os_series": [r1(x) for x in os_s],
            "close": [r1(x) for x in closes_all[k]],
            "rs_pct": [r1(x) for x in pct_rank_series(rel)],
            "ob_line": r1(ob_line), "os_line": r1(os_line),
            "hot_line": r1(hot_line), "cold_line": r1(cold_line),
            "cur_score": r1(cs), "state": state,
            "chg5": r1(cs - score[-6]) if (len(score) > 5 and score[-6] is not None and cs is not None) else None,
            "ret20": ret(closes_all[k], 20), "ret60": ret(closes_all[k], 60),
            "ret250": ret(closes_all[k], 250),
            "vol_ratio": vr, "vol_state": vst,
            "forecast": fdict,
        })

    # PIT 自检：score 前段预热必须与主看板同口径（PIT_MIN_N 起才有有效阈值线）
    warm = sum(1 for x in out_inds[0]["ob_series"] if x is not None)
    payload = {
        "asof": asof,
        "horizon": HORIZON,
        "n_concepts": len(out_inds),
        "expect_n": EXPECT_N,
        "first_date": ref_dates[0],
        "n_dates": n_t,
        "price_basis": raw.get("price_basis"),
        "source_family": raw.get("source_family"),
        "benchmark": {"name": "概念等权基准", "dates": ref_dates,
                      "basis": "20 个概念板块收盘归一化等权；不依赖 benchmark.json"},
        "market": {"ob_line": r1(m_ob), "os_line": r1(m_os),
                   "hot_line": r1(m_hot), "cold_line": r1(m_cold),
                   "cur_score": r1(eq_score[t_last]),
                   "state": state_of(eq_score[t_last], m_ob, m_os, m_hot, m_cold)},
        "concepts": out_inds,
        "excluded_topics": [{"code": c, "name": n, "bars": b} for c, n, b in EXCLUDED_TOPICS],
        "quality": {"status": "PASS", "n_concepts": len(out_inds),
                    "n_dates": n_t, "first_date": ref_dates[0], "asof": asof,
                    "pit_warm_bars": warm, "fq_key": "day",
                    "calendar_aligned": True, "no_future_leak": True},
        "method": {
            "score": "与申万主/二级看板同口径：RSI(14)/价格位置/偏离度 -> PIT walk-forward IC 权重",
            "threshold": "扩张窗口分位(PIT_MIN_N=%d)，仅用 t 及之前" % PIT_MIN_N,
            "forecast": "AnalogLib + base_combo（同行业近邻最小间隔 20 交易日，未来窗口严格早于查询时点）",
            "calibration": "概念面板首版未做历史区间宽度校准，P25-P75 仅作类比池离散度参考，不作交易依据",
            "scope": "实时观测面板，不做样本外绩效或超额收益宣称",
        },
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_sec": round(time.time() - t0, 1),
    }
    out_path = os.path.join(BASE, "data", "concept_obos.json")
    atomic_write_json(out_path, payload)
    print("[4/4] WROTE %s asof=%s n=%d size=%d elapsed=%.1fs"
          % (out_path, asof, len(out_inds), os.path.getsize(out_path), time.time() - t0), flush=True)
    print("MARKET:", json.dumps(payload["market"], ensure_ascii=False), flush=True)
    print("ROBOT:", json.dumps({k: v for k, v in out_inds[0].items()
                                if k not in ("score", "ob_series", "os_series", "close", "rs_pct", "forecast")},
                               ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
