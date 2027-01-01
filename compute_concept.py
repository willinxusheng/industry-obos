# -*- coding: utf-8 -*-
"""概念板块 OBOS 与 30 日类比推演 -> data/concept_obos.json

【独立性契约】
  · 输入仅 data/concept_klines.json，输出仅 data/concept_obos.json
  · 只读 import obos_core 的纯函数（sub_indicators / make_score_pit / AnalogLib / base_combo）
    与 fetch_common.atomic_write_json、trading_calendar.future_trade_dates；
    不调用任何现有写盘函数，不修改 industry_obos.json / sub_obos.json / benchmark.json
  · 不复刻全量 walk-forward 回测与 OOS 审计（本面板定位为实时观测，不做绩效宣称）

【全量双轨口径（2027-01-01 定版）】
  · 母集：腾讯概念榜单 board_type=gn 全量 811 个 = 730 主题 + 81 属性/风格标签
  · 核心轨 CONCEPTS 324 个：1300 日共同日历(2021-08-20~2026-12-31)，PIT_MIN_N=500 同口径
  · 扩展轨 EXT_CONCEPTS 368 个：265~1298 日各自独立日历，按日期对齐核心 PIT 权重路径，
    PIT 分位缓冲自适应 35%(30~500 日)，输出到 ext_concepts；38 个 <265 日新生概念仅披露
  · 覆盖率 692/730 = 94.8%；全量宇宙快照见 concept_universe.json

【口径与主/二级看板一致】
  · 不复权日线；RSI(14) / 价格位置 / 偏离度 -> PIT walk-forward IC 权重 -> OBOS 分(0~100)
  · 动态超买/超卖线 = 扩张窗口分位(只用 t 及之前，PIT_MIN_N=500)
  · 30 日类比推演 = 跨概念 AnalogLib + base_combo（核心轨 324 行共同库、扩展轨 368 行末日右对齐库；
    同概念近邻最小间隔 FC_SEP=20、每概念最多 FC_MPI=4；严格无未来泄漏：候选片段未来窗早于查询时点）
  · 基准 = 核心轨 324 个概念板块收盘归一化等权曲线（不依赖 benchmark.json，跨面板零耦合）
"""
import bisect
import json
import math
import os
import time

import numpy as np

from concept_list import (CONCEPTS, EXPECT_EXT_N, EXPECT_N, EXCLUDED_TOPICS,
                          EXT_CONCEPTS, EXT_MIN_BARS, EXT_PIT_MIN, EXT_PIT_RATIO,
                          STYLE_LABELS)
from fetch_common import atomic_write_json
from obos_core import (COLD_Q, HORIZON, HOT_Q, OB_Q, OS_Q, PIT_MIN_N,
                       AnalogLib, base_combo, expanding_quantile, ma,
                       make_score_pit, pct_rank_series, pit_weight_path,
                       sub_indicators, walkforward_weights)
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


def pit_lines(score, min_n=PIT_MIN_N):
    ob_s = expanding_quantile(score, OB_Q, min_n)
    os_s = expanding_quantile(score, OS_Q, min_n)
    hot_s = expanding_quantile(score, HOT_Q, min_n)
    cold_s = expanding_quantile(score, COLD_Q, min_n)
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
    if len(concepts) < EXPECT_N + EXPECT_EXT_N:
        raise SystemExit("概念取数不足: %d < %d" % (len(concepts), EXPECT_N + EXPECT_EXT_N))
    code_list = [c for c, _, _ in CONCEPTS]
    ext_list = [c for c, _, _ in EXT_CONCEPTS]
    missing = [c for c in code_list + ext_list if c not in concepts]
    if missing:
        raise SystemExit("清单缺板块: %s" % missing)
    # 共同日历：核心 20 日期序列必须逐日一致（PIT 阈值与类比库对齐前提）
    ref_dates = [r[0] for r in concepts[code_list[0]]["rows"]]
    for c in code_list:
        if [r[0] for r in concepts[c]["rows"]] != ref_dates:
            raise SystemExit("概念 %s 日期序列与共识日历不一致" % c)
    n_t = len(ref_dates)
    if n_t < PIT_MIN_N + HORIZON + 100:
        raise SystemExit("历史长度不足: %d" % n_t)
    asof = ref_dates[-1]
    # 扩展轨独立日历：各自升序、不复权、末日与核心一致、长度 >=EXT_MIN_BARS
    for c in ext_list:
        meta = concepts[c]
        if meta.get("fq_key") != "day":
            raise SystemExit("扩展概念 %s 复权键非 day" % c)
        ds = [r[0] for r in meta["rows"]]
        if ds != sorted(ds) or ds[-1] != asof or len(ds) < EXT_MIN_BARS:
            raise SystemExit("扩展概念 %s 日期/长度异常: %d %s~%s" % (c, len(ds), ds[0], ds[-1]))
    date_to_idx = {d: i for i, d in enumerate(ref_dates)}

    def core_idx(d):
        """扩展轨日期对齐核心日历：取 <= d 的最近核心交易日（极少数概念早于核心起点 1 日时钳到 0）。"""
        return max(0, bisect.bisect_right(ref_dates, d) - 1)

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
        # 状态按发布时四舍五入后的阈值判定，保证页面显示值与状态严格自洽
        state = state_of(r1(cs), r1(ob_line), r1(os_line), r1(hot_line), r1(cold_line))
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
            "track": "core", "bars": n_t, "first_date": ref_dates[0],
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

    # ── 扩展轨：各自历史独立算分，权重路径按日期对齐核心 PIT 权重（严格无未来泄漏） ──
    ew, es = pit_weight_path(segs, n_t)
    ext_cache = []
    for c in ext_list:
        meta = concepts[c]
        rows = meta["rows"]
        ext_dates = [r[0] for r in rows]
        ni = len(ext_dates)
        close = [float(r[2]) for r in rows]
        vol = [float(r[5]) for r in rows]
        rs, pos, bias = sub_indicators(close)
        score_e = [None] * ni
        for t in range(ni):
            if None in (rs[t], pos[t], bias[t]):
                continue
            te = core_idx(ext_dates[t])
            w, sg = ew[te], es[te]
            va = 50.0 + sg["rsi"] * (rs[t] - 50.0)
            vb = 50.0 + sg["pos"] * (pos[t] - 50.0)
            vc = 50.0 + sg["bias"] * (bias[t] - 50.0)
            score_e[t] = round(w["rsi"] * va + w["pos"] * vb + w["bias"] * vc, 2)
        # 扩展轨历史不一，PIT 缓冲按自身长度自适应（35%，下限 EXT_PIT_MIN=30、上限核心 500）
        ext_pit_min = min(PIT_MIN_N, max(EXT_PIT_MIN, int(ni * EXT_PIT_RATIO)))
        ob_s, os_s, ob_line, os_line, hot_line, cold_line = pit_lines(score_e, ext_pit_min)
        eq_at = [eq[core_idx(d)] for d in ext_dates]
        rel = [close[t] / eq_at[t] for t in range(ni)]
        vr, vst = vol_ratio_state(vol)
        ext_cache.append({
            "meta": meta, "c": c, "ni": ni, "ext_dates": ext_dates, "close": close,
            "vol": vol, "score_e": score_e, "ob_s": ob_s, "os_s": os_s,
            "ob_line": ob_line, "os_line": os_line, "hot_line": hot_line, "cold_line": cold_line,
            "pit_min": ext_pit_min, "vr": vr, "vst": vst,
            "rs_pct": pct_rank_series(rel),
        })

    # 扩展轨统一按末日右对齐构造跨概念类比库（与核心轨同 mpi=4 契约，避免单板块近邻上限）
    max_len = max(e["ni"] for e in ext_cache)
    S_ext = np.array([[np.nan] * (max_len - e["ni"]) + e["score_e"] for e in ext_cache], dtype=float)
    lib_ext = AnalogLib(S_ext, horizon=HORIZON)
    t_ext = max_len - 1
    out_ext = []
    for ki, e in enumerate(ext_cache):
        score_e, cs = e["score_e"], e["score_e"][-1]
        state = state_of(r1(cs), r1(e["ob_line"]), r1(e["os_line"]),
                         r1(e["hot_line"]), r1(e["cold_line"]))
        cb = base_combo(S_ext, lib_ext, ki, t_ext)
        if cb is None:
            fdict = {"median": None, "p25": None, "p75": None, "p_up": None,
                     "pool": 0, "n_used": 0, "future_dates": future_trade_dates(asof, HORIZON)}
        else:
            med0, q25_0, q75_0, pup0 = cb
            r0 = lib_ext.forecast(ki, t_ext)
            fdict = {"median": [r1(x) for x in med0],
                     "p25": [r1(x) for x in q25_0],
                     "p75": [r1(x) for x in q75_0],
                     "p_up": round(float(pup0), 3) if pup0 is not None else None,
                     "pool": (r0 or {}).get("pool", 0),
                     "n_used": (r0 or {}).get("n_used", 0),
                     "future_dates": future_trade_dates(asof, HORIZON)}
        out_ext.append({
            "code": e["c"], "name": e["meta"]["name"], "group": e["meta"]["group"],
            "track": "ext", "bars": e["ni"], "first_date": e["ext_dates"][0],
            "pit_min": e["pit_min"],
            "score": [r1(x) for x in score_e],
            "ob_series": [r1(x) for x in e["ob_s"]], "os_series": [r1(x) for x in e["os_s"]],
            "close": [r1(x) for x in e["close"]],
            "rs_pct": [r1(x) for x in e["rs_pct"]],
            "ob_line": r1(e["ob_line"]), "os_line": r1(e["os_line"]),
            "hot_line": r1(e["hot_line"]), "cold_line": r1(e["cold_line"]),
            "cur_score": r1(cs), "state": state,
            "chg5": r1(cs - score_e[-6]) if (e["ni"] > 5 and score_e[-6] is not None and cs is not None) else None,
            "ret20": ret(e["close"], 20), "ret60": ret(e["close"], 60),
            "ret250": ret(e["close"], 250),
            "vol_ratio": e["vr"], "vol_state": e["vst"],
            "forecast": fdict,
        })
    ext_warm = [sum(1 for x in e["ob_s"] if x is not None) for e in ext_cache]
    print("[3.5/4] ext computed: %d (pit warm %d~%d, lib M=%d) (%.1fs)"
          % (len(out_ext), min(ext_warm), max(ext_warm), lib_ext.M, time.time() - t0), flush=True)

    # PIT 自检：score 前段预热必须与主看板同口径（PIT_MIN_N 起才有有效阈值线）
    warm = sum(1 for x in out_inds[0]["ob_series"] if x is not None)
    payload = {
        "asof": asof,
        "horizon": HORIZON,
        "n_concepts": len(out_inds),
        "expect_n": EXPECT_N,
        "n_ext": len(out_ext),
        "expect_ext_n": EXPECT_EXT_N,
        "first_date": ref_dates[0],
        "n_dates": n_t,
        "price_basis": raw.get("price_basis"),
        "source_family": raw.get("source_family"),
        "benchmark": {"name": "概念等权基准", "dates": ref_dates,
                      "basis": "%d 个核心轨概念板块收盘归一化等权；不依赖 benchmark.json" % len(out_inds)},
        "market": {"ob_line": r1(m_ob), "os_line": r1(m_os),
                   "hot_line": r1(m_hot), "cold_line": r1(m_cold),
                   "cur_score": r1(eq_score[t_last]),
                   "state": state_of(eq_score[t_last], m_ob, m_os, m_hot, m_cold)},
        "concepts": out_inds,
        "ext_concepts": out_ext,
        "excluded_topics": [{"code": c, "name": n, "bars": b} for c, n, b in EXCLUDED_TOPICS],
        "excluded_style_count": len(STYLE_LABELS),
        "universe": {"total": 811, "themes": 730, "style_labels": len(STYLE_LABELS),
                     "included": len(out_inds) + len(out_ext),
                     "excluded_short": len(EXCLUDED_TOPICS),
                     "coverage_pct": round(100.0 * (len(out_inds) + len(out_ext)) / 730, 1)},
        "quality": {"status": "PASS", "n_concepts": len(out_inds),
                    "n_ext": len(out_ext), "ext_min_bars": EXT_MIN_BARS,
                    "n_dates": n_t, "first_date": ref_dates[0], "asof": asof,
                    "pit_warm_bars": warm, "pit_warm_bars_ext_min": min(ext_warm) if ext_warm else None,
                    "fq_key": "day",
                    "calendar_aligned": True, "no_future_leak": True},
        "method": {
            "score": "与申万主/二级看板同口径：RSI(14)/价格位置/偏离度 -> PIT walk-forward IC 权重",
            "threshold": "扩张窗口分位(PIT_MIN_N=%d)，仅用 t 及之前" % PIT_MIN_N,
            "forecast": "跨概念 AnalogLib + base_combo（候选片段来自核心轨 324 / 扩展轨 368 全部概念，同一概念近邻最小间隔 20 交易日、最多 4 个；仅取 end+30<=查询日 的已完结片段，未来窗口严格早于查询时点）",
            "calibration": "概念面板未做历史区间宽度校准，P25-P75 仅作类比池离散度参考，不作交易依据",
            "ext_min_bars": EXT_MIN_BARS,
            "tracks": "腾讯概念全量 811 个，剔除 %d 个属性/风格标签、%d 个 <%d 日新生概念后纳入 %d 个主题（覆盖率 %.1f%%）；核心轨 %d 个 1300 日共同日历（PIT 缓冲 %d 日），扩展轨 %d 个历史 %d~%d 日独立日历，PIT 缓冲按各自历史 35%%（%d~500 日）自适应；扩展轨横向可比性弱于核心轨" %
                      (len(STYLE_LABELS), len(EXCLUDED_TOPICS), EXT_MIN_BARS,
                       len(out_inds) + len(out_ext),
                       100.0 * (len(out_inds) + len(out_ext)) / 730,
                       len(out_inds), PIT_MIN_N,
                       len(out_ext), min(x["bars"] for x in out_ext) if out_ext else 0,
                       max(x["bars"] for x in out_ext) if out_ext else 0, EXT_PIT_MIN),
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
