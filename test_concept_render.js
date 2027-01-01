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
const document = {
  getElementById(id) { return els[id] || (els[id] = el(id)); },
  createElement() { return el(); },
  querySelectorAll() { return []; },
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
  check((els.groupBar.innerHTML.match(/<button/g) || []).length >= 2, '分组筛选缺失');
  check(els.heroSub.innerHTML.includes(data.asof), 'hero 未显示 asof');
}
// 源码反回退（R16 教训：不得写死覆盖率 / 不得无披露宣称绩效）
check(!appSrc.includes('样本外滚动实测覆盖约 50%') && !appSrc.includes('样本外滚动实测覆盖约50%'),
      'concept_app.js 回归写死覆盖率文案');
check(appSrc.includes('未做区间宽度校准'), 'concept_app.js 缺区间未校准披露');
check(appSrc.includes('CONCEPT_SERIES_ASOF'), 'concept_app.js 缺时序版本一致性校验');
check(!html.includes('__DATA__') && !html.includes('__APPJS__'), '模板占位符残留');

if (bad.length) {
  console.log('CONCEPT RENDER GATE FAILED:');
  bad.forEach(x => console.log('  - ' + x));
  process.exit(1);
}
console.log('CONCEPT RENDER GATE PASSED: ' + data.concepts.length + ' 行 / 机器人概念在列 / 边界披露完整 / 无写死覆盖率');
