/* A股全行业超买超卖趋势看板（专业版 v5 · 准确性工程） - 前端逻辑
 * 依赖全局: DATA (industry_obos.json), echarts
 * 红=超买=危险, 绿=超卖=机会 (A股红涨绿跌约定)
 * v5: PIT 阈值时序 / 无重叠回测 + 块级检验 / 覆盖率校准区间 / 权重显著性收缩 / 数据质量门禁
 */
(function () {
  'use strict';

  var COLORS = {
    ob: '#b1493f', hot: '#c08a3e', mid: '#41617e', cold: '#5f9b86', os: '#3c8168',
    band: 'rgba(65,97,126,0.13)', idx: '#8a96a3', rs: '#7c6f99'
  };
  var DATES = DATA.benchmark.dates;

  function num(v, fb) { return (typeof v === 'number' && isFinite(v)) ? v : (fb === undefined ? '-' : fb); }
  function fmt(v, d) {
    if (typeof v !== 'number' || !isFinite(v)) return '-';
    return v.toFixed(d === undefined ? 1 : d);
  }
  /* 状态口径统一：一律使用后端按 PIT 动态阈值(ob_line/os_line)判定的 x.state，
   * 不再用固定 80/65/35/20 —— 否则排名表会说"偏热"而同一行业在图上已越过超买线。 */
  var ST_COLOR = { '超买': COLORS.ob, '偏热': COLORS.hot, '中性': COLORS.mid, '偏冷': COLORS.cold, '超卖': COLORS.os };
  function stateOf(x) {
    if (x && typeof x === 'object') {
      if (x.state && x.state !== '-') return x.state;
      return fallbackState(x.cur_score, x.ob_line, x.os_line, x.hot_line, x.cold_line);
    }
    return fallbackState(x);
  }
  function fallbackState(s, ob, os, hot, cold) {
    if (typeof s !== 'number' || !isFinite(s)) return '-';
    var o = (typeof ob === 'number') ? ob : 80, u = (typeof os === 'number') ? os : 20;
    var h = (typeof hot === 'number') ? hot : o - (o - u) * 0.25;
    var c = (typeof cold === 'number') ? cold : u + (o - u) * 0.25;
    if (s >= o) return '超买';
    if (s <= u) return '超卖';
    if (s >= h) return '偏热';
    if (s <= c) return '偏冷';
    return '中性';
  }
  function stateColor(x) { return ST_COLOR[stateOf(x)] || '#98a2b3'; }
  function sigColor(label) {
    if (label && label.indexOf('机会') >= 0) return COLORS.os;
    if (label && label.indexOf('风险') >= 0) return COLORS.ob;
    return '#98a2b3';
  }
  function divTxt(d) {
    if (d === 'bullish') return '<span style="color:#3c8168;font-weight:600">看涨</span>';
    if (d === 'bearish') return '<span style="color:#b1493f;font-weight:600">看跌</span>';
    return '<span style="color:#98a2b3">-</span>';
  }
  function pct(v, d) {
    if (typeof v !== 'number' || !isFinite(v)) return '-';
    return (v * 100).toFixed(d === undefined ? 1 : d) + '%';
  }

  var INDS = DATA.industries;
  var DETAIL_DEFAULT_DAYS = 250; // 详情图默认展示最近约 1 年交易日（A股约 244-250 个交易日/年）+ 推演段
  var charts = [];
  /* [2026-09-03] echarts 改为按需注入, 不再随首屏同步阻塞加载(与 sub_app.js 同款)。
   * 1MB 图表库与数据文件串行下载期间整页白屏无提示, 是国内访问 Pages 时
   * "看板加载不出来数据"的直接原因。改为: 表格等纯 DOM 内容先出, 图表库后台补。 */
  var echartsPending = [];
  var echartsLoading = false;
  function ensureEcharts(cb) {
    if (typeof echarts !== 'undefined') { cb(); return; }
    echartsPending.push(cb);
    if (echartsLoading) return;
    echartsLoading = true;
    var s = document.createElement('script');
    s.src = 'echarts.min.js';
    s.onload = function () {
      var q = echartsPending.slice(); echartsPending.length = 0;
      for (var i = 0; i < q.length; i++) { try { q[i](); } catch (e) { /* 单个失败不拖垮其余 */ } }
    };
    s.onerror = function () {
      echartsPending.length = 0;
      echartsLoading = false;  // 允许下次切行业时重试
      var el = document.getElementById('detail');
      if (el) el.innerHTML = '<div class="note" style="padding:24px;text-align:center">'
        + '图表库加载失败（网络问题）。上方表格数据不受影响，可刷新或稍后重试。</div>';
    };
    document.head.appendChild(s);
  }
  /* [2026-09-04] 详情图时序懒加载（与 sub_app.js 同款机制）。
   * 主看板 data.js 原本把 31 个行业的 5 条时序全塞进首屏，占 payload 的 97%
   * （1071KB / 1115KB），而这 5 个字段全仓库只被 buildDetailOption 引用 ——
   * 首屏表格、摘要、质量门禁、回测一列都不需要（已逐个函数核对过）。
   * 剥离后 data.js 1148KB -> 78KB（-93%），时序改由 series.js 在点开行业时才拉。
   * SERIES_ASOF 用于识别「首屏新、时序旧」的 CDN 缓存错拍：两者分属两个交易日时
   * 宁可不画，也不能让表格指标与曲线对不上。 */
  var seriesReady = false;
  var seriesLoading = false;
  var seriesCbs = [];
  function seriesNote(html) {
    var el = document.getElementById('detail');
    if (el) el.innerHTML = '<div class="note" style="padding:24px;text-align:center">' + html + '</div>';
  }
  function ensureSeries(cb) {
    if (seriesReady) { cb(); return; }
    seriesCbs.push(cb);
    if (seriesLoading) return;
    seriesLoading = true;
    var s = document.createElement('script');
    s.src = 'series.js';
    s.onload = function () {
      if (typeof SERIES_ASOF !== 'undefined' && SERIES_ASOF !== DATA.asof) {
        /* 版本错拍: 不合并, 直接提示刷新——宁可不画, 也不能用旧曲线配新指标 */
        seriesCbs.length = 0; seriesLoading = false;
        seriesNote('数据已更新，请刷新页面后查看详情曲线。');
        return;
      }
      var SE = (typeof SERIES !== 'undefined') ? SERIES : {};
      for (var i = 0; i < INDS.length; i++) {
        var rec = SE[INDS[i].code];
        if (!rec) continue;
        for (var k in rec) INDS[i][k] = rec[k];
      }
      seriesReady = true;
      var q = seriesCbs.slice(); seriesCbs.length = 0;
      for (var j = 0; j < q.length; j++) { try { q[j](); } catch (e) { /* 单个失败不拖垮其余 */ } }
    };
    s.onerror = function () {
      seriesCbs.length = 0; seriesLoading = false;  // 允许下次点行业时重试
      seriesNote('详情曲线数据加载失败（网络问题）。<br>上方表格数据不受影响，可刷新或稍后重试。');
    };
    document.head.appendChild(s);
  }
  function makeChart(id) { var c = echarts.init(document.getElementById(id), null, { renderer: 'svg' }); charts.push(c); return c; }
  var detailChart = null;
  /* F: dataZoom 双击复位 (契合用户偏好: 缩略条拖手柄缩放/拖窗口平移/双击复位)
   * 双击在「默认窗口(最近约1年+推演段)」与「全量历史」间切换, 给走势图一个明确的一键复位入口 */
  var DETAIL_ZOOM = { showStart: null, showEnd: null, isFull: false };
  function resetZoom() {
    DETAIL_ZOOM.isFull = !DETAIL_ZOOM.isFull;
    if (detailChart) detailChart.dispatchAction({
      type: 'dataZoom',
      startValue: DETAIL_ZOOM.isFull ? 0 : DETAIL_ZOOM.showStart,
      endValue: DETAIL_ZOOM.showEnd
    });
  }

  /* ---------- 数据质量门禁 ---------- */
  function renderQuality() {
    var q = DATA.quality;
    var badge = document.getElementById('qBadge');
    var grid = document.getElementById('qGrid');
    if (!q) { document.getElementById('qCard').style.display = 'none'; return; }
    var color = q.status === 'PASS' ? '#3c8168' : (q.status === 'WARN' ? '#c08a3e' : '#b1493f');
    badge.textContent = q.status;
    badge.style.background = color;
    var items = [
      ['行业 / 交易日', q.n_industries + ' × ' + q.n_dates],
      ['日历对齐覆盖率', pct(q.align_coverage)],
      ['缺失单元格', q.missing_cells],
      ['重复日期', q.dup_dates],
      ['异常价 / 负量', (q.nonpositive_close || 0) + ' / ' + (q.negative_volume || 0)],
      ['数据滞后', (q.lag_days === 0 ? '当日最新' : q.lag_days + ' 日')]
    ];
    grid.innerHTML = items.map(function (it) {
      var bad = (it[0].indexOf('缺失') >= 0 || it[0].indexOf('重复') >= 0 || it[0].indexOf('异常') >= 0)
        && String(it[1]).replace(/[^0-9]/g, '') !== '' && parseInt(String(it[1]), 10) > 0;
      return '<div class="metric"><div class="k">' + it[0] + '</div><div class="v" style="font-size:15px;color:'
        + (bad ? '#b1493f' : 'var(--ink)') + '">' + it[1] + '</div></div>';
    }).join('');
    var issues = (q.issues && q.issues.length)
      ? '<b style="color:' + color + '">发现 ' + q.issues.length + ' 项问题：</b>' + q.issues.join('；')
      : '<b style="color:#3c8168">全部通过</b>：31 个行业与基准逐日对齐，无缺失、无重复日期、无异常价量，数据为最新交易日收盘。';
    document.getElementById('qNote').innerHTML = issues
      + ' 覆盖区间 <b>' + q.span[0] + ' ~ ' + q.span[1] + '</b>。未来交易日按国务院法定节假日安排推算，官方日历已确定至 <b>'
      + (q.calendar_official_until || '-') + '</b>（此后仅含元旦/劳动节/国庆固定段，长假边界可能有 1-2 日误差）。';
  }

  /* ---------- 准确性修正清单 ---------- */
  

  /* ---------- 首屏摘要 ---------- */
    function renderSummary() {
    var cnt = { ob: 0, hot: 0, mid: 0, cold: 0, os: 0 };
    var KEY = { '超买': 'ob', '偏热': 'hot', '中性': 'mid', '偏冷': 'cold', '超卖': 'os' };
    INDS.forEach(function (x) {
      var kk = KEY[stateOf(x)];
      if (kk) cnt[kk]++; else cnt.mid++;
    });
    /* 最超买/最超卖显式取极值, 不依赖后端数组顺序(排序逻辑一变就会静默报错,
     * 与 sub_app.js 同款加固) */
    var top = null, bot = null;
    INDS.forEach(function (x) {
      if (typeof x.cur_score !== 'number' || !isFinite(x.cur_score)) return;
      if (!top || x.cur_score > top.cur_score) top = x;
      if (!bot || x.cur_score < bot.cur_score) bot = x;
    });
    if (!top) { top = INDS[0]; bot = INDS[INDS.length - 1]; }
    document.getElementById('sumOb').textContent = cnt.ob + ' 个';
    document.getElementById('sumHot').textContent = cnt.hot + ' 个';
    document.getElementById('sumMid').textContent = cnt.mid + ' 个';
    document.getElementById('sumOs').textContent = (cnt.cold + cnt.os) + ' 个';
    document.getElementById('sumTop').textContent = top.name + ' ' + fmt(top.cur_score);
    document.getElementById('sumBot').textContent = bot.name + ' ' + fmt(bot.cur_score);
    document.getElementById('asofTxt').textContent = DATA.asof;
  }


  /* ---------- 市场环境条（2026-09-12） ----------
   * 为什么加：深回测显示"同一行业状态在不同市场环境下含义相反"——
   *   市场偏热 × 行业深热：绝对 +1.50% / 超额 +1.19%（胜率 56.5%，n=1814）——
   *                        唯一绝对与超额两端同时为正、且样本充足的组合；
   *   市场偏热 × 行业深冷：绝对 -3.17%，但**超额仅 -0.20%**，即跑输大盘的机会成本，
   *                        不是本金下跌风险（首轮报告未写口径，引用时必须带上）。
   * 市场分后端一直在算（combo_mkt 的分解输入），此前从未落盘，前端只能看到行业自身状态。
   * 纯文本首屏直出，不依赖 echarts / series.js —— 与 renderFcNote 同一条纪律（gate_edge 坏6）。 */
  var MK_NOTE = '口径：市场状态由<b>沪深300 自身 OBOS 分</b>按 PIT 扩张分位阈值分档'
    + '（&lt;40 偏冷 / 40–60 中性 / &gt;60 偏热，只用当日及之前数据），与行业分同算法同参数。'
    + '历史分层（<b>2023-05～2026-07</b> 固定窗口，样本以 2024 年为主，未来 20 日）：'
    + '<b>市场偏热 × 行业深热</b>（行业分 ≥80）绝对 +1.50% / 超额 +1.19%，胜率 56.5%，n=1814；'
    + '<b>市场偏热 × 行业深冷</b>（≤20）绝对 -3.17%，但超额仅 -0.20% —— 该值为'
    + '<b>绝对收益口径</b>下的机会成本，不是本金下跌风险。固定窗口结论不构成未来保证。';

  /* 迷你趋势（近 60 日）：内联 SVG，不引 echarts —— 首屏直出，且无第三方依赖失败面。 */
  function mkSparkSVG(vals, color) {
    var vs = [], i, v;
    for (i = 0; i < vals.length; i++) { v = vals[i]; if (typeof v === 'number' && isFinite(v)) vs.push(v); }
    if (vs.length < 2) return '';
    var lo = Math.min.apply(null, vs), hi = Math.max.apply(null, vs);
    if (!(hi > lo)) hi = lo + 1;                 // 全平时不除零
    var W = 172, H = 34, pad = 3;
    var n = vals.length <= 1 ? 1 : vals.length - 1;
    var Y = function (x) { return H - pad - (H - 2 * pad) * ((x - lo) / (hi - lo)); };
    var segs = [], cur = [];
    for (i = 0; i < vals.length; i++) {
      v = vals[i];
      if (typeof v === 'number' && isFinite(v)) cur.push([pad + (W - 2 * pad) * (i / n), Y(v)]);
      else if (cur.length) { segs.push(cur); cur = []; }   // 空档断开，不跨缺口连线误导
    }
    if (cur.length) segs.push(cur);
    var d = segs.map(function (s) {
      return s.map(function (p, j) {
        return (j ? 'L' : 'M') + p[0].toFixed(1) + ',' + p[1].toFixed(1);
      }).join('');
    }).join('');
    var mid = Y(50).toFixed(1);                  // 50 分参考线，便于读"在高位还是低位"
    return '<svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" aria-hidden="true">'
      + '<line x1="0" y1="' + mid + '" x2="' + W + '" y2="' + mid + '" stroke="' + COLORS.idx
      + '" stroke-width="0.8" stroke-dasharray="3 3" opacity="0.5"/>'
      + '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="1.8"'
      + ' stroke-linejoin="round" stroke-linecap="round"/></svg>';
  }

  function renderMarket() {
    var m = DATA.market;
    var bar = document.getElementById('mkBar');
    if (!bar) return;
    /* 数据缺失/字段退化时保持 hidden：显示 "-" 会让人以为"市场状态未知但仍可参考"，
     * 而这一块的价值恰恰在"没有它就不该单看行业状态"。宁可不显示。 */
    if (!m || typeof m.cur_score !== 'number' || !isFinite(m.cur_score)) return;
    var col = ST_COLOR[m.state] || '#98a2b3';
    document.getElementById('mkName').textContent = m.name || '沪深300';
    var sc = document.getElementById('mkScore');
    sc.textContent = fmt(m.cur_score);
    sc.style.color = col;
    var chip = document.getElementById('mkChip');
    chip.textContent = m.state || '-';
    chip.style.background = col;
    var L = [];
    if (typeof m.ob_line === 'number') L.push('超买线 ' + fmt(m.ob_line));
    if (typeof m.hot_line === 'number') L.push('偏热线 ' + fmt(m.hot_line));
    if (typeof m.cold_line === 'number') L.push('偏冷线 ' + fmt(m.cold_line));
    if (typeof m.os_line === 'number') L.push('超卖线 ' + fmt(m.os_line));
    var rc = m.recent || [];
    var rd = (m.recent_dates && m.recent_dates.length)
      ? '（' + m.recent_dates[0] + ' ~ ' + m.recent_dates[m.recent_dates.length - 1] + '）' : '';
    document.getElementById('mkLines').innerHTML =
      (L.length ? 'PIT 动态阈值：' + L.join(' · ') + ' ｜ ' : '')
      + '近 ' + rc.length + ' 个交易日走势' + rd
      + (m.scope_note ? ' ｜ ' + m.scope_note : '');
    document.getElementById('mkNote').innerHTML = MK_NOTE;
    var sp = document.getElementById('mkSpark');
    if (sp) sp.innerHTML = mkSparkSVG(rc, col);
    bar.hidden = false;
  }


  /* ---------- 市场宽度图 ---------- */
  

  /* ---------- 排名表 ---------- */
  function renderTable() {
    var html = '';
    INDS.forEach(function (x, i) {
      var s = x.cur_score;
      var chg = x.chg5;
      var chgTxt = (typeof chg === 'number' && isFinite(chg)) ? ((chg > 0 ? '+' : '') + fmt(chg)) : '-';
      var fcEnd = (x.forecast.median && x.forecast.median.length) ? x.forecast.median[x.forecast.median.length - 1] : null;
      var sigTxt = x.sig === '显著超买' ? '<span class="tag-sig">超买</span>'
        : x.sig === '显著超卖' ? '<span class="tag-os">超卖</span>' : '<span class="tag-na">-</span>';
      sigTxt += ' <span style="color:#98a2b3">q=' + fmt(x.fdr_q, 2) + '</span>';
      var vst = x.vol_state, vr = x.vol_ratio;
      var vColor = vst === '放量' ? '#b1493f' : (vst === '缩量' ? '#3c8168' : '#98a2b3');
      var vTxt = (typeof vr === 'number' ? vr.toFixed(2) : '-') + ' ' + vst;
      html += '<tr data-code="' + x.code + '" class="rowclk' + (i === 0 ? ' sel' : '') + '">'
        + '<td class="rank c-rank">' + (i + 1) + '</td>'
        + '<td class="lft c-name">' + x.name + '</td>'
        + '<td class="c-score"><b style="color:' + stateColor(x) + '">' + fmt(s) + '</b></td>'
        + '<td class="c-state"><span class="chip" style="background:' + stateColor(x) + '" title="本行业 PIT 分位阈值：超买 '
        + fmt(x.ob_line) + ' / 偏热 ' + fmt(x.hot_line) + ' / 偏冷 ' + fmt(x.cold_line)
        + ' / 超卖 ' + fmt(x.os_line) + '">' + stateOf(x) + '</span></td>'
        + '<td class="c-sig"><span style="color:' + sigColor(x.sig_label) + ';font-weight:600">' + x.sig_label + '</span></td>'
        + '<td class="c-vol"><span style="color:' + vColor + '">' + vTxt + '</span></td>'
        + '<td class="c-rs">' + fmt(x.rs_pct_now) + '</td>'
        + '<td class="c-above">' + (x.above_ma200 ? '✓' : '✗') + '</td>'
        + '<td class="c-fdr">' + sigTxt + '</td>'
        + '<td class="c-div">' + divTxt(x.divergence) + '</td>'
        + '<td class="c-chg5">' + chgTxt + '</td>'
        + '<td class="c-ret20">' + fmt(x.ret20) + '%</td>'
        + '<td class="c-ret60">' + fmt(x.ret60) + '%</td>'
        + '<td class="c-ret250">' + fmt(x.ret250) + '%</td>'
        + '<td class="c-fc">' + fmt(fcEnd) + '</td>'
        + '</tr>';
    });
    document.getElementById('rankBody').innerHTML = html;
  }

  /* ---------- 单行业详情图 ---------- */
  var curCode = INDS[0].code;
  function buildDetailOption(x) {
    /* 防御: 若该行业时序缺失(series.js 与 data.js 缓存错拍/文件不完整), 此处会崩在
     * x.score.length, 且异常被 ensureEcharts 的 try-catch 吞掉 → 详情区永远停在
     * "加载中"且每次点击重复崩溃。返回 null 让调用方给明确提示(宁可不画, 不留死区)。 */
    if (!x || !Array.isArray(x.score) || !x.score.length) return null;
    var _vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var IS_MOBILE = _vw <= 640;
    var n = x.score.length;
    var H = DATA.horizon;
    var labels = DATES.concat(x.forecast.future_dates);
    // 底部时间轴标注策略: 每月首个交易日打完整 YYYY-MM-DD 标签(首尾必标),
    // 既常驻可见年月日、又不致 250/1300 天全标糊成一片; hideOverlap 兜底防重叠
    var showIdx = [];
    for (var si = 0; si < labels.length; si++) {
      if (si === 0) { showIdx.push(true); continue; }
      var curM = labels[si].slice(0, 7), prevM = labels[si - 1].slice(0, 7);
      showIdx.push(curM !== prevM);
    }
    if (labels.length) showIdx[labels.length - 1] = true;
    var lastScore = x.score[n - 1];

    var hist = x.score.slice();
    for (var i = 0; i < H; i++) hist.push(null);

    var med = [], base = [], band = [];
    for (var j = 0; j < n - 1; j++) { med.push(null); base.push(null); band.push(null); }
    if (x.forecast.median) {
      med.push(lastScore); base.push(lastScore); band.push(0);
      for (var k = 0; k < H; k++) {
        med.push(x.forecast.median[k]); base.push(x.forecast.p25[k]);
        var _lo = x.forecast.p25[k], _hi = x.forecast.p75[k];
        band.push((typeof _lo === 'number' && typeof _hi === 'number' && isFinite(_lo) && isFinite(_hi))
                   ? +(+_hi - +_lo).toFixed(1) : null);
      }
    } else {
      for (var k2 = 0; k2 <= H; k2++) { med.push(null); base.push(null); band.push(null); }
    }

    var rsArr = x.rs_pct.slice();
    for (var r = 0; r < H; r++) rsArr.push(null);

    var idxLine = x.close.slice();
    for (var i2 = 0; i2 < H; i2++) idxLine.push(null);

    // PIT 动态阈值: 每一天只用当日及之前的分数分布算出, 故为时间序列而非水平线
    var obS = (x.ob_series || []).slice(), osS = (x.os_series || []).slice();
    for (var q1 = 0; q1 < H; q1++) { obS.push(null); osS.push(null); }

    /* fcNote 由 renderDetail 首屏直接渲染(renderFcNote), 这里不再重复 */
    return {
      animationDuration: 600,
      tooltip: { trigger: 'axis',
        backgroundColor: 'rgba(255,255,255,.96)', borderWidth: 0, padding: IS_MOBILE ? [8, 10] : [10, 12],
        extraCssText: 'box-shadow:0 6px 24px rgba(16,24,40,.16);border:1px solid rgba(169,139,93,.28);border-radius:10px;font-size:' + (IS_MOBILE ? 11 : 12) + 'px;',
        axisPointer: { type: 'line', snap: true,
          lineStyle: { color: '#9aa6b2', width: 1, type: 'dashed' },
          label: { show: true, backgroundColor: '#a98b5d', color: '#fff', fontSize: 11 } },
        formatter: function (ps) {
          var txt = ps[0].axisValueLabel;
          ps.forEach(function (p) {
            if (p.value === null || p.value === undefined) return;
            if (p.seriesName === 'band' || p.seriesName === 'base') return;
            txt += '<br/>' + p.marker + p.seriesName + ': ' + fmt(p.value, p.seriesName === '行业指数' ? 2 : 1);
          });
          return txt;
        } },
      legend: { data: ['超买超卖分', '相对强度分位', '推演中位', '行业指数', '动态超买线', '动态超卖线'],
        top: IS_MOBILE ? 2 : 4, itemGap: IS_MOBILE ? 8 : 16, type: IS_MOBILE ? 'scroll' : 'plain',
        textStyle: { fontSize: IS_MOBILE ? 10 : 12, color: '#6c7884' } },
      grid: { left: IS_MOBILE ? 40 : 48, right: IS_MOBILE ? 50 : 72, top: IS_MOBILE ? 42 : 44, bottom: IS_MOBILE ? 58 : 66 },
      axisPointer: { link: [{ xAxisIndex: 'all' }], snap: true },
      xAxis: { type: 'category', data: labels,
        axisLabel: { color: '#6c7884', fontSize: IS_MOBILE ? 9 : 10, hideOverlap: true,
          formatter: function (v, idx) { return showIdx[idx] ? v : ''; } },
        axisLine: { lineStyle: { color: '#d8dce2' } },
        axisPointer: { show: true, snap: true, label: { show: true, backgroundColor: '#41617e', color: '#fff', fontSize: 11 } } },
      yAxis: [
        { type: 'value', min: 0, max: 100, name: '分(0-100)', nameTextStyle: { fontSize: 11, color: '#6c7884' },
          splitLine: { lineStyle: { color: '#f0f2f6' } }, axisLabel: { color: '#6c7884' },
          axisPointer: { show: true, label: { show: true, formatter: '{value}', backgroundColor: '#a98b5d', color: '#fff', fontSize: 11 } } },
        { type: 'value', scale: true, name: '行业指数', position: 'right',
          nameTextStyle: { fontSize: 11, color: COLORS.idx }, axisLabel: { color: COLORS.idx }, splitLine: { show: false },
          axisPointer: { show: true, label: { show: true, formatter: '{value}', backgroundColor: COLORS.idx, color: '#fff', fontSize: 11 } } }
      ],
      // 曲线着色阈值与该行业当前 PIT 阈值一致（不用固定 80/20），保证图表与表格同一口径
      visualMap: { show: false, seriesIndex: 0, dimension: 1, pieces: (function () {
        var o = (typeof x.ob_line === 'number') ? x.ob_line : 80;
        var u = (typeof x.os_line === 'number') ? x.os_line : 20;
        var h = (typeof x.hot_line === 'number') ? x.hot_line : o - (o - u) * 0.25;
        var c = (typeof x.cold_line === 'number') ? x.cold_line : u + (o - u) * 0.25;
        return [
          { gte: o, color: COLORS.ob },
          { gte: h, lt: o, color: COLORS.hot },
          { gt: c, lt: h, color: COLORS.mid },
          { gt: u, lte: c, color: COLORS.cold },
          { lte: u, color: COLORS.os }
        ];
      })() },
      // 默认窗口：最近约 1 年交易日 + 推演段；dataZoom 缩略条保留，可拖到看全历史
      dataZoom: (function () {
        var showStart = Math.max(0, DATES.length - DETAIL_DEFAULT_DAYS);
        var showEnd = labels.length - 1;
        DETAIL_ZOOM.showStart = showStart; DETAIL_ZOOM.showEnd = showEnd;
        return [
          { type: 'inside', xAxisIndex: 0, startValue: showStart, endValue: showEnd },
          { type: 'slider', xAxisIndex: 0, height: 20, bottom: 8, startValue: showStart, endValue: showEnd,
            borderColor: '#d8dce2', fillerColor: 'rgba(169,139,93,.14)' }
        ];
      })(),
      series: [
        { name: '超买超卖分', type: 'line', data: hist, showSymbol: false, smooth: 0.25, z: 5, lineStyle: { width: 1.6 } },
        { name: '动态超买线', type: 'line', data: obS, showSymbol: false, smooth: 0.2, z: 2,
          lineStyle: { width: 1.1, type: 'dashed', color: COLORS.ob }, itemStyle: { color: COLORS.ob } },
        { name: '动态超卖线', type: 'line', data: osS, showSymbol: false, smooth: 0.2, z: 2,
          lineStyle: { width: 1.1, type: 'dashed', color: COLORS.os }, itemStyle: { color: COLORS.os } },
        { name: '相对强度分位', type: 'line', data: rsArr, showSymbol: false, smooth: 0.25, z: 4,
          lineStyle: { width: 1.3, type: 'dotted', color: COLORS.rs }, itemStyle: { color: COLORS.rs } },
        { name: '推演中位', type: 'line', data: med, showSymbol: false, smooth: 0.25, z: 6,
          lineStyle: { width: 2, type: 'dashed', color: '#41617e' }, itemStyle: { color: '#41617e' } },
        { name: 'base', type: 'line', data: base, stack: 'fc', showSymbol: false, lineStyle: { opacity: 0 }, itemStyle: { opacity: 0 }, silent: true, legendHoverLink: false },
        { name: 'band', type: 'line', data: band, stack: 'fc', showSymbol: false, lineStyle: { opacity: 0 }, itemStyle: { opacity: 0 }, silent: true, legendHoverLink: false, areaStyle: { color: COLORS.band } },
        { name: '行业指数', type: 'line', yAxisIndex: 1, data: idxLine, showSymbol: false, smooth: 0.25, z: 3,
          lineStyle: { width: 1, color: COLORS.idx }, itemStyle: { color: COLORS.idx } }
      ]
    };
  }

  /* [2026-09-03] 推演口径说明原本写在 buildDetailOption() 里。echarts 改为按需注入后,
   * 它就跟着等 1MB 图表库下载完才出现 —— 而这段纯文字只吃标量, 与曲线无关。
   * 抽出来单独渲染, 首屏切换行业即出, 不等图表。
   * 唯一用到的"末值"是 x.cur_score: compute.py 里 cs = score[-1], 与原 lastScore 恒等。 */
  function renderFcNote(x) {
    var el = document.getElementById('fcNote');
    if (!el) return;
    var H = DATA.horizon;
    var lastScore = x.cur_score;
    var fcEnd = (x.forecast && x.forecast.median) ? x.forecast.median[H - 1] : null;
    var dirWord = '-';
    if (typeof fcEnd === 'number' && typeof lastScore === 'number') {
      dirWord = fcEnd > lastScore + 3 ? '升温' : (fcEnd < lastScore - 3 ? '降温' : '震荡');
    }

    var vr = x.vol_ratio, vst = x.vol_state;
    // [2026-09-04] 量能解读修正(深度回测2): 原"超买放量需警惕/超卖缩量近底部"方向反了。
    // 实测 31 行业×1301 日: 深冷+放量 20d 超额 +3.46% vs 缩量 +0.46%(缩量阴跌=无人接盘);
    // 偏热放量未见回落证据。见 docs/deep_backtest_2026-09-04.md 第七节与 docs/deep_backtest2。
    var volTxt = '量能：当前量比 ' + (typeof vr === 'number' ? vr.toFixed(2) : '-') + '（' + vst + '）';
    if (vst === '放量') {
      volTxt += (typeof lastScore === 'number' && lastScore < 50)
        ? '，放量超卖=资金进场迹象，历史 20 日显著跑赢大盘。'
        : '，高位放量未见"放量即见顶"的历史证据。';
    } else if (vst === '缩量') {
      volTxt += (typeof lastScore === 'number' && lastScore < 50)
        ? '，缩量超卖反弹弱，需放量确认（历史 20 日超额≈0）。'
        : '，偏热缩量=滞涨（历史超额为负）。';
    } else { volTxt += '。'; }
    // [2026-09-04] 背离语义修正(深度回测2): 原"看跌背离=注意风险"与实测相反——
    // 顶背离(bearish)在 2025-26 牛市段触发占 90%, 之后行业多继续走强(超额恒≥0, 最强带+4%);
    // 底背离超额有限, 仅"深冷+放量"时有正超额。改为纯形态描述, 不再做方向断言。
    var divTxt2 = x.divergence === 'bullish' ? '<b style="color:#3c8168">底背离形态</b>：价格创近端新低但分数未创新低。历史统计：单看此形态超额有限，深冷+放量时方显著，宜作辅助参考。'
      : x.divergence === 'bearish' ? '<b style="color:#b1493f">顶背离形态</b>：价格创近端新高但分数未创新高。2021-09至2026-09 回测未发现该形态后回落的一致性证据（牛市段后行业多继续走强），勿按"见顶"单独减仓。'
      : '近期无明显量价/分位背离。';
    var sigTxt2 = '综合信号：<b style="color:' + sigColor(x.sig_label) + '">' + x.sig_label + '</b>（机会度 ' + (x.opp_score == null ? '-' : x.opp_score) + ' / 风险度 ' + (x.risk_score == null ? '-' : x.risk_score) + '）。';

    var pu = x.forecast.p_up;
    // [2026-09-03] p_up 已停用 isotonic 后验映射(样本外验证无一配置改善, 见 obos_core [E2] 注),
    // 交付原始概率 —— 故不再标注"已按历史样本保序校准 Brier x→y"。
    // [2026-11-27] R12: 真样本外 p_up 校准已失效(均值 0.59 vs 实际升 0.32, Brier 差于瞎猜)。
    //   动态读 bt.oos.pup, 若确认失效则加醒目警示 —— 不能让"升温概率 59%"误导成 59% 会涨。
    var _oosPup = ((DATA.backtest || {}).oos || {}).pup || {};
    // [2026-12-19] R16: 覆盖率文案必须读真样本外实测, 不能写死"约50%"。
    //   二级看板首批成熟实测覆盖 91.7%(1 asof/109行), 写死 50% 会与板上 OOS 自相矛盾。
    //   实测值带样本数一块披露; 无成熟样本时回退到"目标50%", 不谎称已实测。
    var _oosCov = ((DATA.backtest || {}).oos || {}).coverage;
    var _oosCovN = ((DATA.backtest || {}).oos || {}).n_mature_rows;
    var _covTxt = (typeof _oosCov === 'number' && isFinite(_oosCov))
      ? ('真样本外实测覆盖 ' + (_oosCov * 100).toFixed(1) + '%（' + (_oosCovN || 0) + ' 行成熟，目标 50%）')
      : '按历史覆盖率校准（设计目标 50%）';
    // [2026-12-10] R14: Brier 合格但系统性偏差仍可能很大(实测 0.2335 却高估 18.6pp),
    //   故警示条件改为「Brier 失效 或 |bias|>=10pp」, 不能只看 Brier。
    var _pupBad = ((_oosPup.brier != null && _oosPup.base_brier != null
                   && _oosPup.brier > 0.25 && _oosPup.brier > _oosPup.base_brier)
                   || Math.abs(_oosPup.bias || 0) >= 0.10);
    // [2026-12-04] R13: 校准失效既可能高估也可能低估, 文案必须跟随 bias 方向。
    var _pupDir = ((_oosPup.bias || 0) < 0 ? '概率值低估' : '概率值高估');
    var puTxt = (typeof pu === 'number' && isFinite(pu))
      ? '升温概率 <b style="color:' + (pu > 0.55 ? '#b1493f' : (pu < 0.45 ? '#3c8168' : '#41617e')) + '">'
        + (pu * 100).toFixed(0) + '%</b>（回测 AUC ' + fmt((DATA.backtest || {}).p_up_auc, 3) + '）'
        + (_pupBad
          ? '。<b style="color:#b1493f">样本外校准警示</b>：真前瞻 p_up 均值 '
            + (_oosPup.mean * 100).toFixed(0) + '% 但实际升温仅 '
            + (_oosPup.realized_up * 100).toFixed(0) + '%，' + _pupDir + '，请以中位升降方向为主'
          : '')
        + ((typeof lastScore === 'number' && lastScore >= 40 && lastScore <= 60)
          ? '。<b style="color:#41617e">中性区提示</b>：当前处 40-60 震荡带，分数在该区近乎随机游走（方向优势主要来自均值回复，见回测表「均值回复基准」行）、p_up 校准偏差大，请以中位升降方向为主'
          : '')
      : '';
    var mth = DATA.method || {};
    // [C4] 主推演描述跟随后端实际启用方法（后端可能自动切换到 combo_mkt，文案不得写死"组合推演"）
    var mainDesc = mth.forecast_main || '跨行业类比推演';
    // DM 显著性随真实 p 值动态渲染，不写死"p<0.05 显著"
    var bt2 = DATA.backtest || {};
    var dmv = (bt2.dm_combo_mkt_vs_persist && (bt2.main_method || 'knn') === 'combo_mkt') ? bt2.dm_combo_mkt_vs_persist
      : (bt2.dm_combo_vs_persist || {});
    var dmTxt = '';
    if (dmv && typeof dmv.dm_p === 'number') {
      dmTxt = dmv.dm_p < 0.05 ? '，Diebold-Mariano 块级检验 p=' + fmt(dmv.dm_p, 4) + ' 显著'
        : '，Diebold-Mariano 块级检验 p=' + fmt(dmv.dm_p, 4) + ' 不显著';
    }
    var edgeTxt = (bt2.edge_pct != null) ? bt2.edge_pct.toFixed(1) : '-';
    el.innerHTML =
      '<b>动态阈值（PIT 扩张窗口）</b>：当前超买线 <b>' + fmt(x.ob_line) + '</b> / 偏热 ' + fmt(x.hot_line) +
      ' / 偏冷 ' + fmt(x.cold_line) + ' / 超卖线 <b>' + fmt(x.os_line) +
      '</b>——四条界线全部按本行业自身历史分位（95/75/25/5）逐日推进算出，图中两条虚线随时间变化，' +
      '历史上每一天只用该日及之前的分布，不含任何未来信息。' +
      '相对强度分位（vs 沪深300）当前 <b>' + fmt(x.rs_pct_now) + '</b>（高=相对强）。' +
      volTxt +
      sigTxt2 + divTxt2 +
      '<b>跨行业类比推演</b>（类比池 ' + (x.forecast.pool || 0).toLocaleString() + ' 段，实用近邻 ' +
      (x.forecast.n_used || 0) + ' 段）：未来 ' + H + ' 日中位 ' + fmt(fcEnd) + '，倾向「<b>' + dirWord + '</b>」，' +
      puTxt + '；阴影为 P25-P75，已按历史覆盖率校准（系数 ×' + (mth.cal_factor || '-') +
      '，' + _covTxt + '）。主推演为<b>' + mainDesc + '</b>：类比池共识高则多信类比、共识低则收敛至稳健"持平"基线；近邻选取还按波动/趋势体制匹配，偏向与当前市场体制相同的历史片段。推演的价值在方向与不确定性区间，<b>不在精确点位</b>（点位误差比"持平"基线好约 ' + edgeTxt + '%' + dmTxt + '）。';
  }

  function renderDetail(code) {
    curCode = code;
    var x = null;
    for (var i = 0; i < INDS.length; i++) if (INDS[i].code === code) { x = INDS[i]; break; }
    if (!x) return;
    document.getElementById('detailTitle').textContent = x.name + ' (' + x.sw + ') — 当前 ' + fmt(x.cur_score)
      + ' 分 · ' + stateOf(x) + (x.sig !== '-' ? ' · ' + x.sig : '');
    document.getElementById('detailTitle').style.color = stateColor(x);
    /* 推演口径说明不依赖图表, 首屏即渲染; 曲线继续后台加载 */
    renderFcNote(x);
    /* 图表按需加载: 时序与 echarts 都后台拉取, 先让表格/标题等纯 DOM 内容出齐。
     * 顺序是先 ensureSeries 再 ensureEcharts —— 两者都到位才画, 但都不阻塞表格。 */
    if (!detailChart) {
      if (!seriesReady && !seriesLoading) seriesNote('详情曲线加载中…');
      ensureSeries(function () {
        ensureEcharts(function () {
          if (curCode !== code) return;   // 加载期间用户已切到别的行业, 放弃本次绘制
          var opt = buildDetailOption(x);
          if (!opt) { seriesNote('该行业详情时序不完整（数据文件异常），请刷新页面重试。'); return; }
          detailChart = makeChart('detail');
          if (detailChart && detailChart.getZr) detailChart.getZr().on('dblclick', resetZoom);
          if (detailChart) detailChart.setOption(opt, { notMerge: true });
        });
      });
    } else {
      var opt2 = buildDetailOption(x);
      if (opt2) detailChart.setOption(opt2, { notMerge: true });
      else seriesNote('该行业详情时序不完整（数据文件异常），请刷新页面重试。');
    }

    var rows = document.querySelectorAll('#rankBody tr');
    for (var r = 0; r < rows.length; r++) {
      rows[r].className = rows[r].getAttribute('data-code') === code ? 'rowclk sel' : 'rowclk';
    }
    var sel = document.getElementById('indSel');
    if (sel && sel.value !== code) sel.value = code;
  }

  /* ---------- 回测表 ---------- */
  function renderBacktest() {
    var bt = DATA.backtest || {};
    var main = bt.main_method || 'knn';
    // 动态组装：combo_mkt 仅在数据存在且后端启用时展示（主推演切换时表格自动跟随）
    var rows = [
      ['组合推演（共识度自适应 0.3–0.7）', 'combo',
        '类比池与持平基线按共识度自适应收缩保号，共识高多信类比、共识低收敛持平；方向与纯类比池完全一致，压掉点位过度外推'],
      ['纯跨行业类比推演', 'knn', '弱有效方向信号 + 已校准不确定性区间'],
      ['持平基线', 'persist', '预测未来不变；无方向判断力，但点位误差最难打败'],
      ['均值回复基准', 'meanrev', '向历史均值回归'],
      ['动量基准（线性外推）', 'momentum', '朴素趋势外推'],
      ['随机游走基准', 'randomwalk', '噪声对照']
    ];
    // [C4] 市场因子分解推演：仅当 combo_mkt 数据存在时加入表格（避免主推演切换后表格缺行）
    if (bt.combo_mkt) {
      rows.splice(1, 0, ['市场因子分解推演（β·大盘+特质）', 'combo_mkt',
        '行业分=β·沪深300分+截距+特质残差，系统性(β·大盘)与特质(残差)分别用各自类比池推演后重构']);
    }
    var dmb = bt.dm_vs_baseline || {};
    var html = '';
    rows.forEach(function (row) {
      var m = bt[row[1]];
      if (!m) return;
      var hl = row[1] === main ? ' class="main"' : '';
      var dmTxt = '<span style="color:#98a2b3">—</span>';
      if (row[1] === 'knn') {
        dmTxt = '<span style="color:#98a2b3">基准</span>';
      } else if (row[1] === 'combo' && bt.dm_combo_vs_knn) {
        var dc = bt.dm_combo_vs_knn;
        dmTxt = (dc.dm_t != null ? dc.dm_t.toFixed(2) : '-') + ' / '
          + (dc.dm_p != null ? dc.dm_p.toFixed(3) : '-')
          + (dc.dm_p != null && dc.dm_p < 0.05 ? ' <span style="color:#41617e">✓</span>' : '');
      } else if (dmb[row[1]]) {
        var d0 = dmb[row[1]];
        dmTxt = (d0.dm_t != null ? d0.dm_t.toFixed(2) : '-') + ' / '
          + (d0.dm_p != null ? d0.dm_p.toFixed(3) : '-')
          + (d0.dm_p != null && d0.dm_p < 0.05 ? ' <span style="color:#41617e">✓</span>' : '');
      }
      var dirTxt, tpTxt;
      if (m.no_direction) {
        dirTxt = '<span style="color:#98a2b3">不适用</span>';
        tpTxt = '<span style="color:#98a2b3">-</span>';
      } else {
        var good = (m.dir_acc || 0) > 0.5;
        dirTxt = '<b style="color:' + (good ? '#b1493f' : '#3c8168') + '">' + pct(m.dir_acc) + '</b>';
        var sig = (m.block_p != null && m.block_p < 0.05);
        tpTxt = (m.block_t != null ? m.block_t.toFixed(2) : '-') + ' / '
          + (m.block_p != null ? (m.block_p < 0.0001 ? '&lt;0.0001' : m.block_p.toFixed(4)) : '-')
          + (sig ? ' <span style="color:#41617e">✓</span>' : '');
      }
      html += '<tr' + hl + '><td class="lft">' + row[0] + '</td>'
        + '<td>' + dirTxt + '</td>'
        + '<td>' + tpTxt + '</td>'
        // [2026-11-06] 折外覆盖率优先: coverage_cal 是"用同一批样本拟合系数再回头评估",
        //   数学上恒等于 50%, 挂在表里会被读成"验证通过"。coverage_holdout 才是把时间块
        //   按奇偶对折、一半拟合一半评估的结果(实测 49.7%, 与 50% 相符, 说明校准可迁移)。
        + '<td>' + pct(m.coverage_raw) + ' → <b>' + pct(m.coverage_holdout != null ? m.coverage_holdout : m.coverage_cal) + '</b>'
        + '<span style="color:#98a2b3"> ×' + (m.cal != null ? m.cal.toFixed(2) : '-') + '</span></td>'
        + '<td>' + (m.mae_end != null ? m.mae_end : '-') + '</td>'
        + '<td>' + (m.rmse_path != null ? m.rmse_path : '-') + '</td>'
        + '<td>' + dmTxt + '</td>'
        + '<td>' + (m.n || 0) + '</td>'
        + '<td class="lft c-bt-note" style="color:var(--sub);white-space:normal;max-width:280px">' + row[2] + '</td></tr>';
    });
    document.getElementById('btBody').innerHTML = html;
    var econ = bt.econ || {};
    var econTxt = '';
    if (econ.ic_mean != null) {
      econTxt = '<br/><b>经济含义（2026-11-06 新增）：</b>按“预期分数变化”买高卖低，未来 30 日'
        + '<b>相对沪深300 超额收益</b>的横截面 IC 均值 <b>' + (econ.ic_mean > 0 ? '+' : '') + econ.ic_mean.toFixed(3)
        + '</b>（块级 t=' + econ.ic_t + '），三分位多空 <b>'
        + (econ.spread_pct > 0 ? '+' : '') + econ.spread_pct.toFixed(2) + '%</b>（t=' + econ.spread_t + '）。'
        + '<span style="color:var(--sub)">换 6 个网格相位复核，IC 全程为正但量级仅 0.05~0.10、t 多在 2 以下'
        + '—— 它是“很弱的偏好倾斜”，不是收益来源；方向准确率（分数往哪走）与该 IC（超额收益往哪走）不是同一件事。</span>';
    }
    document.getElementById('btNote').innerHTML = '<b>结论：</b>' + (bt.conclusion || '回测数据不足')
      + '<br/><span style="color:var(--sub)">口径：' + (bt.industries_tested || 0) + ' 个行业 × '
      + (bt.n_blocks_total || 0) + ' 个<b>互不重叠</b>时间块（步长 ' + (bt.step || 30)
      + ' 日 = 预测期长度），共 ' + ((bt.knn || {}).n || 0) + ' 个样本。'
      + '<b>非重叠采样 = 每 ' + (bt.step || 30) + ' 个交易日才纳入 1 个新样本</b>，'
      + '因此这一列在 ' + (bt.step || 30) + ' 天内基本不变属正常（不是面板没更新）。'
      + '显著性用<b>块级 t 检验</b>（31个行业同一天算1个观测），因为同期行业高度相关，'
      + '若按独立样本算 p 值会被夸大若干个数量级。方向准确率 &gt;50% 优于抛硬币 —— '
      + '<b>但真正的对照组是"均值回复基准"那一行</b>：分数本身强均值回复，只与 50% 比会把'
      + '"内生回归"误读成"选行业能力"。覆盖率 = 真实路径落在 P25-P75 的比例，理论值 50%；'
      + '<b>"→"右侧为折外覆盖率</b>（时间块奇偶对折，一半拟合系数、另一半评估），'
      + '样本内"校准后"恒等于 50%、不含验证信息，故不再作为主展示。'
      + '"持平基线"方向准确率不适用（它从不预测方向变化），列出它是为了检验点预测有无真实价值。</span>'
      + econTxt;
  }

  

  

  

  function bindEvents() {
    var sel = document.getElementById('indSel');
    INDS.forEach(function (x) { var o = document.createElement('option'); o.value = x.code; o.textContent = x.name; sel.appendChild(o); });
    sel.value = curCode;
    sel.addEventListener('change', function () { renderDetail(sel.value); });
    document.getElementById('rankBody').addEventListener('click', function (e) {
      var tr = e.target;
      while (tr && tr.tagName !== 'TR') tr = tr.parentNode;
      if (tr && tr.getAttribute('data-code')) renderDetail(tr.getAttribute('data-code'));
    });
    window.addEventListener('resize', function () { charts.forEach(function (c) { c.resize(); }); });
    window.addEventListener('orientationchange', function () { setTimeout(function () { if (detailChart) renderDetail(curCode); }, 250); });
  }

  renderQuality();
  renderSummary();
  renderMarket();
  renderTable();
  renderBacktest();
  bindEvents();
  renderDetail(curCode);
  /* 能执行到这里 = 数据已就绪且表格已渲染。移除首屏加载态, 图表仍在后台补加载。 */
  var _bm = document.getElementById('bootMask');
  if (_bm && _bm.parentNode) _bm.parentNode.removeChild(_bm);
})();
