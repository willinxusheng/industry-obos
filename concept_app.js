/* 概念板块独立看板前端逻辑（不依赖 app.js / sub_app.js） */
(function () {
  'use strict';
  if (typeof DATA === 'undefined' || !DATA.concepts) {
    document.getElementById('heroSub').textContent = '数据未加载：concept_data.js 缺失';
    return;
  }
  var COLORS = { ob: '#b1493f', hot: '#d07868', mid: '#8b98a6', cold: '#6ba992', os: '#3c8168' };
  var ST = { '超买': COLORS.ob, '偏热': COLORS.hot, '中性': COLORS.mid, '偏冷': COLORS.cold, '超卖': COLORS.os };
  var fmt = function (x, d) {
    if (x === null || x === undefined || !isFinite(x)) return '-';
    return Number(x).toFixed(d === undefined ? 1 : d);
  };
  var sgn = function (x, suffix) {
    if (x === null || x === undefined || !isFinite(x)) return '<span class="note">-</span>';
    var cls = x > 0 ? 'red' : (x < 0 ? 'green' : '');
    return '<span class="' + cls + '">' + (x > 0 ? '+' : '') + fmt(x) + (suffix || '') + '</span>';
  };
  var esc = function (s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  };

  var asof = DATA.asof || '-';
  var list = DATA.concepts || [];
  var mkt = DATA.market || {};
  var groups = [];
  list.forEach(function (x) { if (groups.indexOf(x.group) < 0) groups.push(x.group); });
  var curGroup = '全部';
  var selCode = null;
  var seriesLoaded = false;
  var echartsLoaded = false;

  document.getElementById('heroSub').innerHTML =
    '数据截至 <b>' + esc(asof) + '</b> · <b>' + list.length + '</b> 个概念板块 · ' +
    '共同窗口 ' + esc(DATA.first_date) + ' ~ ' + esc(asof) + '（' + (DATA.n_dates || '-') + ' 交易日）· ' +
    '不复权日线，与申万主/二级看板同口径';

  function renderMetrics() {
    var cold = list.filter(function (x) { return x.state === '偏冷' || x.state === '超卖'; }).length;
    var hot = list.filter(function (x) { return x.state === '偏热' || x.state === '超买'; }).length;
    var ob = list.filter(function (x) { return x.state === '超买'; }).length;
    var os = list.filter(function (x) { return x.state === '超卖'; }).length;
    var robot = list.filter(function (x) { return x.group === '机器人'; })[0] || list[0];
    var fcEnd = robot && robot.forecast && robot.forecast.median ?
      robot.forecast.median[robot.forecast.median.length - 1] : null;
    var items = [
      ['概念等权分', fmt(mkt.cur_score), '状态 ' + (mkt.state || '-') + ' · 超买线 ' + fmt(mkt.ob_line) + ' / 超卖线 ' + fmt(mkt.os_line)],
      ['偏冷 / 偏热', cold + ' / ' + hot, '共 ' + list.length + ' 个概念（超买 ' + ob + ' · 超卖 ' + os + '）'],
      [robot ? robot.name : '机器人概念', robot ? fmt(robot.cur_score) : '-',
        (robot ? robot.state : '-') + ' · 5日Δ ' + fmt(robot && robot.chg5)],
      ['机器人 30日推演中位', fmt(fcEnd), '当前 ' + fmt(robot && robot.cur_score) + ' · p_up ' + fmt(robot && robot.forecast && robot.forecast.p_up, 3)]
    ];
    document.getElementById('metricGrid').innerHTML = items.map(function (it) {
      return '<div class="metric"><div class="lb">' + esc(it[0]) + '</div>' +
        '<div class="val">' + esc(it[1]) + '</div><div class="hint">' + esc(it[2]) + '</div></div>';
    }).join('');
  }

  function renderGroupBar() {
    var all = ['全部'].concat(groups);
    document.getElementById('groupBar').innerHTML = all.map(function (g) {
      return '<button type="button" class="' + (g === curGroup ? 'on' : '') +
        '" data-g="' + esc(g) + '">' + esc(g) + '</button>';
    }).join('');
    Array.prototype.forEach.call(document.querySelectorAll('#groupBar button'), function (b) {
      b.onclick = function () { curGroup = b.getAttribute('data-g'); renderGroupBar(); renderTable(); };
    });
  }

  function renderTable() {
    var rows = curGroup === '全部' ? list : list.filter(function (x) { return x.group === curGroup; });
    rows = rows.slice().sort(function (a, b) { return (b.cur_score || 0) - (a.cur_score || 0); });
    document.getElementById('tbody').innerHTML = rows.map(function (x) {
      var f = x.forecast || {};
      var med = f.median && f.median.length ? f.median[f.median.length - 1] : null;
      return '<tr data-code="' + esc(x.code) + '" class="' + (x.code === selCode ? 'sel' : '') + '">' +
        '<td class="lft"><b>' + esc(x.name) + '</b> <span class="note">' + esc(x.code) + '</span></td>' +
        '<td class="lft"><span class="tag">' + esc(x.group) + '</span></td>' +
        '<td><b>' + fmt(x.cur_score) + '</b></td>' +
        '<td><span class="chip" style="background:' + (ST[x.state] || COLORS.mid) + '">' + esc(x.state) + '</span></td>' +
        '<td>' + sgn(x.chg5) + '</td>' +
        '<td>' + sgn(x.ret20, '%') + '</td>' +
        '<td>' + sgn(x.ret60, '%') + '</td>' +
        '<td>' + sgn(x.ret250, '%') + '</td>' +
        '<td>' + fmt(x.vol_ratio, 2) + ' <span class="note">' + esc(x.vol_state) + '</span></td>' +
        '<td class="blue">' + fmt(med) + '</td>' +
        '<td>' + fmt(f.p_up, 3) + '</td>' +
        '</tr>';
    }).join('');
    Array.prototype.forEach.call(document.querySelectorAll('#tbody tr'), function (tr) {
      tr.onclick = function () { showDetail(tr.getAttribute('data-code')); };
    });
  }

  function loadScript(src, cb) {
    var s = document.createElement('script');
    s.src = src; s.onload = cb;
    s.onerror = function () { document.getElementById('detailNote').textContent = '加载失败: ' + src; };
    document.head.appendChild(s);
  }
  function ensureEcharts(cb) {
    if (echartsLoaded && typeof echarts !== 'undefined') return cb();
    loadScript('echarts.min.js', function () { echartsLoaded = true; cb(); });
  }
  function ensureSeries(cb) {
    if (seriesLoaded && typeof CONCEPT_SERIES !== 'undefined') return cb();
    // 版本一致性：防止 Pages CDN 把 data.js 与 series.js 缓存到不同交易日
    loadScript('concept_series.js', function () {
      if (typeof CONCEPT_SERIES_ASOF !== 'undefined' && CONCEPT_SERIES_ASOF !== DATA.asof) {
        document.getElementById('detailNote').textContent =
          '数据版本不一致（榜单 ' + DATA.asof + ' / 曲线 ' + CONCEPT_SERIES_ASOF + '），请强制刷新页面';
        return;
      }
      seriesLoaded = true; cb();
    });
  }

  function showDetail(code) {
    selCode = code;
    renderTable();
    var x = list.filter(function (v) { return v.code === code; })[0];
    if (!x) return;
    document.getElementById('detailCard').style.display = '';
    document.getElementById('detailTitle').innerHTML =
      esc(x.name) + ' <span class="note">' + esc(x.code) + ' · ' + esc(x.group) + '</span>';
    document.getElementById('detailNote').innerHTML =
      '当前 ' + fmt(x.cur_score) + ' 分（' + esc(x.state) + '）· 动态阈值：超买 ' + fmt(x.ob_line) +
      ' / 偏热 ' + fmt(x.hot_line) + ' / 偏冷 ' + fmt(x.cold_line) + ' / 超卖 ' + fmt(x.os_line) +
      ' · 30日推演 p_up ' + fmt(x.forecast && x.forecast.p_up, 3) +
      ' · <b>区间未做历史宽度校准，P25-P75 仅作类比池离散度参考，不作交易依据</b>';
    ensureSeries(function () { ensureEcharts(function () { drawChart(x); }); });
  }

  function drawChart(x) {
    var s = (typeof CONCEPT_SERIES !== 'undefined' && CONCEPT_SERIES[x.code]) || {};
    var dates = (DATA.benchmark && DATA.benchmark.dates) || [];
    var f = x.forecast || {};
    var future = f.future_dates || [];
    var box = document.getElementById('chart');
    box.style.display = 'block';
    if (!window.__conceptChart) window.__conceptChart = echarts.init(box);
    var series = [
      { name: '超买超卖分', type: 'line', data: s.score || [], showSymbol: false, lineStyle: { width: 1.8, color: '#41617e' } },
      { name: '动态超买线', type: 'line', data: s.ob_series || [], showSymbol: false, lineStyle: { width: 1, color: '#b1493f', type: 'dashed' } },
      { name: '动态超卖线', type: 'line', data: s.os_series || [], showSymbol: false, lineStyle: { width: 1, color: '#3c8168', type: 'dashed' } }
    ];
    if (f.median && f.median.length) {
      var pad = new Array(Math.max(0, dates.length - 1)).concat([x.cur_score]);
      series.push({ name: '30日推演中位', type: 'line',
        data: pad.concat(f.median), showSymbol: false,
        lineStyle: { width: 1.6, color: '#a98b5d', type: 'dotted' } });
    }
    window.__conceptChart.setOption({
      tooltip: { trigger: 'axis' },
      legend: { data: series.map(function (v) { return v.name; }), bottom: 0 },
      grid: { left: 44, right: 16, top: 24, bottom: 52 },
      xAxis: { type: 'category', data: dates.concat(future), boundaryGap: false },
      yAxis: { type: 'value', min: 0, max: 100 },
      series: series
    }, true);
    window.__conceptChart.resize();
  }

  document.getElementById('scopeNote').innerHTML =
    '<b>样本边界</b>：本面板使用腾讯聚源概念板块（<b>pt02</b>），与申万行业（pt01）是两套独立分类，' +
    '成分股随热点调样、历史可比性弱于行业指数。且首版未做区间宽度校准，' +
    '<b>不做样本外绩效或超额收益宣称</b>；30 日推演只提供方向与离散度参考。';

  var excl = (DATA.excluded_topics || []).map(function (t) {
    return esc(t.name) + '(' + t.bars + '日)';
  }).join('、');
  document.getElementById('methodNote').innerHTML =
    '<p style="margin:0 0 8px"><b>评分口径</b>：' + esc((DATA.method || {}).score) +
    '；' + esc((DATA.method || {}).threshold) + '。</p>' +
    '<p style="margin:0 0 8px"><b>推演口径</b>：' + esc((DATA.method || {}).forecast) + '。</p>' +
    '<p style="margin:0 0 8px"><b>入选门槛</b>：20 个板块全部 1300 交易日、同起止 ' +
    esc(DATA.first_date) + ' ~ ' + esc(asof) + '、不复权（day）；共同日历逐日对齐。</p>' +
    '<p style="margin:0"><b>门槛外热门主题</b>（历史不足 1280 日或起点偏离，未纳入统一窗口）：' +
    (excl || '无') + '。若强行纳入会截短全部板块的 PIT 缓冲与类比池，故如实披露。</p>';

  renderMetrics();
  renderGroupBar();
  renderTable();
})();
