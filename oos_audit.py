# -*- coding: utf-8 -*-
"""真样本外复核(可复用模块, 2026-11-06)。

为什么单独成文件: 看板上的"方向准确率"来自 run_backtest 的 walk-forward —— 它用
**现在这套模型**回放 5 年历史, 网格虽无前后泄漏, 但它测的是"这套管线在历史样本上
的表现", 不是"当时写下的预测后来对没对"。唯一能回答后者的是 prediction_log.jsonl:
每天把预测快照落盘, 30 个交易日后拿实际值对账, 事后无法修改。

audit_predictions.py 是给人看的报告版(带口径说明与分区间明细), 本模块是给 compute.py
调用的数值版 —— 两者必须口径一致: 同一份日志、同一个 HORIZON、同一套
[方向: |实际变动|>=1.0 过滤] 与 [覆盖: 原始区间 lo..hi]。改这里必须同步改那边,
否则看板上的"样本外"与 CI 审计报告的"样本外"会各说各话。

口径争议留痕: 方向命中同时给两个数 ——
  · dir_all  : 全样本(|实际变动| 不论大小), 无偏, 但小变动近似噪声, 数字偏低;
  · dir_big  : |实际变动|>=1.0, 与看板 walk-forward 同口径, 但属于"条件于结果"的过滤,
               有偏(它剔掉的是振幅小的样本, 与预测质量无关)。两者都披露, 不挑好看的那个。
"""
import json
import math

# [2026-12-31] R18 真样本外 meanrev 基准对照。与 obos_core.WIN 一致(历史窗口 252 交易日)。
#   这里用纯 Python 复刻 _sd_diff 的 hist 窗口(不 import obos_core, 保持本模块零第三方依赖,
#   门禁可独立跑)。base_meanrev 的方向 = sign(mu - s_t), mu 为 asof 时点【含当日之前】的历史均值,
#   天然 PIT 干净。口径必须与 walk-forward 的 bt.meanrev.dir_acc 一致, 否则两个段不可比。
MR_WIN = 252


def _sign_p(pos, nb):
    """精确双侧符号检验 p。只有 nb>=2 才有意义。"""
    if nb <= 1:
        return 1.0
    k = min(pos, nb - pos)
    return min(1.0, 2.0 * sum(math.comb(nb, i) for i in range(k + 1)) / (2 ** nb))


def method_stats(by_method, date_index=None, horizon=30):
    """[2026-12-04] R13: 分方法真样本外按 asof 汇总; [2026-12-10] R14 修正独立性。

    ⚠️ R13 把相邻 asof 当成独立块是错的: 预测期限 30 个交易日, 10-19 与 10-20
    两个 asof 的未来窗口重叠 29/30, 根本不是两份独立证据。R14 同时给两个口径:
      · n_asof / block_* : 全部 asof(便于对照历史), 但只称"重叠块";
      · n_cohort / cohort_* : 从最早 asof 起贪心取间隔 >= horizon 的非重叠队列,
        只有这个口径的符号检验 p 才可用于判断方向优势是否成立。
    行业行、相邻 asof 都不算独立样本。
    """
    out = {}
    for mk, v in by_method.items():
        hit, n, brs, bn = v[:4]
        blocks = []
        detail = v[6] if len(v) > 6 else {}
        for a, (h0, n0) in detail.items():
            if n0:
                blocks.append(h0 / n0)
        nb = len(blocks)
        pos = sum(1 for x in blocks if x > 0.5)
        # 非重叠队列: 按日期贪心, 相邻入选 asof 的交易日间隔必须 >= horizon。
        cohorts = []
        if date_index is not None:
            last_i = None
            for a in sorted(detail, key=lambda x: date_index.get(x, 10 ** 9)):
                if not detail[a][1] or a not in date_index:
                    continue
                if last_i is None or date_index[a] - last_i >= horizon:
                    cohorts.append(detail[a][0] / detail[a][1])
                    last_i = date_index[a]
        else:
            # 无日历的受控测试/旧调用: 退化为全部 asof, 并如实标注口径。
            cohorts = list(blocks)
        nc = len(cohorts)
        cpos = sum(1 for x in cohorts if x > 0.5)
        out[mk] = {
            "dir": round(hit / n, 3) if n else None,
            "n": n,
            "brier": round(brs / bn, 4) if bn else None,
            "brier_n": bn,
            "n_asof": nb,
            "block_mean": round(sum(blocks) / nb, 3) if nb else None,
            "block_pos": pos,
            "sign_p_overlap": round(_sign_p(pos, nb), 4),
            "n_cohort": nc,
            "cohort_mean": round(sum(cohorts) / nc, 3) if nc else None,
            "cohort_pos": cpos,
            "sign_p": round(_sign_p(cpos, nc), 4),
        }
    return out


def _mature_index(dates, asof, horizon):
    """asof 之后第 horizon 个交易日的下标; 无成熟样本返回 None。"""
    try:
        i = dates.index(asof)
    except ValueError:
        return None
    j = i + horizon
    return j if j < len(dates) else None


def audit_rows(rows, dates, scores, horizon=30, min_n=30):
    """rows: prediction_log 解析后的 dict 列表; dates: 基准交易日历;
    scores: {code: [score...]} 与 dates 对齐。返回 dict(样本不足时 matured=0)。"""
    idx = {d: i for i, d in enumerate(dates)}
    last = len(dates) - 1
    seen = {}
    for r in rows:
        if r.get("asof") and r.get("code"):
            seen[(r["asof"], r["code"])] = r      # 同日多次运行以最后一次为准
    hit_all = n_all = hit_big = n_big = 0
    n_mature = 0
    cov = n_cov = 0
    br = []
    # [2026-11-27] R12: p_up 校准对照。真样本外 p_up 均值 0.59 但实际上升率仅 0.32,
    #   Brier 0.28 差于瞎猜 0.25 —— 只报裸 Brier 会让用户以为"0.28 还行"。必须把
    #   恒定基准率(p=实际上升率)的 Brier 一并摆出, 否则无法判断概率是否有校准价值。
    pup_sum = pup_up = 0.0
    pup_n = 0
    # [2026-12-31] R18: 真样本外段同样必须带「向历史均值回归」基准对照 —— R8 定的
    #   "与 50% 比是虚的, 与 meanrev 比才是真的" 纪律此前只在 walk-forward 段落实,
    #   真样本外只报 dir_all 62% 会让用户误读成选行业能力。在同一子集上同时统计
    #   基准命中与主推演命中, 保证 apple-to-apple 可比(分母、样本完全一致)。
    mr_hit = mr_n = mr_model_hit = 0
    by_reg = {"cold": [0, 0, 0, 0], "mid": [0, 0, 0, 0], "hot": [0, 0, 0, 0]}
    #                                  ^hit ^n  ^cov_hit ^cov_n
    # [2026-11-20] R11/B2 按实际变动幅度分档覆盖 —— 聚合覆盖率 39.9% 的根因诊断:
    #   |实际变动|>=20 的剧烈行情档覆盖仅 8.4%(249 行), 区间校准对大波动系统性失效。
    #   不分档披露, 用户会以为"覆盖 ~40% = 区间整体偏窄"; 分档后才能看清:
    #   小幅(<10) 70% / 中幅(10-20) 49% / 大幅(>=20) 8% —— 失效集中在剧烈行情。
    by_mag = {"<10": [0, 0], "10-20": [0, 0], ">=20": [0, 0]}
    #                ^n    ^cov_hit
    # [2026-12-04] R13: 主推演方法分组 + asof 块明细。行业行共享同一市场 regime,
    #   88%(92 行)若全挤在 3 个 asof, 独立信息量其实只有 3 块, 必须同时披露。
    by_method = {}
    asofs = set()
    for (a, code), r in seen.items():
        i = idx.get(a)
        if i is None or i + horizon > last:
            continue
        sc = scores.get(code)
        if not sc or i + horizon >= len(sc):
            continue
        act, s_t, med = sc[i + horizon], r.get("s"), r.get("med")
        if act is None or s_t is None or med is None:
            continue
        asofs.add(a)
        n_mature += 1
        d_act, d_fc = act - s_t, med - s_t
        # 方向只在【预测确实给了方向】时统计: med == s_t 表示"预测持平", 无从判定对错。
        #   与 audit_predictions.py 的 directed 判据一致(实测 310 行里 4 行预测持平,
        #   剔后 306 行, 与报告版的 57.2% 逐位相同)。覆盖/Brier 不受此过滤影响。
        g = "cold" if s_t < 40 else ("hot" if s_t > 60 else "mid")
        if abs(d_fc) > 1e-9:
            n_all += 1
            ok = 1 if d_act * d_fc > 0 else 0
            hit_all += ok
            if abs(d_act) >= 1.0:
                n_big += 1
                hit_big += ok
            by_reg[g][1] += 1
            by_reg[g][0] += ok
            # [2026-12-31] R18 meanrev 基准(同分母子集): 只用 asof 当日前(含)的
            #   MR_WIN 根 score 求历史均值 mu, 方向 = sign(mu - s_t), 与 obos_core
            #   base_meanrev 的方向(m[H-1]-s_t = (mu-s_t)*(1-exp(-H/tau)), 系数>0)一致。
            _hist = sc[max(0, i - MR_WIN):i + 1]
            _valid = [v for v in _hist if isinstance(v, (int, float)) and math.isfinite(v)]
            if len(_valid) >= 30:          # 与 _sd_diff 的 len(hist)>=30 同门槛
                _d_mr = sum(_valid) / len(_valid) - s_t
                if abs(_d_mr) > 1e-9:      # 基准也给了方向才纳入, 保持同分母
                    mr_n += 1
                    mr_hit += 1 if d_act * _d_mr > 0 else 0
                    mr_model_hit += ok
        lo, hi = r.get("lo"), r.get("hi")
        if lo is not None and hi is not None:
            n_cov += 1
            okc = 1 if lo <= act <= hi else 0
            cov += okc
            # [2026-11-14] 分 regime 覆盖 —— R10 实证：总体 46.9% 掩盖了
            #   中区 29.4% / 冷区 64.1% 的强分化，必须拆开披露。
            by_reg[g][3] += 1
            by_reg[g][2] += okc
            # [2026-11-20] R11/B2 按实际变动幅度分档(与 by_reg 同批样本)
            _mb = "<10" if abs(d_act) < 10 else ("10-20" if abs(d_act) < 20 else ">=20")
            by_mag[_mb][0] += 1
            by_mag[_mb][1] += okc
        if r.get("p_up") is not None:
            _y = 1.0 if d_act > 0 else 0.0
            _bsq = (r["p_up"] - _y) ** 2
            br.append(_bsq)
            pup_sum += r["p_up"]
            pup_up += _y
            pup_n += 1
        mk = r.get("main") or "未标注"
        mt = by_method.setdefault(mk, [0, 0, 0.0, 0, 0, 0, {}])
        if abs(d_fc) > 1e-9:
            mt[1] += 1
            mt[0] += 1 if d_act * d_fc > 0 else 0
            blk = mt[6].setdefault(a, [0, 0])
            blk[1] += 1
            blk[0] += 1 if d_act * d_fc > 0 else 0
        if r.get("p_up") is not None:
            mt[2] += _bsq
            mt[3] += 1
    if n_all < min_n:
        return {"matured": 0, "n_asof": len(asofs), "need": "至少 %d 行成熟样本" % min_n}
    return {
        "matured": n_all,
        "n_mature_rows": n_mature,
        "n_asof": len(asofs),
        "span": [min(asofs), max(asofs)] if asofs else None,
        "dir_all": round(hit_all / n_all, 3),
        # 分母为 0 时给 None 而不是 0 —— 否则前端会显示"方向 0%", 看着像模型崩了
        "dir_big": round(hit_big / n_big, 3) if n_big else None,
        "n_big": n_big,
        "coverage": round(cov / n_cov, 3) if n_cov else None,
        "brier": round(sum(br) / len(br), 4) if br else None,
        # [2026-12-31] R18 真样本外 meanrev 基准对照(与 walk-forward 的
        #   dir_acc_meanrev / dir_edge_vs_meanrev 同口径, 但用的是真前瞻样本)。
        #   dir_model 是同一子集上主推演的命中率 —— 与 dir_all 分母可能不同(基准
        #   无方向/历史不足的行被剔除), 对比必须用 dir_model 而非 dir_all。
        "meanrev": {
            "dir": round(mr_hit / mr_n, 3) if mr_n else None,
            "dir_model": round(mr_model_hit / mr_n, 3) if mr_n else None,
            "edge": round((mr_model_hit - mr_hit) / mr_n, 3) if mr_n else None,
            "n": int(mr_n),
        },
        # [2026-11-27] R12 p_up 校准对照: 均值/实际率/偏差/两个基准 Brier。
        #   恒定基准率 Brier = p*(1-p) (p=实际上升率) 是"只用基准率、不用模型"的下界;
        #   瞎猜 = 0.25。若模型 Brier 差于这两者, 说明概率值没有校准价值(排序 AUC 可能仍在)。
        "pup": {
            "mean": round(pup_sum / pup_n, 3) if pup_n else None,
            "realized_up": round(pup_up / pup_n, 3) if pup_n else None,
            "bias": round((pup_sum - pup_up) / pup_n, 3) if pup_n else None,
            "base_brier": round((pup_up / pup_n) * (1 - pup_up / pup_n), 4) if pup_n else None,
            "brier": round(sum(br) / len(br), 4) if br else None,
            "n": int(pup_n),
        },
        "by_regime": {g: {"dir": round(v[0] / v[1], 3) if v[1] else None,
                          "n": v[1],
                          "cov": round(v[2] / v[3], 3) if v[3] else None,
                          "cov_n": v[3]}
                      for g, v in by_reg.items()},
        # [2026-11-20] R11/B2 剧烈行情档是区间校准的真实失效点, 必须随 oos 一起进产物
        "by_mag": {b: {"n": v[0], "cov": round(v[1] / v[0], 3) if v[0] else None}
                   for b, v in by_mag.items()},
        "by_method": method_stats(by_method, date_index=idx, horizon=horizon),
    }


def load_log(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    return rows
