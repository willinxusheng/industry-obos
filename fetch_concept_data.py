# -*- coding: utf-8 -*-
"""拉取概念板块指数日K（腾讯聚源概念 pt02xxxxxx）-> data/concept_klines.json

与现有申万主/二级链路【完全独立】：
  · 独立清单 concept_list.py（全量 717 个主题概念：核心 324 + 扩展 393）
  · 独立产物 data/concept_klines.json（不触碰 industry_klines.json / sub_klines.json / benchmark.json）
  · 只读复用 fetch_common 的纯工具（未落定K线剔除 / 有限性 / 原子写盘 / MIN_BARS）

口径与申万链路一致：腾讯 newfqkline，不复权 day 键，[日期,开,收,高,低,量]；
双接入点互为镜像（proxy.finance.qq.com 主 / ifzq.gtimg.cn 备），同源同口径；8 线程并发。
任一板块两接入点均失败或 <MIN_BARS 计入 fail；core 缺 >2 或 ext 缺 >3 整体 abort，避免部署残缺数据。
"""
import concurrent.futures
import datetime
import json
import os
import ssl
import time
import urllib.request

from concept_list import (ALL_CONCEPTS, CONCEPTS, EXPECT_EXT_N, EXPECT_N,
                          EXT_CONCEPTS, EXT_MIN_BARS)
from fetch_common import MIN_BARS, atomic_write_json, drop_unsettled_tail, is_rows_finite

BASE = os.path.dirname(os.path.abspath(__file__))
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
HDRS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
BARS = 1300

SOURCES = [
    ("tencent", "proxy.finance.qq.com", "ifzqgtimg/appstock/app/newfqkline/get"),
    ("tencent_bak", "ifzq.gtimg.cn", "appstock/app/newfqkline/get"),
]


def get_json(url, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=HDRS)
            raw = urllib.request.urlopen(req, timeout=25, context=CTX).read().decode("utf-8", "ignore")
            return json.loads(raw)
        except Exception as e:
            last = e
            time.sleep(1.0 * (i + 1))
    raise last


def fetch_rows(code, host, path):
    """返回 (rows, fq_key)；必须显式校验 day 键，绝不静默接受前复权。"""
    url = "https://%s/%s?param=%s,day,,,%d,day" % (host, path, code, BARS)
    d = get_json(url)
    node = (d.get("data") or {}).get(code) or {}
    if "qfqday" in node and "day" not in node:
        raise RuntimeError("%s: 接口返回前复权 qfqday，拒绝（PIT 不复权口径）" % code)
    key = "day" if "day" in node else None
    if key is None:
        raise RuntimeError("%s: 无 day 键" % code)
    rows = []
    for r in (node.get(key) or []):
        rows.append([r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])])
    rows, _ = drop_unsettled_tail(rows, code)
    return rows, key


def fetch_one(item, idx, n_all, core_codes):
    code, name, group = item
    is_core = code in core_codes
    min_bars = MIN_BARS if is_core else EXT_MIN_BARS
    got = None
    errs = []
    for sname, host, path in SOURCES:
        try:
            rows, fq = fetch_rows(code, host, path)
            if len(rows) < min_bars:
                errs.append("%s:rows=%d<%d" % (sname, len(rows), min_bars))
                continue
            ds = [r[0] for r in rows]
            if ds != sorted(ds):
                errs.append("%s:unsorted" % sname)
                continue
            if not is_rows_finite(rows):
                errs.append("%s:nonfinite" % sname)
                continue
            got = (rows, fq, sname)
            break
        except Exception as e:
            errs.append("%s:%s" % (sname, str(e)[:70]))
    return {"code": code, "name": name, "group": group, "is_core": is_core,
            "got": got, "errs": errs, "idx": idx, "n_all": n_all}


def main():
    t0 = time.time()
    out = {}
    fails = []
    src_cnt = {}
    start_consensus = {}
    core_codes = set(c for c, _, _ in CONCEPTS)
    n_all = len(ALL_CONCEPTS)
    # 全量 717 个概念并发取数（8 线程，双接入点互为镜像），保持清单顺序写盘
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_one, item, i, n_all, core_codes)
                for i, item in enumerate(ALL_CONCEPTS, 1)]
        results = [f.result() for f in futs]
    for res in results:
        code, name, group = res["code"], res["name"], res["group"]
        is_core, got, errs = res["is_core"], res["got"], res["errs"]
        i, n_all = res["idx"], res["n_all"]
        if got is None:
            fails.append((code, name, "; ".join(errs)))
            print("[FAIL] %d/%d %s %s -> %s" % (i, n_all, code, name, "; ".join(errs)), flush=True)
            continue
        rows, fq, sname = got
        src_cnt[sname] = src_cnt.get(sname, 0) + 1
        if is_core:
            start_consensus[rows[0][0]] = start_consensus.get(rows[0][0], 0) + 1
        out[code] = {
            "name": name,
            "group": group,
            "track": "core" if is_core else "ext",
            "sw": code,            # 仅作兼容字段，值不是申万代码，前端按 code/tag 区分
            "fq_key": fq,
            "src": sname,
            "rows": rows,
        }
        if i % 100 == 0 or i == n_all:
            print("[OK] %d/%d (elapsed %.1fs)" % (i, n_all, time.time() - t0), flush=True)

    if fails:
        print("CONCEPT FETCH FAILED: %d/%d, %s" % (len(fails), n_all, fails[:5]), flush=True)
    got_core = sum(1 for c in core_codes if c in out)
    got_ext = len(out) - got_core
    if got_core < EXPECT_N - 2 or got_ext < EXPECT_EXT_N - 3:
        raise SystemExit("FAILED: core %d/%d ext %d/%d -> abort (avoid partial deploy)"
                         % (got_core, EXPECT_N, got_ext, EXPECT_EXT_N))
    # 核心轨共同起点契约：核心 20 首日必须一致（窗口对齐，防 PIT 扩张分位错位）；
    # 扩展轨起点各不相同，只要求末日与核心一致（仅计算各自独立 PIT 分位）
    if len(start_consensus) != 1:
        raise SystemExit("FAILED: inconsistent core start dates %s -> abort" % start_consensus)
    end_dates = set(v["rows"][-1][0] for v in out.values())
    if len(end_dates) != 1:
        raise SystemExit("FAILED: inconsistent end dates %s -> abort" % sorted(end_dates))
    asof = end_dates.pop()
    payload = {
        "asof": asof,
        "expect_n": EXPECT_N,
        "expect_ext_n": EXPECT_EXT_N,
        "fetched_n": len(out),
        "fetched_core_n": got_core,
        "fetched_ext_n": got_ext,
        "core_codes": [c for c, _, _ in CONCEPTS],
        "ext_codes": [c for c, _, _ in EXT_CONCEPTS],
        "fq_key": "day",
        "price_basis": "板块指数点位，未做复权（腾讯 newfqkline day 键，与申万主/二级看板同口径）",
        "source_family": "tencent_pt02_guju_concept",
        "sources": src_cnt,
        "first_date": out[CONCEPTS[0][0]]["rows"][0][0],
        "concepts": out,
        "fetched_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    path = os.path.join(BASE, "data", "concept_klines.json")
    atomic_write_json(path, payload)
    print("WROTE %s asof=%s core=%d/%d ext=%d/%d first=%s size=%d"
          % (path, asof, got_core, EXPECT_N, got_ext, EXPECT_EXT_N,
             payload["first_date"], os.path.getsize(path)), flush=True)


if __name__ == "__main__":
    main()
