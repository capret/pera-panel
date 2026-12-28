const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {runInNewContext} = require('node:vm');

const root = join(__dirname, '..', 'pera_panel');
const script = readFileSync(join(root, 'static/app.js'), 'utf8');
const html = readFileSync(join(root, 'templates/index.html'), 'utf8');
const translations = JSON.parse(readFileSync(join(root, 'static/zh-CN.json'), 'utf8'));
function dashboard() {
  const nodes = new Map(), calls = [];
  const node = selector => {
    if (!nodes.has(selector)) {
      if (selector.startsWith('#')) assert.ok(html.includes('id="' + selector.slice(1) + '"'), selector);
      nodes.set(selector, {dataset:{}, classList:{toggle() {}}, addEventListener(event, fn) { this[event] = fn; }});
    }
    return nodes.get(selector);
  };
  const info = {current:768736, latest:768999, available:true, reason:'occupied', interval_minutes:60, auto_update:true};
  const context = {
    document:{querySelector:node, addEventListener() {}}, window:{addEventListener() {}},
    WorldSettings:{mount() {}}, setInterval() {}, setTimeout() {}, clearTimeout() {},
    I18n:{t(key, params = {}) {
      assert.ok(translations[key], key);
      return translations[key].replace(/\{(\w+)\}/g, (_, name) => params[name]);
    }, text(selector, key) {
      assert.ok(translations[key], key);
      (typeof selector === 'string' ? node(selector) : selector).textContent = translations[key];
    }},
    fetch(url, options) {
      calls.push([url, options.method, JSON.parse(options.body || '{}')]);
      if (url === '/api/status') return new Promise(() => {});
      if (url === '/api/game-updates') Object.assign(info, JSON.parse(options.body));
      if (url === '/api/game-updates/check') info.checking = true;
      return {ok:true, json:() => ({game_updates:info})};
    },
    info, worlds:[{id:'102030405060', name:'Camp <A> & friends'}, {id:'aabbccddeeff', name:'Other'}]
  };
  runInNewContext(script + '\nstate = {game_updates:info, worlds}; renderVersions();', context);
  return {node, info, calls, render:context.renderVersions, pause:context.worldPauseLabel};
}

test('the world badge follows the Master simulation even when Caves is silent', () => {
  const {pause} = dashboard();
  const surface = {name:'Master', running:true, pause_state:'sim_paused'};
  const caves = {name:'Caves', running:true, pause_state:'unknown'};
  const runtime = {pause_state:'sim_paused', shards:[surface, caves]};
  assert.equal(pause(runtime), '模拟已暂停');
  runtime.pause_state = surface.pause_state = 'unpaused';
  assert.equal(pause(runtime), '未暂停');
  runtime.pause_state = 'unknown';
  surface.pause_state = 'unknown';
  assert.equal(pause(runtime), '等待游戏报告暂停状态');
  caves.pause_state = 'unpaused';
  assert.equal(pause(runtime), '地上未报告 · 洞穴未暂停');
  assert.equal(pause({pause_state:'sim_paused'}), '模拟已暂停');
  assert.equal(pause({pause_state:'mixed'}), '分片暂停状态不同');
  assert.equal(pause({pause_state:'partial'}), '部分分片已停止');
});

test('shows the installed and latest game versions and distinguishes waiting from current', () => {
  const {node, info, render} = dashboard();
  assert.equal(node('#current-version').textContent, 768736);
  assert.equal(node('#latest-version').textContent, 768999);
  assert.equal(node('#version-state').textContent, '有可用更新');
  assert.match(node('#version-reason').textContent, /有玩家在线/);
  Object.assign(info, {reason:null, current:768999, available:false});
  render();
  assert.equal(node('#version-state').textContent, '已是最新版本');
  assert.equal(node('#version-reason').hidden, true);
  info.failed = true;
  render();
  assert.equal(node('#version-state').textContent, '检查失败');
});

test('keeps the affected world visible beside an up-to-date game until recovery', () => {
  const {node, info, render} = dashboard();
  const notice = node('#game-recovery'), links = node('#recovery-worlds');
  assert.equal(notice.hidden, true);
  Object.assign(info, {reason:'failed', recovery_world_ids:['102030405060']});
  render();
  assert.equal(notice.hidden, false);
  Object.assign(info, {reason:null, current:info.latest, available:false, auto_update:false});
  render();
  assert.equal(node('#version-state').textContent, '已是最新版本');
  assert.equal(node('#version-reason').hidden, true);
  assert.equal(notice.hidden, false);
  assert.equal(links.innerHTML, '<a data-route href="/worlds/102030405060/overview">Camp &lt;A&gt; &amp; friends</a>');
  for (const key of html.match(/id="game-recovery"[^]*?<\/span>/)[0].matchAll(/data-i18n>([^<]+)/g)) {
    assert.ok(translations[key[1]]);
  }
  info.recovery_world_ids = [];
  render();
  assert.equal(notice.hidden, true);
  assert.equal(links.innerHTML, '');
});

test('schedule controls save both preferences and Check now only requests a version lookup', async () => {
  const {node, calls} = dashboard();
  node('#auto-update').checked = false;
  await node('#auto-update').change();
  node('#check-interval').value = '30';
  await node('#check-interval').change();
  await node('#check-version').click();
  assert.deepEqual(calls.slice(1), [
    ['/api/game-updates','PUT',{auto_update:false,interval_minutes:60}],
    ['/api/game-updates','PUT',{auto_update:false,interval_minutes:30}],
    ['/api/game-updates/check','POST',{}]
  ]);
  assert.equal(node('#check-version').disabled, true);
});
