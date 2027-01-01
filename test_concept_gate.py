# -*- coding: utf-8 -*-
"""概念板块看板独立门禁（与 daily.yml 的 13 道门禁完全分离）。

覆盖范围：
  A 全量覆盖契约：以 concept_universe.json(腾讯全量 811) 为母集，730 个主题中
     历史 >=265 日的 692 个必须全部纳入（覆盖率 94.8%），无遗漏、无重复、无申万交集；
     81 个属性/风格标签与 38 个 <265 日新生主题如实披露
  B 取数契约：fq_key=day、核心 1300 日共同起点、扩展 >=265 日、日期升序、
     有限值、末日全一致、无未来日、OHLC 逻辑、孤立尖刺诊断披露
  C 计算契约：同 asof、score/阈值/状态自洽、30 步长推演、PIT 预热、质量 PASS、
     track/bars 与历史一致、method.forecast 与跨概念类比库实现一致
  D 产物契约：concept_data.js / concept_series_XX.js asof 一致且含全部代码，
     HTML 无残留占位符，无 R16 类写死覆盖率文案与旧门槛残留，30 日预测图契约齐全，无绩效宣称
  E 零污染：concept_* 不出现在 daily.yml 的 git add 清单里
  F 反向控制：人为破坏 3 处关键契约必须判红（防恒绿摆设）
  G PIT 实证：截断历史独立重算分数与阈值，与全样本产物逐点比对（<=0.051 舍入容差）
  H 每日关注清单：规则化白名单/硬门禁/三档唯一性/理由与失效条件/回测边界披露/反回退

用法：python3 test_concept_gate.py   （退出码 0=PASS, 1=FAIL）
"""
import io
import json
import math
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from concept_list import (CONCEPTS, EXPECT_EXT_N, EXPECT_N,
                          EXCLUDED_TOPICS, EXT_CONCEPTS, EXT_MIN_BARS,
                          EXT_PIT_MIN, EXT_PIT_RATIO, SHARD_SIZE,
                          STYLE_LABELS)  # noqa: E402


def read(path):
    with io.open(os.path.join(BASE, path), encoding="utf-8") as f:
        return f.read()


def run_checks(strict=True):
    bad = []

    def fail(msg):
        bad.append(msg)

    # ── A 全量覆盖契约 ────────────────────────────────────────────────────
    # 动态读模块属性：反向控制会替换 concept_list.CONCEPTS
    import concept_list
    active_concepts = concept_list.CONCEPTS
    codes = [c for c, _, _ in active_concepts]
    ext_codes = [c for c, _, _ in EXT_CONCEPTS]
    all_codes = codes + ext_codes
    if len(codes) != EXPECT_N or len(set(codes)) != EXPECT_N:
        fail("A: 核心清单条数/唯一性异常: %d" % len(codes))
    if len(ext_codes) != EXPECT_EXT_N or len(set(all_codes)) != len(all_codes):
        fail("A: 扩展清单条数/与核心重复异常")
    if not all(c.startswith("pt02") for c in all_codes):
        fail("A: 清单含非 pt02 代码")
    if not any("机器人" in n for _, n, _ in active_concepts):
        fail("A: 核心清单缺机器人主题")
    all_names = [n for _, n, _ in active_concepts + EXT_CONCEPTS]
    for must in ("半导体设备", "半导体材料", "存储器", "机器人执行器", "人形机器人", "减速器",
                 "华为概念", "5G概念", "东数西算/算力", "信创", "量子通信", "集成电路概念"):
        if not any(must in n for n in all_names):
            fail("A: 清单缺关键主题 %s" % must)
    # 与全量宇宙快照逐项比对：禁止手工挑选回退
    uni = json.loads(read("concept_universe.json"))
    themes = [x for x in uni["list"] if x["stock_type"] == "BK-GN"]
    styles = [x for x in uni["list"] if x["stock_type"] == "BK-GN-FG"]
    eligible = set(x["code"] for x in themes if x["bars"] >= EXT_MIN_BARS)
    if len(themes) != 730 or len(styles) != 81 or len(eligible) != 692:
        fail("A: 宇宙快照口径异常: themes=%d styles=%d eligible=%d" % (len(themes), len(styles), len(eligible)))
    missing = sorted(eligible - set(all_codes))
    extra = sorted(set(all_codes) - eligible)
    if missing:
        fail("A: 漏纳 %d 个合格主题: %s" % (len(missing), missing[:8]))
    if extra:
        fail("A: 纳入不合格/风格标签 %d 个: %s" % (len(extra), extra[:8]))
    # 核心轨必须是 1300 日共同日历
    uni_map = {x["code"]: x for x in uni["list"]}
    if any(uni_map.get(c, {}).get("bars") != 1300 for c in codes):
        fail("A: 核心轨混入非 1300 日主题")
    excl_codes = set(c for c, _, _ in EXCLUDED_TOPICS)
    if excl_codes != set(x["code"] for x in themes if x["bars"] < EXT_MIN_BARS):
        fail("A: 门槛外新生主题披露与宇宙快照不一致")
    if len(STYLE_LABELS) != len(styles):
        fail("A: 属性/风格标签披露数 %d != %d" % (len(STYLE_LABELS), len(styles)))
    # 与申万清单零交集（静态解析，不 import fetch_data 避免额外依赖）
    sw1 = read("fetch_data.py")
    sw2 = read("fetch_sub_data.py")
    for c, n, _ in active_concepts + EXT_CONCEPTS:
        sw = c.replace("pt02", "")
        if ('"%s"' % sw) in sw1 or ('"%s"' % sw) in sw2:
            fail("A: 概念 %s(%s) 与申万清单代码冲突" % (c, n))

    # ── B 取数契约 ────────────────────────────────────────────────────────
    raw = json.loads(read("data/concept_klines.json"))
    cmap = raw.get("concepts") or {}
    if raw.get("fq_key") != "day":
        fail("B: fq_key != day: %s" % raw.get("fq_key"))
    dates0 = [r[0] for r in cmap.get(codes[0], {}).get("rows", [])]
    if len(dates0) != 1300 or dates0 != sorted(dates0):
        fail("B: 核心共同日历异常: %d" % len(dates0))
    for c in all_codes:
        v = cmap.get(c)
        if not v:
            fail("B: 缺板块 %s" % c)
            continue
        rows = v.get("rows") or []
        ds = [r[0] for r in rows]
        min_bars = 1300 if c in codes else EXT_MIN_BARS
        if len(ds) < min_bars:
            fail("B: %s 历史过短 %d < %d" % (c, len(ds), min_bars))
        if ds != sorted(ds) or ds[-1] != dates0[-1]:
            fail("B: %s 日期非升序或末日不齐" % c)
        if c in codes and ds != dates0:
            fail("B: %s 核心日期序列与共识日历不齐" % c)
        if v.get("fq_key") != "day":
            fail("B: %s 复权键非 day" % c)
        for r in rows:
            for x in r[1:]:
                if not isinstance(x, (int, float)) or not math.isfinite(x):
                    fail("B: %s 非有限数值" % c)
                    break
            if len(r) >= 5:
                o_, cl_, hi_, lo_ = float(r[1]), float(r[2]), float(r[3]), float(r[4])
                if hi_ + 1e-6 < max(o_, cl_) or lo_ - 1e-6 > min(o_, cl_) or min(o_, cl_, hi_, lo_) <= 0:
                    fail("B: %s %s OHLC 逻辑冲突" % (c, r[0]))
                    break
    # 源数据孤立尖刺诊断：只告警披露，不擅自改写腾讯原始 K 线（保持真实样本）
    spikes = []
    for c in all_codes:
        rows = (cmap.get(c) or {}).get("rows") or []
        prev = None
        for r in rows:
            cl = float(r[2])
            if prev is not None and abs(cl / prev - 1) > 0.25:
                spikes.append((cmap[c]["name"], c, r[0], round((cl / prev - 1) * 100, 1)))
            prev = cl
    if spikes:
        print("::warning::[源数据诊断] 检出 %d 处单日跳变>25%%（不改写源K线，仅如实披露）: %s"
              % (len(spikes), spikes[:6]))

    # ── C 计算契约 ────────────────────────────────────────────────────────
    calc = json.loads(read("data/concept_obos.json"))
    if calc.get("asof") != dates0[-1]:
        fail("C: 计算 asof %s != 取数 asof %s" % (calc.get("asof"), dates0[-1]))
    if calc.get("quality", {}).get("status") != "PASS":
        fail("C: 质量门禁非 PASS")
    meth = calc.get("method") or {}
    if "跨概念" not in (meth.get("forecast") or ""):
        fail("C: method.forecast 未如实披露跨概念类比库实现")
    if meth.get("ext_min_bars") != EXT_MIN_BARS:
        fail("C: method.ext_min_bars 与清单门槛不一致")
    clist = (calc.get("concepts") or []) + (calc.get("ext_concepts") or [])
    if len(calc.get("concepts") or []) != EXPECT_N:
        fail("C: 核心计算数 %d != %d" % (len(calc.get("concepts") or []), EXPECT_N))
    if len(calc.get("ext_concepts") or []) != EXPECT_EXT_N:
        fail("C: 扩展计算数 %d != %d" % (len(calc.get("ext_concepts") or []), EXPECT_EXT_N))
    for x in clist:
        c = x.get("code")
        n_bars = len((cmap.get(c) or {}).get("rows") or [])
        if len(x.get("score") or []) != n_bars:
            fail("C: %s score 长度异常" % c)
        expect_track = "core" if c in codes else "ext"
        if x.get("track") != expect_track or x.get("bars") != n_bars:
            fail("C: %s track/bars 与历史不符" % c)
        warm = sum(1 for v in (x.get("ob_series") or []) if v is not None)
        if expect_track == "core" and warm < 500:
            fail("C: %s 核心 PIT 有效分位过短: %d" % (c, warm))
        if expect_track == "ext":
            pit = x.get("pit_min") or min(500, max(EXT_PIT_MIN, int(n_bars * EXT_PIT_RATIO)))
            if warm < 30:
                fail("C: %s 扩展 PIT 有效分位过短: %d (bars=%d pit=%d)" % (c, warm, n_bars, pit))
        ob, hot, cold, os_ = (x.get(k) for k in ("ob_line", "hot_line", "cold_line", "os_line"))
        if None in (ob, hot, cold, os_) or not (os_ <= cold <= hot <= ob):
            fail("C: %s 阈值倒挂 %s" % (c, (os_, cold, hot, os_)))
        st = x.get("state")
        cs = x.get("cur_score")
        expect_st = ("超买" if cs >= ob else "超卖" if cs <= os_ else
                     "偏热" if cs >= hot else "偏冷" if cs <= cold else "中性")
        if st != expect_st:
            fail("C: %s 状态 %s 与阈值期望 %s 不符" % (c, st, expect_st))
        f = x.get("forecast") or {}
        for k in ("median", "p25", "p75", "future_dates"):
            if len(f.get(k) or []) != 30:
                fail("C: %s forecast.%s 步长非 30" % (c, k))
        if f.get("p25") and f.get("p75"):
            for a, b in zip(f["p25"], f["p75"]):
                if a is not None and b is not None and a > b:
                    fail("C: %s p25 > p75" % c)
                    break

    # ── D 产物契约 ────────────────────────────────────────────────────────
    djs = read("concept_data.js")
    html = read("concept.html")
    app = read("concept_app.js")
    if '"asof": "%s"' % dates0[-1] not in djs and '"asof":"%s"' % dates0[-1] not in djs:
        fail("D: concept_data.js asof 未对齐")
    if "var CONCEPT_SERIES = {};" not in djs or "CONCEPT_SHARD_MAP" not in djs:
        fail("D: concept_data.js 缺时序索引")
    n_shards = (len(all_codes) + SHARD_SIZE - 1) // SHARD_SIZE
    shard_all = ""
    for si in range(n_shards):
        fn = "concept_series_%02d.js" % si
        if not os.path.exists(os.path.join(BASE, fn)):
            fail("D: 缺分片 %s" % fn)
            continue
        s = read(fn)
        if "var CONCEPT_ASOF = %s" % json.dumps(dates0[-1]) not in s:
            fail("D: %s 版本标记与数据不同步" % fn)
        shard_all += s
    if os.path.exists(os.path.join(BASE, "concept_series.js")):
        fail("D: 旧单文件 concept_series.js 未清理")
    for c in all_codes:
        if '"%s":' % c not in shard_all:
            fail("D: 分片缺 %s 时序" % c)
    if "__DATA__" in html or "__APPJS__" in html:
        fail("D: concept.html 残留模板占位符")
    if "concept_data.js" not in html or "var COLORS" not in html:
        fail("D: concept.html 缺数据或逻辑注入")
    if "样本外滚动实测覆盖约 50%" in app or "样本外滚动实测覆盖约50%" in app:
        fail("D: 前端回归 R16 写死覆盖率文案")
    if "100~1298" in app or "<550 日" in app:
        fail("D: 前端残留旧门槛文案（应为 %d~1298 / <500 日）" % EXT_MIN_BARS)
    if 'id="fcNote"' not in html or "30 日未来走势推演" not in app:
        fail("D: 缺 30 日未来走势推演解读")
    if "dataZoom" not in app or "markArea" not in app or "stack: 'fc'" not in app:
        fail("D: 预测图缺缩放/P25-P75 区间带/推演标注")
    if "ext_concepts" not in app or "轨/历史" not in html or "692 个" not in html:
        fail("D: 前端缺全量双轨清单与历史长度披露")
    if "searchBox" not in html or "CONCEPT_SHARD_MAP" not in app:
        fail("D: 前端缺搜索或分片按需加载")
    if "超额收益" in app and "不做样本外绩效或超额收益宣称" not in app and "不做样本外绩效" not in html:
        fail("D: 前端存在无披露的绩效宣称")
    if len(EXCLUDED_TOPICS) < 1:
        fail("D: 缺门槛外主题披露")

    # ── H 每日关注清单契约 ────────────────────────────────────────────────
    try:
        w = json.loads(djs.split("var DATA = ", 1)[1].rstrip().rstrip(";"))["daily_watch"]
    except Exception as e:
        w = None
        fail("H: concept_data.js 缺 daily_watch 或解析失败: %s" % e)
    if w:
        if w.get("asof") != dates0[-1]:
            fail("H: daily_watch.asof 与数据不同步")
    bad += watch_checks(w, calc, dates0[-1])

    # ── E 零污染 ──────────────────────────────────────────────────────────
    daily = read(".github/workflows/daily.yml")
    git_adds = [l.strip() for l in daily.splitlines() if l.strip().startswith("git add")]
    for line in git_adds:
        if "concept" in line:
            fail("E: daily.yml 的 git add 触及 concept 产物: %s" % line)
    for l in read("test_freshness_gate.py").splitlines():
        if "concept" in l and "'" in l:
            fail("E: test_freshness_gate.py 的 SRC_FILES 含 concept 文件")

    return bad


def watch_checks(w, calc, asof=None):
    """H 段：每日关注清单的数据/门禁/披露契约；返回失败列表。"""
    bad = []
    if not w:
        return bad
    if not w.get("rules_version") or not w.get("disclaimer") or "非收益预测" not in w.get("disclaimer", ""):
        bad.append("H: 每日关注清单缺规则版本或边界声明")
    wm = {x["code"]: x for x in calc["concepts"]}
    wm.update({x["code"]: x for x in calc["ext_concepts"]})
    seen = set()
    for key in ("focus", "wait", "avoid"):
        arr = w.get(key) or []
        if not isinstance(arr, list) or len(arr) > 10:
            bad.append("H: daily_watch.%s 结构异常" % key)
        for x in arr:
            c = x.get("code")
            src = wm.get(c)
            if not src:
                bad.append("H: %s 含不存在概念 %s" % (key, c))
                continue
            if c in seen:
                bad.append("H: 三档清单存在重复概念 %s" % c)
            seen.add(c)
            if abs((x.get("score") or 0) - (src.get("cur_score") or 0)) > 1e-6:
                bad.append("H: %s %s 情绪分与榜单不一致" % (key, c))
            if key == "focus":
                if src.get("state") in ("偏热", "超买") or src.get("cur_score") > 60:
                    bad.append("H: 分批关注含偏热概念 %s（追高违规）" % c)
                if (src.get("bars") or 0) < 550 or not (-10 <= src.get("chg5", -99) <= 15):
                    bad.append("H: 分批关注 %s 未过历史/企稳门禁" % c)
                if not (src.get("ret60", 99) <= -3 and src.get("ret250", -99) >= -30):
                    bad.append("H: 分批关注 %s 未过回撤/趋势门禁" % c)
                if not x.get("reason") or not x.get("trigger") or not x.get("invalidate"):
                    bad.append("H: 分批关注 %s 缺理由/口径/失效条件" % c)
            if key == "avoid":
                if not (src.get("state") in ("偏热", "超买") or src.get("cur_score", 0) >=
                        (src.get("hot_line") or 71.2) or src.get("chg5", 0) >= 18):
                    bad.append("H: 回避追高含未触发过热条件的概念 %s" % c)
    if not (w.get("focus") or []):
        bad.append("H: 分批关注清单为空（规则或数据异常）")
    if not (w.get("family_summary") or []):
        bad.append("H: 缺主题族温度汇总")
    if "p=0.3593" not in (w.get("backtest_boundary") or ""):
        bad.append("H: 缺回测不显著边界披露")
    html = read("concept.html")
    app = read("concept_app.js")
    if 'id="watchCard"' not in html or 'id="watchBody"' not in html or "renderWatch" not in app:
        bad.append("H: 前端缺每日关注清单卡片或渲染逻辑")
    if "data/concept_watch_history.jsonl" not in read(".github/workflows/concept.yml"):
        bad.append("H: concept.yml 未提交关注清单历史快照")
    return bad


def reverse_control():
    """4 处人为破坏必须被 run_checks / watch_checks 抓红，否则本门禁是恒绿摆设。"""
    import concept_list
    orig = list(concept_list.CONCEPTS)
    ok = 0
    try:
        # C1: 清单混入申万代码
        concept_list.CONCEPTS = orig + [("pt01801890", "机械设备", "测试")]
        if any(m.startswith("A: 清单含非 pt02 代码") for m in run_checks()):
            ok += 1
        # C2: 破坏唯一性
        concept_list.CONCEPTS = orig + [orig[0]]
        if any(m.startswith("A: 核心清单条数/唯一性异常") for m in run_checks()):
            ok += 1
        # C3: 缺机器人主题
        concept_list.CONCEPTS = [x for x in orig if "机器人" not in x[1]]
        if any(m.startswith("A: 核心清单缺机器人主题") for m in run_checks()):
            ok += 1
    finally:
        concept_list.CONCEPTS = orig
    # C4: 人为把偏热概念塞进「分批关注」，H 段必须判红
    djs = json.loads(read("concept_data.js").split("var DATA = ", 1)[1].rstrip().rstrip(";"))
    w = djs.get("daily_watch") or {}
    hot = next((x for x in (djs.get("concepts") or []) + (djs.get("ext_concepts") or [])
                if x.get("state") == "偏热"), None)
    if hot and w.get("focus"):
        fake = json.loads(json.dumps(w))
        fake["focus"] = [dict(fake["focus"][0], code=hot["code"], score=hot["cur_score"])]
        if any(m.startswith("H: 分批关注含偏热概念") for m in watch_checks(fake, djs, djs.get("asof"))):
            ok += 1
    return ok


def pit_invariant_check():
    """G: 截断历史独立重算，实证分数与 PIT 阈值不依赖未来数据（防前视回归）。

    截断到倒数第 242 个交易日（>30 日预测窗 + PIT 缓冲），仅用 <=T 的 K 线重算
    walk-forward 权重、score 与扩张分位阈值，与全样本产物逐点比对；
    差异只允许四舍五入 0.1 精度带来的 <=0.051。
    """
    import numpy as np
    from obos_core import make_score_pit, sub_indicators, walkforward_weights
    from compute_concept import pit_lines
    raw = json.loads(read("data/concept_klines.json"))["concepts"]
    calc = json.loads(read("data/concept_obos.json"))
    codes = [c for c, _, _ in CONCEPTS]
    dates = [r[0] for r in raw[codes[0]]["rows"]]
    nt = len(dates) - 242
    if nt < 700:
        return ["G: 历史长度不足以做 PIT 截断实证"]
    ind, closes = [], []
    for c in codes:
        cl = [float(r[2]) for r in raw[c]["rows"][:nt]]
        closes.append(cl)
        rs, pos, bias = sub_indicators(cl)
        ind.append({"rs": rs, "pos": pos, "bias": bias})
    segs = walkforward_weights(ind, closes, nt)
    bad = []
    pub = {x["code"]: x for x in calc["concepts"]}
    max_diff = 0.0
    for i in range(0, len(codes), 8):  # 抽 ~41 个代表概念，控制 CI 耗时
        c = codes[i]
        s = make_score_pit(ind[i]["rs"], ind[i]["pos"], ind[i]["bias"], segs, nt, smooth=True)
        ob_s, os_s, *_ = pit_lines(s)
        x = pub[c]
        for key, new in (("score", s), ("ob_series", ob_s), ("os_series", os_s)):
            old = (x.get(key) or [])[:nt]
            if len(old) != nt:
                bad.append("G: %s %s 长度异常" % (c, key))
                continue
            d = max(abs((a if a is not None else -1.0) - (b if b is not None else -1.0))
                    for a, b in zip(new, old))
            max_diff = max(max_diff, d)
            if d > 0.051:
                bad.append("G: %s %s 截断重算偏差 %.3f > 0.051（疑似未来泄漏）" % (c, key, d))
                break
        if bad:
            break
    if not bad:
        print("PIT 截断实证: 抽样 %d 概念 x %d 日（至 %s），最大差 %.4f <= 0.051 ✅"
              % (len(range(0, len(codes), 8)), nt, dates[nt - 1], max_diff))
    return bad


def main():
    print("=" * 72)
    print("概念板块看板独立门禁（全量核心 %d + 扩展 %d = %d / 730 主题）"
          % (EXPECT_N, EXPECT_EXT_N, EXPECT_N + EXPECT_EXT_N))
    print("=" * 72)
    bad = run_checks()
    for m in bad:
        print("FAIL:", m)
    bad += pit_invariant_check()
    for m in bad:
        print("FAIL:", m)
    n_ok = reverse_control()
    if n_ok != 4:
        print("FAIL: 反向控制仅 %d/4 抓红（门禁可能假绿）" % n_ok)
        return 1
    print("反向控制: 4/4 人为破坏均被抓红 ✅")
    if bad:
        print("RESULT: FAIL (%d 项)" % len(bad))
        return 1
    print("RESULT: PASS —— 全量覆盖/取数/计算/分片产物/PIT实证/零污染全自洽")
    return 0


if __name__ == "__main__":
    sys.exit(main())
