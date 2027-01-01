#!/usr/bin/env node
/* 概念板块看板独立前端门禁：真实数据端到端渲染 + 源码反回退断言 */
'use strict';
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const BASE = __dirname;
const bad = [];
function check(cond, msg) { if (!cond) bad.push(msg); }

const dataSrc = fs.readFileSync(path.join(BASE, 'concept_data.js'), 'utf8');
const html = fs.readFileSync(path.join(BASE, 'concept.html'), 'utf8');
const appSrc = fs.readFileSync(path.join(BASE, 'concept_app.js'), 'utf8');
const m = html.match(/<script>\n([\s\S]*?)\n<\/script>/);
if (!m) { console.log('FAIL: concept.html 未内联 app'); process.exit(1); }

function el(id) {
  return { id, textContent: '', innerHTML: '', style: {}, onclick: null, getAttribute() { return null; } };
}
const els = {};
const rowEls = {};
const document = {
  getElementById(id) { return els[id] || (els[id] = el(id)); },
  createElement() { return el(); },
  querySelectorAll(sel) {
    if (sel === '#tbody tr') {
      const body = els.tbody ? els.tbody.innerHTML : '';
      const codes = [];
      const re = /data-code="([^"]+)"/g;
      let mt;
      while ((mt = re.exec(body))) codes.push(mt[1]);
      return codes.map(c => rowEls[c] || (rowEls[c] = { getAttribute() { return c; }, onclick: null }));
    }
    return [];
  },
  head: { appendChild() {} }
};
const sb = { document, console, Math, JSON, Array, Object, String, Number, isFinite, parseFloat, parseInt, setTimeout, encodeURIComponent };
vm.createContext(sb);
try {
  vm.runInContext(dataSrc, sb);
  vm.runInContext(m[1], sb);
} catch (e) {
  console.log('FAIL: 渲染异常 ' + e.message);
  process.exit(1);
}

const data = sb.DATA;
check(!!data && Array.isArray(data.concepts), 'DATA.concepts 缺失');
if (data && data.concepts) {
  const body = els.tbody ? els.tbody.innerHTML : '';
  const rows = (body.match(/<tr /g) || []).length;
  check(rows === data.concepts.length, '表格行数 ' + rows + ' != 概念数 ' + data.concepts.length);
  check(body.includes('机器人概念'), '表格缺机器人概念');
  check((els.metricGrid.innerHTML.match(/class="metric"/g) || []).length === 4, '摘要卡数异常');
  check(els.scopeNote.innerHTML.includes('未做区间宽度校准'), '缺未校准边界披露');
  check(els.methodNote.innerHTML.includes('人形机器人'), '缺门槛外主题披露');
  check(html.includes('id="fcNote"'), '详情卡缺推演解读容器 fcNote');
  check(appSrc.includes('dataZoom') && appSrc.includes('markArea'), '预测图缺缩放/推演区间标注');
  check(appSrc.includes("stack: 'fc'") && appSrc.includes('推演中位') && appSrc.includes('概念指数'),
        '预测图缺 P25-P75 区间带或双轴指数');
  check((els.groupBar.innerHTML.match(/<button/g) || []).length >= 2, '分组筛选缺失');
  check(els.heroSub.innerHTML.includes(data.asof), 'hero 未显示 asof');
  // 端到端点击首行：验证 30 日未来走势推演解读与数据一致
  const trs = document.querySelectorAll('#tbody tr');
  if (!trs.length) {
    check(false, '表格无可点击行');
  } else {
    trs[0].onclick();
    const code = trs[0].getAttribute();
    const x = data.concepts.find(v => v.code === code);
    const fcEnd = x && x.forecast && x.forecast.median && x.forecast.median[x.forecast.median.length - 1];
    const dir = (typeof fcEnd === 'number' && typeof x.cur_score === 'number')
      ? (fcEnd > x.cur_score + 3 ? '升温' : fcEnd < x.cur_score - 3 ? '降温' : '震荡') : '-';
    const fn = els.fcNote ? els.fcNote.innerHTML : '';
    check(fn.includes('30 日未来走势推演：' + dir), 'fcNote 方向词与推演数据不一致');
    check(fn.includes('未做历史区间宽度校准'), 'fcNote 缺区间未校准披露');
    check(fn.includes('p_up') && fn.includes('P25–P75'), 'fcNote 缺方向与离散度指标');
  }
}
// 源码反回退（R16 教训：不得写死覆盖率 / 不得无披露宣称绩效）
check(!appSrc.includes('样本外滚动实测覆盖约 50%') && !appSrc.includes('样本外滚动实测覆盖约50%'),
      'concept_app.js 回归写死覆盖率文案');
check(appSrc.includes('未做区间宽度校准'), 'concept_app.js 缺区间未校准披露');
check(appSrc.includes('CONCEPT_SERIES_ASOF'), 'concept_app.js 缺时序版本一致性校验');
check(!html.includes('__DATA__') && !html.includes('__APPJS__'), '模板占位符残留');

// ── 预测图 option 实跑校验（真实 concept.html 内联代码 + 真实 concept_series.js） ──
(function verifyForecastChart() {
  const seriesSrc = fs.readFileSync(path.join(BASE, 'concept_series.js'), 'utf8');
  const cEls = {}, cRows = {}, queue = [];
  let option = null;
  const echartsStub = { init() { return {
    setOption(o) { option = o; }, resize() {}, getZr() { return { on() {}, off() {} }; }
  }; } };
  const cDoc = {
    getElementById(id) { return cEls[id] || (cEls[id] = el(id)); },
    createElement() { return { src: '', onload: null, onerror: null }; },
    querySelectorAll(sel) {
      if (sel === '#tbody tr') {
        const body = cEls.tbody ? cEls.tbody.innerHTML : '';
        const codes = []; const re = /data-code="([^"]+)"/g; let mt;
        while ((mt = re.exec(body))) codes.push(mt[1]);
        return codes.map(c => cRows[c] || (cRows[c] = { getAttribute() { return c; }, onclick: null }));
      }
      return [];
    },
    head: { appendChild(s) { queue.push(s); } }
  };
  const cSb = { document: cDoc, console, Math, JSON, Array, Object, String, Number,
    isFinite, parseFloat, parseInt, setTimeout, encodeURIComponent, echarts: echartsStub };
  cSb.window = cSb;
  vm.createContext(cSb);
  try {
    vm.runInContext(dataSrc, cSb);
    vm.runInContext(seriesSrc, cSb);
    vm.runInContext(m[1], cSb);
    const trs = cDoc.querySelectorAll('#tbody tr');
    check(trs.length > 0, '预测图校验：表格无可点击行');
    if (trs.length) trs[0].onclick();
    let guard = 0;
    while (queue.length && guard++ < 10) {
      const s = queue.shift();
      if (s.onload) s.onload();
    }
  } catch (e) {
    check(false, '预测图绘制异常: ' + e.message);
    return;
  }
  check(!!option, '预测图未产出 ECharts option');
  if (!option) return;
  const code = cDoc.querySelectorAll('#tbody tr')[0].getAttribute();
  const x = data.concepts.find(v => v.code === code);
  const n = data.benchmark.dates.length, H = data.horizon;
  const byName = {}; option.series.forEach(s => byName[s.name] = s);
  check(option.series.length === 8, '预测图 series 数异常: ' + option.series.length);
  check(option.xAxis.data.length === n + H, '预测图时间轴长度异常');
  check(!!byName['推演中位'] && byName['推演中位'].data[n - 1] === x.cur_score &&
        byName['推演中位'].data[n] === x.forecast.median[0], '推演中位未从当前分衔接');
  let bandOk = !!(byName.band && byName.base);
  for (let k = 0; k < H && bandOk; k++) {
    const exp = +(x.forecast.p75[k] - x.forecast.p25[k]).toFixed(1);
    if (byName.band.data[n + k] !== exp || byName.base.data[n + k] !== x.forecast.p25[k]) bandOk = false;
  }
  check(bandOk, 'P25-P75 区间带与数据不一致');
  check(byName['动态超买线'].data.slice(n).every(v => v === null), '动态阈值错误外推至未来');
  check(option.dataZoom && option.dataZoom.length === 2 &&
        option.dataZoom[0].startValue === n - 250, '预测图默认窗口/dataZoom 异常');
  check(option.visualMap && option.visualMap.pieces.length === 5, '预测图 PIT 五档着色缺失');
  check(!!(byName['推演中位'].markArea), '预测图缺 30 日推演区间标注');
  const tip = option.tooltip.formatter([{ axisValueLabel: 'future', dataIndex: n + 5,
    seriesName: '推演中位', value: 50, marker: '*' }]);
  check(tip.includes('P25–P75'), '预测图 tooltip 缺区间披露');
})();

if (bad.length) {
  console.log('CONCEPT RENDER GATE FAILED:');
  bad.forEach(x => console.log('  - ' + x));
  process.exit(1);
}
console.log('CONCEPT RENDER GATE PASSED: ' + data.concepts.length + ' 行 / 机器人概念在列 / 边界披露完整 / 无写死覆盖率');
