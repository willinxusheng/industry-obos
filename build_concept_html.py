# -*- coding: utf-8 -*-
"""构建概念板块独立看板 -> concept_data.js + concept_series.js + concept.html

与主看板 build_html.py 完全解耦：只读 data/concept_obos.json 与 concept_template.html /
concept_app.js，只写 concept_data.js / concept_series.js / concept.html。
首屏标量与时序分离（R16 性能优化纪律），并用 CONCEPT_ASOF 防两文件 CDN 缓存错拍。
"""
import io
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
SERIES_KEYS = ('score', 'ob_series', 'os_series', 'close', 'rs_pct')


def main():
    with io.open(os.path.join(BASE, "data", "concept_obos.json"), encoding="utf-8") as f:
        data = json.load(f)
    if data.get("quality", {}).get("status") != "PASS":
        raise SystemExit("概念数据质量门禁非 PASS，拒绝构建")
    if len(data.get("concepts") or []) != data.get("expect_n"):
        raise SystemExit("概念数不符，拒绝构建")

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

    data_js = json.dumps(data, ensure_ascii=False).replace("</script>", "<\\/script>")
    assert "NaN" not in data_js and "Infinity" not in data_js, "non-finite in concept_data.js"
    data_path = os.path.join(BASE, "concept_data.js")
    with io.open(data_path, "w", encoding="utf-8") as f:
        f.write("var DATA = " + data_js + ";\n")
    dsize = os.path.getsize(data_path)
    assert 10000 < dsize < 300000, "concept_data.js 体积异常: %d" % dsize

    ser_js = json.dumps(series, ensure_ascii=False).replace("</script>", "<\\/script>")
    assert "NaN" not in ser_js and "Infinity" not in ser_js, "non-finite in concept_series.js"
    ser_path = os.path.join(BASE, "concept_series.js")
    with io.open(ser_path, "w", encoding="utf-8") as f:
        f.write("var CONCEPT_ASOF = %s;\n" % json.dumps(data.get("asof")))
        f.write("var CONCEPT_SERIES = " + ser_js + ";\n")
    ssize = os.path.getsize(ser_path)
    assert ssize > 200000, "concept_series.js 写入异常(过小): %d" % ssize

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
    print("built: concept.html %d B | concept_data.js %d B | concept_series.js %d B | asof=%s"
          % (os.path.getsize(out_path), dsize, ssize, data.get("asof")))


if __name__ == "__main__":
    main()
