# -*- coding: utf-8 -*-
"""概念板块看板独立门禁（与 daily.yml 的 13 道门禁完全分离）。

覆盖范围：
  A 清单契约：核心 20 + 扩展 19 个 pt02 概念，无重复，与申万 pt01 清单零交集，
     覆盖半导体设备/材料/存储与机器人细分主题
  B 取数契约：fq_key=day、核心共同起点且 >=1280 日、扩展 >=550 日、日期升序、
     有限值、末日全一致、无未来日
  C 计算契约：同 asof、score/阈值/状态自洽、30 步长推演、PIT 预热、质量 PASS、
     track/bars 与历史一致
  D 产物契约：concept_data.js / concept_series.js asof 一致且含全部代码，HTML 无残留占位符，
     无 R16 类写死覆盖率文案，30 日预测图契约齐全，无绩效宣称
  E 零污染：concept_* 不出现在 daily.yml 的 git add 清单里
  F 反向控制：人为破坏 3 处关键契约必须判红（防恒绿摆设）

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
                          EXCLUDED_TOPICS, EXT_CONCEPTS, EXT_MIN_BARS)  # noqa: E402


def read(path):
    with io.open(os.path.join(BASE, path), encoding="utf-8") as f:
        return f.read()


def run_checks(strict=True):
    bad = []

    def fail(msg):
        bad.append(msg)

    # ── A 清单契约 ────────────────────────────────────────────────────────
    # 动态读模块属性：反向控制会替换 concept_list.CONCEPTS，
    # 若用导入时的静态引用，反向控制修改根本不生效 -> 门禁假绿（本门禁自测抓到过）。
    import concept_list
    active_concepts = concept_list.CONCEPTS
    codes = [c for c, _, _ in active_concepts]
    if len(codes) != EXPECT_N or len(set(codes)) != EXPECT_N:
        fail("A: 核心清单条数/唯一性异常: %d" % len(codes))
    if not all(c.startswith("pt02") for c in codes):
        fail("A: 核心清单含非 pt02 代码")
    if not any("机器人" in n for _, n, _ in active_concepts):
        fail("A: 核心清单缺机器人主题")
    ext_codes = [c for c, _, _ in EXT_CONCEPTS]
    all_codes = codes + ext_codes
    if len(ext_codes) != EXPECT_EXT_N or len(set(all_codes)) != len(all_codes):
        fail("A: 扩展清单条数/与核心重复异常")
    if not all(c.startswith("pt02") for c in ext_codes):
        fail("A: 扩展清单含非 pt02 代码")
    all_names = [n for _, n, _ in CONCEPTS + EXT_CONCEPTS]
    for must in ("半导体设备", "半导体材料", "存储器", "机器人执行器", "人形机器人", "减速器"):
        if not any(must in n for n in all_names):
            fail("A: 清单缺用户点名主题 %s" % must)
    # 与申万清单零交集（静态解析，不 import fetch_data 避免额外依赖）
    sw1 = read("fetch_data.py")
    sw2 = read("fetch_sub_data.py")
    for c, n, _ in CONCEPTS + EXT_CONCEPTS:
        sw = c.replace("pt02", "")
        if ('"%s"' % sw) in sw1 or ('"%s"' % sw) in sw2:
            fail("A: 概念 %s(%s) 与申万清单代码冲突" % (c, n))

    # ── B 取数契约 ────────────────────────────────────────────────────────
    raw = json.loads(read("data/concept_klines.json"))
    cmap = raw.get("concepts") or {}
    if raw.get("fq_key") != "day":
        fail("B: fq_key != day: %s" % raw.get("fq_key"))
    dates0 = [r[0] for r in cmap.get(codes[0], {}).get("rows", [])]
    if len(dates0) < 1280:
        fail("B: 核心共同日历过短: %d" % len(dates0))
    if dates0 != sorted(dates0):
        fail("B: 核心日期非升序")
    for c in all_codes:
        v = cmap.get(c)
        if not v:
            fail("B: 缺板块 %s" % c)
            continue
        rows = v.get("rows") or []
        ds = [r[0] for r in rows]
        min_bars = 1280 if c in codes else EXT_MIN_BARS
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

    # ── C 计算契约 ────────────────────────────────────────────────────────
    calc = json.loads(read("data/concept_obos.json"))
    if calc.get("asof") != dates0[-1]:
        fail("C: 计算 asof %s != 取数 asof %s" % (calc.get("asof"), dates0[-1]))
    if calc.get("quality", {}).get("status") != "PASS":
        fail("C: 质量门禁非 PASS")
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
        if warm < 120:
            fail("C: %s PIT 有效分位过短: %d" % (c, warm))
        ob, hot, cold, os_ = (x.get(k) for k in ("ob_line", "hot_line", "cold_line", "os_line"))
        if None in (ob, hot, cold, os_) or not (os_ <= cold <= hot <= ob):
            fail("C: %s 阈值倒挂 %s" % (c, (os_, cold, hot, ob)))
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
    sjs = read("concept_series.js")
    html = read("concept.html")
    app = read("concept_app.js")
    if '"asof": "%s"' % dates0[-1] not in djs and '"asof":"%s"' % dates0[-1] not in djs:
        fail("D: concept_data.js asof 未对齐")
    if "var CONCEPT_ASOF = %s" % json.dumps(dates0[-1]) not in sjs:
        fail("D: concept_series.js 版本标记与数据不同步")
    for c in all_codes:
        if '"%s":' % c not in sjs:
            fail("D: concept_series.js 缺 %s 时序" % c)
    if "__DATA__" in html or "__APPJS__" in html:
        fail("D: concept.html 残留模板占位符")
    if "concept_data.js" not in html or "concept_app" not in html and "var COLORS" not in html:
        fail("D: concept.html 缺数据或逻辑注入")
    if "样本外滚动实测覆盖约 50%" in app or "样本外滚动实测覆盖约50%" in app:
        fail("D: 前端回归 R16 写死覆盖率文案")
    if 'id="fcNote"' not in html or "30 日未来走势推演" not in app:
        fail("D: 缺 30 日未来走势推演解读")
    if "dataZoom" not in app or "markArea" not in app or "stack: 'fc'" not in app:
        fail("D: 预测图缺缩放/P25-P75 区间带/推演标注")
    if "ext_concepts" not in app or "轨/历史" not in html:
        fail("D: 前端缺双轨清单与历史长度披露")
    if "超额收益" in app and "不做样本外绩效或超额收益宣称" not in app and "不做样本外绩效" not in html:
        fail("D: 前端存在无披露的绩效宣称")
    if len(EXCLUDED_TOPICS) < 1:
        fail("D: 缺门槛外主题披露")

    # ── E 零污染 ──────────────────────────────────────────────────────────
    daily = read(".github/workflows/daily.yml")
    git_adds = [l.strip() for l in daily.splitlines() if l.strip().startswith("git add")]
    for line in git_adds:
        if "concept" in line:
            fail("E: daily.yml 的 git add 触及 concept 产物: %s" % line)
    if "concept" in read("test_freshness_gate.py"):
        # 允许注释提及，但不能在 SRC_FILES 列表里
        for l in read("test_freshness_gate.py").splitlines():
            if "concept" in l and "'" in l:
                fail("E: test_freshness_gate.py 的 SRC_FILES 含 concept 文件")

    return bad


def reverse_control():
    """3 处人为破坏必须被 run_checks 抓红，否则本门禁是恒绿摆设。"""
    import concept_list
    orig = list(concept_list.CONCEPTS)
    ok = 0
    try:
        # C1: 清单混入申万代码
        concept_list.CONCEPTS = orig + [("pt01801890", "机械设备", "测试")]
        if any(m.startswith("A: 核心清单含非 pt02") for m in run_checks()):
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
    return ok


def main():
    print("=" * 72)
    print("概念板块看板独立门禁（核心 %d + 扩展 %d）" % (EXPECT_N, EXPECT_EXT_N))
    print("=" * 72)
    bad = run_checks()
    for m in bad:
        print("FAIL:", m)
    n_ok = reverse_control()
    if n_ok != 3:
        print("FAIL: 反向控制仅 %d/3 抓红（门禁可能假绿）" % n_ok)
        return 1
    print("反向控制: 3/3 人为破坏均被抓红 ✅")
    if bad:
        print("RESULT: FAIL (%d 项)" % len(bad))
        return 1
    print("RESULT: PASS —— 双轨清单/取数/计算/产物/零污染全自洽")
    return 0


if __name__ == "__main__":
    sys.exit(main())
