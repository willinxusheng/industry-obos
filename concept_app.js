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
  var coreList = DATA.concepts || [];
  var extList = DATA.ext_concepts || [];
  var list = coreList.concat(extList);
  var mkt = DATA.market || {};
  var groups = [];
  list.forEach(function (x) { if (groups.indexOf(x.group) < 0) groups.push(x.group); });
  var curGroup = '全部';
  var curQuery = '';
  var selCode = null;
  var loadedShards = {};
  var echartsLoaded = false;
  var curWatchTab = 'focus';

  var uni = DATA.universe || { themes: 730, excluded_short: (DATA.excluded_topics || []).length, coverage_pct: 94.8 };
  var covTxt = list.length + '/' + uni.themes + '=' + uni.coverage_pct + '%';
  document.getElementById('heroSub').innerHTML =
    '数据截至 <b>' + esc(asof) + '</b> · 全量主题 <b>' + list.length + '</b> 个（核心 ' + coreList.length +
    ' · 扩展 ' + extList.length + '，覆盖率 ' + covTxt + '）· 核心窗口 ' + esc(DATA.first_date) + ' ~ ' + esc(asof) +
    '（' + (DATA.n_dates || '-') + ' 交易日）· 不复权日线，与申万主/二级看板同口径';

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

  /* 每日关注清单：政策/产业白名单 × 逆向位置与企稳规则（CI 每日收盘后重算） */
  function renderWatch() {
    var w = DATA.daily_watch;
    var metaEl = document.getElementById('watchMeta');
    var tabsEl = document.getElementById('watchTabs');
    var bodyEl = document.getElementById('watchBody');
    var warnEl = document.getElementById('watchWarn');
    if (!w || !w.focus) {
      if (metaEl) metaEl.textContent = '未生成（旧版数据）';
      if (bodyEl) bodyEl.innerHTML = '<div class="note">当前数据未含每日关注清单，等待下一次 CI 收盘构建。</div>';
      return;
    }
    if (metaEl) {
      metaEl.innerHTML = 'asof <b>' + esc(w.asof || asof) + '</b> · 规则 ' + esc(w.rules_version || '-') +
        ' · 白名单 ' + (w.whitelist_n || 0) + ' 个 · 收盘后每日自动重算' +
        (w.baseline_day ? ' · <b>首日基线</b>' : ' · 已积累 ' + (w.history_days || 1) + ' 日快照');
    }
    var tabs = [
      ['focus', '✅ 分批关注 ' + (w.focus || []).length],
      ['wait', '👀 跟踪观察 ' + (w.wait || []).length],
      ['avoid', '⛔ 回避追高 ' + (w.avoid || []).length],
      ['family', '📊 主题族温度 ' + (w.family_summary || []).length]
    ];
    if (tabsEl) {
      tabsEl.innerHTML = tabs.map(function (t) {
        return '<button type="button" class="' + (curWatchTab === t[0] ? 'on' : '') +
          '" onclick="if(window.__conceptWatchTab)window.__conceptWatchTab(\'' + t[0] + '\')">' +
          esc(t[1]) + '</button>';
      }).join('');
    }
    var rows = curWatchTab === 'family' ? (w.family_summary || []) : (w[curWatchTab] || []);
    if (curWatchTab === 'family') {
      if (bodyEl) {
        bodyEl.innerHTML = '<div class="fam-grid">' + rows.map(function (f) {
          var cls = f.temperature === '偏冷可关注' ? 'green' : (f.temperature === '偏热宜等待' ? 'red' : 'blue');
          return '<div class="fam-box"><div class="fh"><span>' + esc(f.family) + '</span>' +
            '<span class="' + cls + '">' + esc(f.temperature || '-') + '</span></div>' +
            '<div class="watch-meta" style="margin-top:6px"><span>均分 <b>' + fmt(f.avg_score) + '</b></span>' +
            '<span>最低 <b>' + fmt(f.min_score) + '</b></span><span>偏冷 <b>' + (f.cold_n || 0) + '/' + (f.n || 0) + '</b></span>' +
            '<span>入选 <b>' + (f.focus_n || 0) + '</b></span></div>' +
            '<div class="fa">' + esc(f.anchor || '') + '</div></div>';
        }).join('') + '</div>';
      }
    } else if (curWatchTab === 'avoid') {
      if (bodyEl) {
        bodyEl.innerHTML = rows.map(function (x) {
          return '<div class="watch-item" onclick="if(window.__conceptShowDetail)window.__conceptShowDetail(\'' +
            esc(x.code) + '\')">' +
            '<div class="watch-head"><b>' + esc(x.name) + '</b><span class="fam">' + esc(x.family) + '</span>' +
            '<span class="code">' + esc(x.code) + '</span></div>' +
            '<div class="watch-meta"><span>OBOS <b>' + fmt(x.score) + '</b>（' + esc(x.state) + '）</span>' +
            '<span>5日 ' + sgn(x.chg5, '%') + '</span><span>60日 ' + sgn(x.ret60, '%') + '</span></div>' +
            '<div class="watch-why">' + esc(x.reason || '') + '</div>' +
            '<div class="watch-foot">' + esc(x.action || '') + '</div></div>';
        }).join('') || '<div class="note">今日无回避标的。</div>';
      }
    } else {
      if (bodyEl) {
        bodyEl.innerHTML = rows.map(function (x) {
          var flags = (x.new_in ? '<span class="flag">NEW</span>' : '') +
            (x.core_anchor ? '<span class="flag">核心卡点</span>' : '') +
            (x.streak > 1 ? '<span class="flag">连续' + x.streak + '日</span>' : '');
          return '<div class="watch-item" onclick="if(window.__conceptShowDetail)window.__conceptShowDetail(\'' +
            esc(x.code) + '\')">' +
            '<div class="watch-head"><b>' + esc(x.name) + '</b><span class="fam">' + esc(x.family) + '</span>' +
            flags + '<span class="code">' + esc(x.code) + '</span></div>' +
            '<div class="watch-meta"><span>OBOS <b>' + fmt(x.score) + '</b>（' + esc(x.state) + '）</span>' +
            '<span>5日 ' + sgn(x.chg5, '%') + '</span><span>20日 ' + sgn(x.ret20, '%') + '</span>' +
            '<span>60日 ' + sgn(x.ret60, '%') + '</span><span>250日 ' + sgn(x.ret250, '%') + '</span>' +
            '<span>量能 ' + esc(x.vol_state || '-') + '</span></div>' +
            '<div class="watch-why">' + esc(x.reason || '') + '</div>' +
            '<div class="watch-foot"><b>操作口径</b>：' + esc(x.trigger || '') +
            '　｜　<b>失效条件</b>：' + esc(x.invalidate || '') + '　｜　点击查看曲线与推演</div></div>';
        }).join('') || '<div class="note">今日无满足全部硬门禁的标的，保持空仓等待。</div>';
      }
    }
    if (warnEl) {
      warnEl.innerHTML = '<b>边界声明</b>：' + esc(w.disclaimer || '') +
        '<br/>' + esc(w.backtest_boundary || '') +
        ' 规则明细见 <b>concept_watch.py</b>；白名单随政策与产业验证人工维护，清单每日随收盘数据自动更新。';
    }
  }

  function renderGroupBar() {
    var all = ['全部'].concat(groups);
    document.getElementById('groupBar').innerHTML = all.map(function (g) {
      var cnt = g === '全部' ? list.length : list.filter(function (x) { return x.group === g; }).length;
      return '<button type="button" class="' + (g === curGroup ? 'on' : '') +
        '" data-g="' + esc(g) + '">' + esc(g) + ' <small>' + cnt + '</small></button>';
    }).join('');
    Array.prototype.forEach.call(document.querySelectorAll('#groupBar button'), function (b) {
      b.onclick = function () { curGroup = b.getAttribute('data-g'); renderGroupBar(); renderTable(); };
    });
  }

  function renderTable() {
    var q = curQuery.trim().toLowerCase();
    var rows = list.filter(function (x) {
      if (curGroup !== '全部' && x.group !== curGroup) return false;
      if (!q) return true;
      return (x.name || '').toLowerCase().indexOf(q) >= 0 ||
             (x.code || '').toLowerCase().indexOf(q) >= 0 ||
             (x.group || '').toLowerCase().indexOf(q) >= 0;
    });
    rows = rows.slice().sort(function (a, b) { return (b.cur_score || 0) - (a.cur_score || 0); });
    var info = document.getElementById('listInfo');
    if (info) info.textContent = '显示 ' + rows.length + ' / ' + list.length + ' 个主题概念';
    document.getElementById('tbody').innerHTML = rows.map(function (x) {
      var f = x.forecast || {};
      var med = f.median && f.median.length ? f.median[f.median.length - 1] : null;
      return '<tr data-code="' + esc(x.code) + '" class="' + (x.code === selCode ? 'sel' : '') + '">' +
        '<td class="lft"><b>' + esc(x.name) + '</b> <span class="note">' + esc(x.code) + '</span></td>' +
        '<td class="lft"><span class="tag">' + esc(x.group) + '</span></td>' +
        '<td><span class="tag" title="' + (x.track === 'ext' ? '扩展轨：独立历史与 PIT 阈值' : '核心轨：1300 日共同日历') +
          '">' + (x.track === 'ext' ? (x.bars < 550 ? '短史 ' : '扩展 ') : '核心 ') + (x.bars || '-') + '日</span></td>' +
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
  function ensureSeries(code, cb) {
    var smap = DATA.CONCEPT_SHARD_MAP || {};
    var si = smap[code];
    if (si === undefined || si === null) {
      document.getElementById('detailNote').textContent = '时序索引缺失: ' + code;
      return;
    }
    if (loadedShards[si] && typeof CONCEPT_SERIES !== 'undefined' && CONCEPT_SERIES[code]) return cb();
    // 按分片按需加载；版本一致性防止 Pages CDN 把 data.js 与 series_XX.js 缓存到不同交易日
    var path = 'concept_series_' + (si < 10 ? '0' : '') + si + '.js';
    loadScript(path, function () {
      if (typeof CONCEPT_ASOF !== 'undefined' && CONCEPT_ASOF !== DATA.asof) {
        document.getElementById('detailNote').textContent =
          '数据版本不一致（榜单 ' + DATA.asof + ' / 曲线 ' + CONCEPT_ASOF + '），请强制刷新页面';
        return;
      }
      if (typeof CONCEPT_SERIES_SHARD !== 'undefined') {
        for (var k in CONCEPT_SERIES_SHARD) {
          if (Object.prototype.hasOwnProperty.call(CONCEPT_SERIES_SHARD, k)) CONCEPT_SERIES[k] = CONCEPT_SERIES_SHARD[k];
        }
      }
      loadedShards[si] = true; cb();
    });
  }

  var DATES = (DATA.benchmark && DATA.benchmark.dates) || [];
  var HORIZON = DATA.horizon || 30;
  var DETAIL_DEFAULT_DAYS = 250; // 与主/二级看板一致：默认最近约 1 年 + 30 日推演段
  var zoomFull = false;

  /* 首屏直出方向与区间解读（与 echarts / series.js 解耦，点击即出） */
  function renderFcNote(x) {
    var el = document.getElementById('fcNote');
    if (!el) return;
    var f = x.forecast || {};
    var fcEnd = f.median && f.median.length ? f.median[f.median.length - 1] : null;
    var lo = f.p25 && f.p25.length ? f.p25[f.p25.length - 1] : null;
    var hi = f.p75 && f.p75.length ? f.p75[f.p75.length - 1] : null;
    var dirWord = '-';
    if (typeof fcEnd === 'number' && typeof x.cur_score === 'number') {
      dirWord = fcEnd > x.cur_score + 3 ? '升温' : (fcEnd < x.cur_score - 3 ? '降温' : '震荡');
    }
    var endDate = (f.future_dates || [])[HORIZON - 1] || '-';
    el.innerHTML =
      '<b>30 日未来走势推演：' + dirWord + '</b> · 当前 ' + fmt(x.cur_score) +
      ' → 推演中位 ' + fmt(fcEnd) + '（' + esc(endDate) + '）' +
      ' · 类比池 P25–P75 末值 ' + fmt(lo) + ' ~ ' + fmt(hi) +
      ' · p_up ' + fmt(f.p_up, 3) + '（类比池 ' + (f.pool || 0).toLocaleString() +
      ' 段 / 实用近邻 ' + (f.n_used || 0) + '）' +
      '<br/><span class="note">与一级/二级看板同口径的 30 交易日类比推演（AnalogLib + base_combo，严格 PIT 无未来泄漏）。' +
      '概念面板首版<b>未做历史区间宽度校准</b>，带宽仅代表类比池离散度，<b>推演的价值在方向与不确定性，不在精确点位，不作交易依据</b>。</span>';
  }

  function showDetail(code) {
    selCode = code;
    zoomFull = false;
    renderTable();
    var x = list.filter(function (v) { return v.code === code; })[0];
    if (!x) return;
    document.getElementById('detailCard').style.display = '';
    document.getElementById('detailTitle').innerHTML =
      esc(x.name) + ' <span class="note">' + esc(x.code) + ' · ' + esc(x.group) + '</span>';
    document.getElementById('detailNote').innerHTML =
      (x.track === 'ext'
        ? (x.bars < 550 ? '<b>短史扩展轨</b>' : '<b>扩展轨</b>') +
          '（独立历史 ' + (x.bars || '-') + ' 日，PIT 分位缓冲 ' + (x.pit_min || '-') + ' 日） · '
        : '<b>核心轨</b>（1300 日共同日历，PIT 缓冲 500 日） · ') +
      '当前 ' + fmt(x.cur_score) + ' 分（' + esc(x.state) + '）· 动态阈值：超买 ' + fmt(x.ob_line) +
      ' / 偏热 ' + fmt(x.hot_line) + ' / 偏冷 ' + fmt(x.cold_line) + ' / 超卖 ' + fmt(x.os_line) +
      ' · 30日推演 p_up ' + fmt(x.forecast && x.forecast.p_up, 3) +
      ' · <b>区间未做历史宽度校准，P25-P75 仅作类比池离散度参考，不作交易依据</b>';
    renderFcNote(x);
    ensureSeries(code, function () { ensureEcharts(function () { drawChart(x); }); });
  }

  function drawChart(x) {
    var s = (typeof CONCEPT_SERIES !== 'undefined' && CONCEPT_SERIES[x.code]) || {};
    var f = x.forecast || {};
    var future = f.future_dates || [];
    var score = s.score || x.score || [];
    // 核心轨=1300 日共同日历；扩展轨=各自历史，末日相同，故取核心日历尾部 n 日
    var n = score.length || DATES.length;
    var labels = DATES.slice(Math.max(0, DATES.length - n)).concat(future);
    var box = document.getElementById('chart');
    box.style.display = 'block';
    if (!window.__conceptChart) window.__conceptChart = echarts.init(box);
    var chart = window.__conceptChart;

    // 历史曲线 + 未来 30 日空位（与推演中位在同一时间轴上衔接）
    var hist = score.slice();
    for (var i = 0; i < HORIZON; i++) hist.push(null);

    var hasFc = !!(f.median && f.median.length && f.p25 && f.p75);
    var med = [], base = [], band = [];
    for (var j = 0; j < n - 1; j++) { med.push(null); base.push(null); band.push(null); }
    med.push(hasFc ? x.cur_score : null);
    base.push(hasFc ? x.cur_score : null);
    band.push(hasFc ? 0 : null);
    for (var k = 0; k < HORIZON; k++) {
      if (hasFc && f.median[k] !== null && f.p25[k] !== null && f.p75[k] !== null) {
        med.push(f.median[k]);
        base.push(f.p25[k]);
        band.push(+(+f.p75[k] - +f.p25[k]).toFixed(1));
      } else { med.push(null); base.push(null); band.push(null); }
    }

    // PIT 动态阈值、相对强度分位、概念指数：未来段一律留空，绝不外推历史值
    var obS = (s.ob_series || []).slice(), osS = (s.os_series || []).slice();
    var rsArr = (s.rs_pct || []).slice(), idxLine = (s.close || []).slice();
    for (var q = 0; q < HORIZON; q++) {
      obS.push(null); osS.push(null); rsArr.push(null); idxLine.push(null);
    }

    // 底部时间轴：每月首个交易日打完整 YYYY-MM-DD 标签（首尾必标）+ hideOverlap
    var showIdx = [];
    for (var si = 0; si < labels.length; si++) {
      if (si === 0) { showIdx.push(true); continue; }
      showIdx.push(labels[si].slice(0, 7) !== labels[si - 1].slice(0, 7));
    }
    if (labels.length) showIdx[labels.length - 1] = true;

    var showStart = zoomFull ? 0 : Math.max(0, n - DETAIL_DEFAULT_DAYS);
    var showEnd = labels.length - 1;
    var o = x.ob_line, u = x.os_line, h = x.hot_line, c = x.cold_line;
    var series = [
      { name: '超买超卖分', type: 'line', data: hist, showSymbol: false, smooth: 0.25, z: 5, lineStyle: { width: 1.6 } },
      { name: '动态超买线', type: 'line', data: obS, showSymbol: false, smooth: 0.2, z: 2,
        lineStyle: { width: 1.1, type: 'dashed', color: COLORS.ob }, itemStyle: { color: COLORS.ob } },
      { name: '动态超卖线', type: 'line', data: osS, showSymbol: false, smooth: 0.2, z: 2,
        lineStyle: { width: 1.1, type: 'dashed', color: COLORS.os }, itemStyle: { color: COLORS.os } },
      { name: '相对强度分位', type: 'line', data: rsArr, showSymbol: false, smooth: 0.25, z: 4,
        lineStyle: { width: 1.2, type: 'dotted', color: COLORS.mid }, itemStyle: { color: COLORS.mid } },
      { name: '推演中位', type: 'line', data: med, showSymbol: false, smooth: 0.25, z: 6,
        lineStyle: { width: 2, type: 'dashed', color: '#41617e' }, itemStyle: { color: '#41617e' },
        markArea: hasFc && future.length >= 2 ? {
          silent: true, itemStyle: { color: 'rgba(169,139,93,.10)' },
          label: { show: true, position: 'insideTop', color: '#a98b5d', fontSize: 11 },
          data: [[{ xAxis: future[0], name: '30日推演' }, { xAxis: future[future.length - 1] }]]
        } : undefined },
      // base + band 堆叠出 P25–P75 不确定性带（与主/二级同款，未做宽度校准）
      { name: 'base', type: 'line', data: base, stack: 'fc', showSymbol: false,
        lineStyle: { opacity: 0 }, itemStyle: { opacity: 0 }, silent: true, legendHoverLink: false },
      { name: 'band', type: 'line', data: band, stack: 'fc', showSymbol: false,
        lineStyle: { opacity: 0 }, itemStyle: { opacity: 0 }, silent: true, legendHoverLink: false,
        areaStyle: { color: 'rgba(169,139,93,.22)' } },
      { name: '概念指数', type: 'line', yAxisIndex: 1, data: idxLine, showSymbol: false, smooth: 0.25, z: 3,
        lineStyle: { width: 1, color: '#a98b5d' }, itemStyle: { color: '#a98b5d' } }
    ];

    chart.setOption({
      animationDuration: 600,
      tooltip: { trigger: 'axis',
        formatter: function (ps) {
          if (!ps || !ps.length) return '';
          var idx = ps[0].dataIndex;
          var txt = ps[0].axisValueLabel;
          ps.forEach(function (p) {
            if (p.value === null || p.value === undefined) return;
            if (p.seriesName === 'base' || p.seriesName === 'band') return;
            var line = p.marker + p.seriesName + ': ' + fmt(p.value, p.seriesName === '概念指数' ? 2 : 1);
            if (p.seriesName === '推演中位' && idx >= n && f.p25 && f.p75) {
              var kk = idx - n;
              if (f.p25[kk] !== null && f.p75[kk] !== null) {
                line += ' <span class="note">[P25–P75 ' + fmt(f.p25[kk]) + '~' + fmt(f.p75[kk]) + ']</span>';
              }
            }
            txt += '<br/>' + line;
          });
          return txt;
        } },
      legend: { data: ['超买超卖分', '相对强度分位', '推演中位', '概念指数', '动态超买线', '动态超卖线'],
        top: 2, itemGap: 14, textStyle: { fontSize: 11, color: '#687482' } },
      grid: { left: 44, right: 58, top: 34, bottom: 62 },
      xAxis: { type: 'category', data: labels, boundaryGap: false,
        axisLabel: { color: '#687482', fontSize: 10, hideOverlap: true,
          formatter: function (v, idx) { return showIdx[idx] ? v : ''; } },
        axisLine: { lineStyle: { color: '#d8dce2' } } },
      yAxis: [
        { type: 'value', min: 0, max: 100, name: '分(0-100)', nameTextStyle: { fontSize: 11, color: '#687482' },
          splitLine: { lineStyle: { color: '#f0f2f6' } }, axisLabel: { color: '#687482' } },
        { type: 'value', scale: true, name: '概念指数', position: 'right',
          nameTextStyle: { fontSize: 11, color: '#a98b5d' }, axisLabel: { color: '#a98b5d' }, splitLine: { show: false } }
      ],
      // 历史分着色与该概念当前 PIT 五档阈值一致（与主/二级同口径）
      visualMap: { show: false, seriesIndex: 0, dimension: 1, pieces: [
        { gte: o, color: COLORS.ob },
        { gte: h, lt: o, color: COLORS.hot },
        { gt: c, lt: h, color: COLORS.mid },
        { gt: u, lte: c, color: COLORS.cold },
        { lte: u, color: COLORS.os }
      ] },
      dataZoom: [
        { type: 'inside', xAxisIndex: 0, startValue: showStart, endValue: showEnd },
        { type: 'slider', xAxisIndex: 0, height: 18, bottom: 6,
          startValue: showStart, endValue: showEnd,
          borderColor: '#d8dce2', fillerColor: 'rgba(169,139,93,.14)' }
      ],
      series: series
    }, true);
    chart.resize();
    // 双击在「最近约 1 年 + 推演段」与「全量历史」间切换（同主看板交互）
    if (!window.__conceptDblBound && chart.getZr && chart.getZr()) {
      window.__conceptDblBound = true;
      chart.getZr().on('dblclick', function () { zoomFull = !zoomFull; drawChart(x); });
    }
  }

  document.getElementById('scopeNote').innerHTML =
    '<b>样本边界</b>：本面板使用腾讯聚源概念板块（<b>pt02</b>），与申万行业（pt01）是两套独立分类，' +
    '成分股随热点调样、历史可比性弱于行业指数。<b>全量双轨口径</b>：核心轨 ' + coreList.length +
    ' 个共用 1300 日日历；扩展轨 ' + extList.length +
    ' 个起点不一（' + (DATA.method || {}).ext_min_bars + '~1298 日），按各自历史独立计算同口径分数与推演，' +
    '仅作横向参考、可比性弱于核心轨（其中历史 <500 日为短史轨，PIT 阈值缓冲短于核心轨，稳定性更弱）。未做区间宽度校准，' +
    '<b>不做样本外绩效或超额收益宣称</b>；30 日推演只提供方向与离散度参考。';

  var excl = (DATA.excluded_topics || []).map(function (t) {
    return esc(t.name) + '(' + t.bars + '日)';
  }).join('、');
  document.getElementById('methodNote').innerHTML =
    '<p style="margin:0 0 8px"><b>评分口径</b>：' + esc((DATA.method || {}).score) +
    '；' + esc((DATA.method || {}).threshold) + '。</p>' +
    '<p style="margin:0 0 8px"><b>推演口径</b>：' + esc((DATA.method || {}).forecast) + '。</p>' +
    '<p style="margin:0 0 8px"><b>全量覆盖</b>：腾讯概念榜单 811 个 = 730 个主题 + ' + (uni.style_labels || 81) +
    ' 个属性/风格标签；剔除属性/风格标签（如昨日涨停/融资融券/沪股通，非可交易主题）与 ' +
    (DATA.excluded_topics || []).length + ' 个 <265 日新生概念后，纳入全部 <b>' + covTxt +
    '</b> 主题概念。' + esc((DATA.method || {}).tracks || '') + '。</p>' +
    '<p style="margin:0"><b>门槛外新生主题</b>（历史 <265 日，126 日指标预热后不足 30 个 PIT 有效分位点，未纳入）：' +
    (excl || '无') + '。若强行纳入会使阈值分位失真，故如实披露。</p>';

  var sbox = document.getElementById('searchBox');
  if (sbox) {
    sbox.oninput = function () { curQuery = sbox.value || ''; renderTable(); };
  }
  if (typeof window !== 'undefined') {
    window.__conceptWatchTab = function (t) { curWatchTab = t; renderWatch(); };
    window.__conceptShowDetail = showDetail;
  }
  renderMetrics();
  renderWatch();
  renderGroupBar();
  renderTable();
})();
