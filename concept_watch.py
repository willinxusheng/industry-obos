# -*- coding: utf-8 -*-
"""概念板块「每日关注清单」规则引擎（独立，只读 data/concept_obos.json + data/concept_klines.json）。

定位（必须诚实）：
  · 这是「政策/产业久期白名单 × 逆向位置与企稳规则」的**规则化关注度清单**，
    不是收益预测模型，也不是买卖指令；OBOS 分数仅用于回答「是不是在追高」。
  · 2027-01-01 独立回测：概念核心轨 30 日方向 62.5% vs meanrev 57.0%，
    块级符号检验 p=0.3593 不显著、Brier 0.2637 劣于恒定基准 0.2470、IC -0.0015。
  · 因此所有输出统一使用「分批关注 / 跟踪观察 / 回避追高」三档关注度措辞。

零污染：只写 data/concept_watch_history.jsonl；注入 concept_data.js 的 DATA.daily_watch
由 build_concept_html.py 完成，不改 data/concept_obos.json、不触碰主/二级链路。
"""
import io
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
RULES_VERSION = "watch-v1-20270101"
HISTORY_FILE = "data/concept_watch_history.jsonl"

# 政策/产业久期锚定主题族：first-match-wins，带政策依据与久期优先级
FAMILIES = [
    ("半导体自主可控", 6,
     "「十五五」六大新兴支柱之首 + 出口管制倒逼国产替代",
     ["半导体设备", "半导体材料", "先进封装", "Chiplet", "大硅片", "电子特气", "光刻胶",
      "集成电路", "第三代半导体", "碳化硅", "氮化镓", "EDA", "存储器", "HBM", "SRAM", "磁电存储"]),
    ("国产算力配套", 6,
     "「人工智能+」+ 算力网/六张网「十五五」超 26 万亿投资",
     ["PCB", "覆铜板", "MLCC", "高速连接器", "铜缆高速连接器", "超节点", "液冷",
      "算力一体机", "华为昇腾", "华为算力", "东数西算/算力", "AI算力芯片", "光模块", "CPO", "服务器"]),
    ("六张网与新型电网", 5,
     "109 项重大工程 + 结构性货币工具重点支持，订单久期跨 3~5 年",
     ["智能电网", "特高压", "柔性直流输电", "电力物联网", "电网设备", "算电协同", "绿色电力", "储能"]),
    ("AI安全与信创", 4,
     "中央经济工作会议「确保网络和数据安全」+ 建立 AI 治理体系",
     ["网络安全", "数据安全", "信创", "国产操作系统", "VPN", "后量子密码", "电子签名",
      "数据要素", "量子计算", "密码"]),
    ("创新药与医疗服务", 4,
     "生物医药为六大新兴支柱 + 对外授权/BD 兑现",
     ["创新药", "CXO", "医疗服务", "精准医疗", "生物制品", "基因测序", "细胞治疗"]),
    ("机器人核心部件", 2,
     "智能机器人/具身智能为新兴支柱，仅跟踪真供应环节（排除宽口径）",
     ["机器人执行器", "空心杯电机", "减速器", "丝杠", "灵巧手", "人形机器人",
      "工业机器人", "传感器", "伺服系统"]),
    ("商业航天与低空", 2,
     "航空航天/低空经济为新兴支柱，兑现周期较长",
     ["商业航天", "卫星互联网", "低空经济", "航天装备"]),
]

# 当日政策/产业研究确认的核心卡点，在同等位置条件下优先（透明加分，不替代硬门禁）
CORE_ANCHORS = ("半导体设备", "半导体材料", "先进封装", "HBM", "PCB", "智能电网", "特高压", "创新药")

# 排除：宽口径/属性标签/名义映射，避免「名义相关、兑现分散」
EXCLUDE_EXACT = {"机器人概念", "液冷超充", "绿色电力"}
EXCLUDE_SUBSTR = ("超充", "充电桩")
DISCLAIMER = ("规则化关注度清单，非收益预测、非买卖指令；OBOS 仅作位置/拥挤度温度计。"
              "历史回测 p=0.3593 不显著、Brier 劣于恒定基准，须结合政策与财报独立判断。")


def _read_json(name):
    with io.open(os.path.join(BASE, name), encoding="utf-8") as f:
        return json.load(f)


def _history():
    p = os.path.join(BASE, HISTORY_FILE)
    if not os.path.exists(p):
        return []
    out = []
    with io.open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def _save_history(asof, focus, wait, avoid):
    p = os.path.join(BASE, HISTORY_FILE)
    rec = {"asof": asof, "focus": [x["code"] for x in focus],
           "wait": [x["code"] for x in wait], "avoid": [x["code"] for x in avoid]}
    rows = [r for r in _history() if r.get("asof") != asof]
    rows.append(rec)
    rows = rows[-400:]
    with io.open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return rows


def _spike_codes():
    """与门禁 B 同口径：单日收盘跳变 >25% 的概念不进关注清单（源数据孤立尖刺防护）。"""
    raw = _read_json("data/concept_klines.json").get("concepts") or {}
    out = set()
    for code, v in raw.items():
        prev = None
        for r in v.get("rows") or []:
            cl = float(r[2])
            if prev is not None and abs(cl / prev - 1) > 0.25:
                out.add(code)
                break
            prev = cl
    return out


def _match_family(name):
    for fam, prio, anchor, kws in FAMILIES:
        if any(k.lower() in name.lower() for k in kws):
            return fam, prio, anchor
    return None


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def build_watch(data, base_dir=None, persist=True):
    """返回可注入 concept_data.js 的 daily_watch 结构；persist=False 时本地只读不写 data/。"""
    global BASE
    if base_dir:
        BASE = base_dir
    asof = data.get("asof")
    items = (data.get("concepts") or []) + (data.get("ext_concepts") or [])
    by_code = {x["code"]: x for x in items}
    spikes = _spike_codes()

    whitelist = []
    for x in items:
        name = x.get("name") or ""
        if name in EXCLUDE_EXACT or any(k in name for k in EXCLUDE_SUBSTR):
            continue
        m = _match_family(name)
        if not m:
            continue
        fam, prio, anchor = m
        y = dict(x)
        y["_family"] = fam
        y["_prio"] = prio
        y["_anchor"] = anchor
        whitelist.append(y)

    focus, wait, avoid = [], [], []
    for x in whitelist:
        s = x.get("cur_score")
        st = x.get("state")
        chg5 = x.get("chg5")
        ret20, ret60, ret250 = x.get("ret20"), x.get("ret60"), x.get("ret250")
        bars = x.get("bars") or 0
        hot = x.get("hot_line") or 71.2
        if not all(_num(v) for v in (s, chg5, ret20, ret60, ret250)):
            continue
        code = x["code"]
        base = {
            "code": code, "name": x.get("name"), "family": x["_family"],
            "anchor": x["_anchor"], "prio": x["_prio"], "track": x.get("track"),
            "bars": bars, "score": s, "state": st, "chg5": chg5,
            "ret20": ret20, "ret60": ret60, "ret250": ret250,
            "vol_state": x.get("vol_state"), "vol_ratio": x.get("vol_ratio"),
            "spike": code in spikes,
        }
        is_hot = (st in ("偏热", "超买") or s >= hot or s >= 75 or chg5 >= 18)
        # 硬过滤：避开源数据孤立尖刺与宽口径
        if code in spikes:
            continue
        if is_hot:
            base["reason"] = ("情绪分 %s（%s）或近 5 日 %+.1f%%，已处拥挤/急拉区，追高赔率差"
                              % (s, st, chg5))
            base["action"] = "回避追高：等 OBOS 回到中性/偏冷且量能收敛后再评估"
            avoid.append(base)
            continue
        focus_ok = (
            s <= 60 and st in ("偏冷", "超卖", "中性") and bars >= 550 and
            -10.0 <= chg5 <= 15.0 and ret60 <= -3.0 and ret250 >= -30.0
        )
        if focus_ok:
            # 透明排序：位置低 + 回撤适度 + 政策久期优先；不依赖 p_up（统计不显著）
            is_core = any(k in (x.get("name") or "") for k in CORE_ANCHORS)
            rank = (0.65 * s + 0.45 * max(0.0, -ret60) + 0.10 * max(0.0, ret250)
                    - 2.0 * x["_prio"] - (12.0 if is_core else 0.0))
            base["core_anchor"] = is_core
            base["rank"] = round(rank, 2)
            base["reason"] = (
                "政策锚：%s；OBOS %s（%s）、近 60 日 %+.1f%%、近 250 日 %+.1f%%、%s，"
                "位置与拥挤度已释放且未仍在急跌" %
                (x["_anchor"], s, st, ret60, ret250, x.get("vol_state") or "-")
            )
            base["trigger"] = "分批观察：缩量企稳或放量站回 5 日均量时再考虑第一笔；单主题≤权益仓 20%"
            base["invalidate"] = "近 20 日转正且 OBOS 升破偏热线并放量滞涨，或设备招标/订单/财报验证转负"
            base["rules"] = ["whitelist", "score<=60", "bars>=550", "-10<=chg5<=15",
                             "ret60<=-3", "ret250>=-30", "no_spike"]
            focus.append(base)
        else:
            miss = []
            if s > 60: miss.append("情绪分>60")
            if bars < 550: miss.append("历史<550日")
            if chg5 < -10: miss.append("近5日急跌%.1f%%" % chg5)
            if chg5 > 15: miss.append("近5日急涨%.1f%%" % chg5)
            if ret60 > -3: miss.append("近60日未充分回撤(%+.1f%%)" % ret60)
            if ret250 < -30: miss.append("近250日长期弱势(%+.1f%%)" % ret250)
            base["reason"] = "政策锚在（%s），但暂未过位置/企稳门禁：%s" % (x["_anchor"], "、".join(miss))
            base["trigger"] = "跟踪等待：满足「分批关注」全部条件后再列入候选"
            base["invalidate"] = "政策或产业兑现逻辑变化"
            base["miss"] = miss
            wait.append(base)

    focus.sort(key=lambda z: (z["rank"], z["score"]))
    wait.sort(key=lambda z: (-z["prio"], z["score"]))
    avoid.sort(key=lambda z: (-z["score"], -z["chg5"]))

    # 每族最多 3 个，避免单一主线霸榜；再取全榜前 10
    capped, per = [], {}
    for x in focus:
        f = x["family"]
        if per.get(f, 0) >= 4:
            continue
        capped.append(x)
        per[f] = per.get(f, 0) + 1
    focus = capped[:10]
    wait = wait[:8]
    avoid = avoid[:8]

    # 主题族温度汇总
    fam_stat = {}
    for x in whitelist:
        f = x["_family"]
        d = fam_stat.setdefault(f, {"family": f, "anchor": x["_anchor"], "prio": x["_prio"],
                                    "n": 0, "scores": [], "focus": 0, "cold": 0})
        d["n"] += 1
        if _num(x.get("cur_score")):
            d["scores"].append(x["cur_score"])
            if x.get("state") in ("偏冷", "超卖"):
                d["cold"] += 1
    focus_fam = {}
    for x in focus:
        focus_fam[x["family"]] = focus_fam.get(x["family"], 0) + 1
    family_summary = []
    for f, d in sorted(fam_stat.items(), key=lambda kv: -kv[1]["prio"]):
        ss = d["scores"]
        family_summary.append({
            "family": f, "anchor": d["anchor"], "n": d["n"],
            "avg_score": round(sum(ss) / len(ss), 1) if ss else None,
            "min_score": round(min(ss), 1) if ss else None,
            "cold_n": d["cold"], "focus_n": focus_fam.get(f, 0),
            "temperature": "偏冷可关注" if (ss and sum(ss) / len(ss) < 38) else
                           ("偏热宜等待" if (ss and sum(ss) / len(ss) > 62) else "中性筛选")
        })

    # 与昨日清单对比（首日建立基线）
    hist = _history()
    prev = hist[-1] if hist and hist[-1].get("asof") != asof else (hist[-2] if len(hist) >= 2 and hist[-1].get("asof") == asof else None)
    prev_focus = set(prev.get("focus") or []) if prev else set()
    streak_map = {}
    for r in hist:
        for c in r.get("focus") or []:
            streak_map[c] = streak_map.get(c, 0) + 1
    for x in focus:
        x["new_in"] = bool(prev) and (x["code"] not in prev_focus)
        x["streak"] = streak_map.get(x["code"], 1)
    if persist:
        hist = _save_history(asof, focus, wait, avoid)

    return {
        "asof": asof,
        "rules_version": RULES_VERSION,
        "generated_by": "concept_watch.py (CI 每日收盘后自动重算)",
        "disclaimer": DISCLAIMER,
        "whitelist_n": len(whitelist),
        "focus": focus,
        "wait": wait,
        "avoid": avoid,
        "family_summary": family_summary,
        "history_days": len(hist),
        "baseline_day": not bool(prev),
        "backtest_boundary": ("概念核心轨 30 日回测：方向 62.5% vs meanrev 57.0%，"
                              "符号检验 p=0.3593 不显著、Brier 0.2637 劣于恒定基准 0.2470、IC -0.0015；"
                              "本清单只作关注度管理，不作绩效或超额收益宣称。")
    }


if __name__ == "__main__":
    d = _read_json("data/concept_obos.json")
    w = build_watch(d, BASE, persist=False)
    print("watch asof=%s whitelist=%d focus=%d wait=%d avoid=%d families=%d history=%d"
          % (w["asof"], w["whitelist_n"], len(w["focus"]), len(w["wait"]), len(w["avoid"]),
             len(w["family_summary"]), w["history_days"]))
    for x in w["focus"]:
        print("  FOCUS %-14s %-12s score=%-5s state=%-3s chg5=%+5.1f ret60=%+6.1f [%s]"
              % (x["name"], x["code"], x["score"], x["state"], x["chg5"], x["ret60"], x["family"]))
