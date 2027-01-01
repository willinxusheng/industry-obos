# -*- coding: utf-8 -*-
"""构建概念板块独立看板 -> concept_data.js + concept_series_XX.js + concept.html

与主看板 build_html.py 完全解耦：只读 data/concept_obos.json 与 concept_template.html /
concept_app.js，只写 concept_data.js / concept_series_XX.js / concept.html。
首屏标量与长时序分离，且长时序按 SHARD_SIZE 分片按需加载（717 板块全量，首屏不拉 20MB）。
CONCEPT_ASOF 防两文件 CDN 缓存错拍。
"""
import io
import json
import os

from concept_list import SHARD_SIZE
from concept_watch import build_watch

BASE = os.path.dirname(os.path.abspath(__file__))
SERIES_KEYS = ('score', 'ob_series', 'os_series', 'close', 'rs_pct')


def main():
    with io.open(os.path.join(BASE, "data", "concept_obos.json"), encoding="utf-8") as f:
        data = json.load(f)
    if data.get("quality", {}).get("status") != "PASS":
        raise SystemExit("概念数据质量门禁非 PASS，拒绝构建")
    if len(data.get("concepts") or []) != data.get("expect_n"):
        raise SystemExit("概念数不符，拒绝构建")
    if len(data.get("ext_concepts") or []) != data.get("expect_ext_n"):
        raise SystemExit("扩展概念数不符，拒绝构建")

    series = {}
    all_items = (data.get("concepts") or []) + (data.get("ext_concepts") or [])
    for x in all_items:
        code = x.get("code")
        if not code:
            raise AssertionError("概念缺 code")
        rec = {}
        for k in SERIES_KEYS:
            rec[k] = x.pop(k)
        series[code] = rec
    if isinstance(data.get("benchmark"), dict):
        data["benchmark"].pop("close", None)  # 前端不读，防冗余

    codes = list(series.keys())
    shard_map = {c: i // SHARD_SIZE for i, c in enumerate(codes)}
    n_shards = (len(codes) + SHARD_SIZE - 1) // SHARD_SIZE
    data["CONCEPT_ASOF"] = data.get("asof")
    data["CONCEPT_SHARD_MAP"] = shard_map
    data["CONCEPT_SHARD_COUNT"] = n_shards
    data["CONCEPT_SHARD_SIZE"] = SHARD_SIZE
    # 每日关注清单：CI 收盘后重算并写入历史；本地构建可用 WATCH_PERSIST=0 只读试跑
    data["daily_watch"] = build_watch(data, BASE, persist=(os.environ.get("WATCH_PERSIST", "1") != "0"))

    data_js = json.dumps(data, ensure_ascii=False).replace("</script>", "<\\/script>")
    assert "NaN" not in data_js and "Infinity" not in data_js, "non-finite in concept_data.js"
    data_path = os.path.join(BASE, "concept_data.js")
    with io.open(data_path, "w", encoding="utf-8") as f:
        f.write("var CONCEPT_SERIES = {};\n")
        f.write("var DATA = " + data_js + ";\n")
    dsize = os.path.getsize(data_path)
    assert 10000 < dsize < 4000000, "concept_data.js 体积异常: %d" % dsize

    shard_sizes = []
    for si in range(n_shards):
        chunk = {c: series[c] for c in codes[si * SHARD_SIZE:(si + 1) * SHARD_SIZE]}
        sjs = json.dumps(chunk, ensure_ascii=False).replace("</script>", "<\\/script>")
        assert "NaN" not in sjs and "Infinity" not in sjs, "non-finite in concept_series_%02d.js" % si
        sp = os.path.join(BASE, "concept_series_%02d.js" % si)
        with io.open(sp, "w", encoding="utf-8") as f:
            f.write("var CONCEPT_ASOF = %s;\n" % json.dumps(data.get("asof")))
            f.write("var CONCEPT_SHARD = %d;\n" % si)
            f.write("var CONCEPT_SERIES_SHARD = " + sjs + ";\n")
        shard_sizes.append(os.path.getsize(sp))
    # 清理旧单文件产物，避免 Pages 残留过期大文件
    legacy = os.path.join(BASE, "concept_series.js")
    if os.path.exists(legacy):
        os.remove(legacy)

    with io.open(os.path.join(BASE, "concept_template.html"), encoding="utf-8") as f:
        html = f.read()
    with io.open(os.path.join(BASE, "concept_app.js"), encoding="utf-8") as f:
        app = f.read().replace("</script>", "<\\/script>")
    for ph in ("__DATA__", "__APPJS__"):
        assert html.count(ph) == 1, "占位符 %s 出现 %d 次" % (ph, html.count(ph))
    html = html.replace("__DATA__", '<script src="concept_data.js"></script>')
    html = html.replace("__APPJS__", "<script>\n" + app + "\n</script>")
    assert "__DATA__" not in html and "__APPJS__" not in html
    out_path = os.path.join(BASE, "concept.html")
    with io.open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print("built: concept.html %d B | concept_data.js %d B | shards=%d (%d~%d B each) | asof=%s"
          % (os.path.getsize(out_path), dsize, n_shards,
             min(shard_sizes) if shard_sizes else 0,
             max(shard_sizes) if shard_sizes else 0, data.get("asof")))


if __name__ == "__main__":
    main()
