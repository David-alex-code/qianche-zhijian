const $ = s => document.querySelector(s), view = $('#view');

// ---------- 基础 ----------
/** 建元素；所有文字都作为纯文本插入，不解析 HTML */
function h(tag, props = {}, ...kids) {
  const [t, ...cls] = tag.split('.'), e = document.createElement(t || 'div');
  if (cls.length) e.className = cls.join(' ');
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'cls') v && e.classList.add(...v.split(' ').filter(Boolean));
    else if (k === 'style') for (const [a, b] of Object.entries(v)) e.style.setProperty(a, b);
    else e.setAttribute(k, v === true ? '' : v);
  }
  e.append(...kids.flat(3).filter(x => x != null && x !== false));
  return e;
}
const VERDICT = { fix: '建议整改', lab: '需送检', none: '无相关案例' };
const STATUS = { changed: ['可见已改', 'ok'], lab: ['已改 待送检', 'lab'], same: ['未见改动', 'fix'], unclear: ['没拍清', ''], report: ['已登记报告', 'ok'] };
const settled = r => ['changed', 'report'].includes(r.history.at(-1)?.status);
let toastT;
const toast = m => { const t = $('#toast'); t.textContent = m; t.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), 2600); };
async function api(url, opt) {
  let r, d;
  try { r = await fetch(url, opt); d = await r.json(); } catch { throw Error(watch?.public ? '网络不通，请稍后再试' : '连不上本机服务'); }
  if (!r.ok) throw Error(d.error || '出错了');
  return d;
}
const tooBig = b => watch?.public && b instanceof FormData && [...b.values()].reduce((n, v) => n + (v.size || 0), 0) > 19.9 * 2 ** 20;
const post = async (url, body) => { if (tooBig(body)) throw Error('照片合计超过 20 MB，请少传几张'); return api(url, { method: 'POST', body }); };
const safe = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const store = { get: k => { try { return JSON.parse(localStorage.getItem(k)) || {}; } catch { return {}; } }, set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* 隐私模式 */ } } };
const official = url => /^https:\/\/(ec\.europa\.eu|www\.cpsc\.gov)\//.test(url) ? url : null;
/** 同一位置的同一张图复用元素，重画时不闪、不重新下载 */
const stills = new Map();
function picture(src, alt = '', slot) {
  const key = slot && slot + src;
  if (key && stills.has(key)) return stills.get(key);
  const i = h('img', { src, alt, referrerpolicy: 'no-referrer' });
  i.addEventListener('error', () => { i.style.visibility = 'hidden'; if (key) stills.delete(key); });
  if (key) { if (stills.size > 200) stills.clear(); stills.set(key, i); }
  return i;
}
/** 照片里某个框放大到宽高比 r 时，该取哪一块：[x, y, 宽, 高]（像素） */
function frame(W, H, box, r) {
  const b = box || [0, 0, 1000, 1000];
  let w = Math.max((b[2] - b[0]) / 1000 * W, (b[3] - b[1]) / 1000 * H * r) * (box ? 1.7 : 1), t;
  if (box) w = Math.max(w, Math.min(W, H) * .16);  // 框得太小时带上周围，不然放大后只剩一团
  t = w / r;
  const k = Math.min(1, W / w, H / t); w *= k; t *= k;
  return [Math.min(W - w, Math.max(0, (b[0] + b[2]) / 2000 * W - w / 2)), Math.min(H - t, Math.max(0, (b[1] + b[3]) / 2000 * H - t / 2)), w, t];
}
/** 把照片里的某个框放大，填满容器 */
function crop(src, box) {
  const wrap = h('div.crop'), im = picture(src);
  const fit = () => {
    if (!im.naturalWidth || !wrap.clientHeight) return;
    const W = im.naturalWidth, H = im.naturalHeight, [x, y, w, t] = frame(W, H, box, wrap.clientWidth / wrap.clientHeight);
    Object.assign(im.style, { position: 'absolute', width: W / w * 100 + '%', height: H / t * 100 + '%', left: -x / w * 100 + '%', top: -y / t * 100 + '%' });
  };
  im.addEventListener('load', fit); new ResizeObserver(fit).observe(wrap);
  wrap.append(im);
  return wrap;
}
function windowed(title, body, ...tools) {
  document.querySelectorAll('dialog').forEach(d => d.close());
  const d = h('dialog', { 'aria-label': title, onclose: () => d.remove() }, h('header', {}, h('b', {}, title), tools, h('button', { type: 'button', 'aria-label': '关闭', onclick: () => d.close() }, '×')), body);
  document.body.append(d); d.showModal();
  return d;
}
const caseRow = (c, fresh) => h('div.case', { cls: fresh ? 'new' : '' }, h('div.pic', {}, !watch?.public && official(c.image) && picture(c.image, '', 'case')),
  h('div', {}, h('b', {}, c.zh_product || c.product), h('time', {}, c.date), h('p', {}, c.zh || c.parts?.join('、')),
    h('details', {}, h('summary', {}, '官方原文'), h('p', { lang: 'en' }, c.reason), c.legal && h('p', { lang: 'en' }, c.legal), official(c.url) && h('p', {}, h('a', { href: c.url, target: '_blank', rel: 'noopener noreferrer' }, `${c.source === 'EU' ? '欧盟' : '美国'} ${c.id}`)))));
/** 给通报补上中文；失败时保留英文 */
async function chinese(rows) {
  if (!rows.length) return false;
  try {
    const d = await api('/api/chinese', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(rows.map(r => r.id)) });
    rows.forEach(r => Object.assign(r, d[r.id]));
    return true;
  } catch { return false; }
}

// ---------- 状态 ----------
let live = 0;          // 换页就加一，旧页面的轮询随之停止
let all = [], x = null; // 全部商品；当前商品
let part = 0, shot = 0, watch = null;
const busy = new Set(), replays = new Map();

/** 线上体验版：显示剩余次数；示例永远可看 */
const online = () => watch?.public && (watch.closed || `体验版　今天还能审 ${watch.left} 件，资料 ${watch.hours} 小时后删除`);
const refreshWatch = safe(async () => { watch = await api('/api/watch'); document.body.classList.toggle('public', !!watch.public); drawStatus(); });

async function loadList() {
  all = await api('/api/items');
  $('#list').replaceChildren(...all.map(p => h('div.pro', { cls: p.id === x?.id ? 'on' : '' },
    h('a', { href: '#/item/' + p.id, title: p.name, 'aria-current': p.id === x?.id ? 'page' : null }, picture(p.photo, '', 'list'), h('span', {}, h('b', {}, p.name), h('span.sq', { role: 'img', 'aria-label': p.verdicts.map(v => VERDICT[v] || '未完成').join('、') }, p.verdicts.map(v => h('i', { cls: v || 'wait' }))))),
    p.unread > 0 && h('em', { title: '新提醒' }, p.unread),
    h('button.del', { 'aria-label': `删除${p.name}`, onclick: safe(async () => {
      if (!confirm(`删除「${p.name}」和它的整改记录？无法恢复。`)) return;
      await api('/api/items/' + p.id, { method: 'DELETE' });
      if (p.id === x?.id) { x = null; location.hash = '#/'; route(); } else loadList();
    }) }, '×'))));
}

function drawStatus() {
  const s = $('#status'), when = watch?.last && new Date(watch.last * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  const step = (t, done) => h('span', { cls: done ? 'ok' : x.running ? 'go' : '' }, t);
  s.replaceChildren(...[x && h('div.flow', {}, step('拆', x.risks.length && x.risks.every(r => r.located)), step('证', x.risks.length && x.risks.every(r => r.cases)), step('改', x.stage === 'done')),
    h('span', {}, '仅提示风险，不代表合规或安全'), online() && h('span.pub', {}, online()), watch && h('span.r', {}, `${watch.cases.toLocaleString()} 起玩具童品通报${when ? '，' + when + ' 更新' : ''}`)].filter(Boolean));
  $('#sheet').disabled = x?.stage !== 'done';
}

// ---------- 工作台 ----------
function draw() {
  const rs = x.risks, un = x.unseen || [], blind = part === rs.length && un.length > 0, r = rs[part], cls = r?.verdict || 'wait';
  view.replaceChildren(h('div.desk', {}, canvas(rs), h('div.side', {},
    h('div.tabs', { role: 'tablist' }, (rs.length ? rs : [null, null, null]).map((q, i) => q ? h('button', { role: 'tab', 'aria-selected': String(i === part), cls: `${settled(q) ? 'done' : q.verdict || 'wait'} ${i === part ? 'on' : ''}`, onclick: () => pick(i) }, q.where, h('small', {}, q.verdict ? settled(q) ? STATUS[q.history.at(-1).status][0] : VERDICT[q.verdict] : x.running ? '核对中' : '未完成')) : h('button.wait', { disabled: true }, ' ', h('small', {}, ' '))),
      un.length > 0 && h('button.none', { role: 'tab', 'aria-selected': String(blind), cls: blind ? 'on' : '', onclick: () => pick(rs.length) }, '照片看不出', h('small', {}, `${un.length} 项`))),
    h('section.panel.ev', {}, h('h2', {}, '旧案', r?.cases?.length > 0 && h('span', {}, r.cases.length), r && h('span.like', {}, often(r))), h('div', {}, blind ? un.map(u => [h('h3', {}, u.label, h('span.like', {}, ratio(u.n))), u.cases.map(c => caseRow(c))]) : !r ? null : r.cases == null ? h('p.nil', {}, x.running ? '查找中' : '未完成') : r.cases.length ? [x.market && !r.cases.some(c => c.source === x.market) && h('p.nil', {}, x.market === 'US' ? '没有相近的美国通报，以下是欧盟的' : '没有相近的欧盟通报，以下是美国的'), r.cases.map(c => caseRow(c))] : h('p.nil', {}, '没有足够相似的旧案'))),
    blind ? unseen(un) : fixes(r)), recheck(r, cls, blind), monitor()));
  drawStatus();
}
/** 最相近的通报里有几起是同一个原因：决定先查、先送检哪个 */
const ratio = n => `相近的 ${x.like} 起通报里 ${n} 起`;
const often = r => x.like >= 20 && x.count?.[r.key] > 0 && ratio(x.count[r.key]);
const unseen = un => h('section.panel.do', {}, h('h2', {}, '整改'), h('div', {}, h('div.pad', {}, un.map(u => [h('p.act', {}, u.label), ticks('un-' + u.key, u.ask, u.lab)]))));
/** 补拍没拍到的部件，只重看这一个 */
const retake = r => {
  const f = h('input', { type: 'file', accept: 'image/*', hidden: true, onchange: safe(async () => {
    if (!f.files[0]) return;
    const id = x.id, b = new FormData(); b.append('photo', f.files[0]); go.disabled = true;
    try { await post(`/api/items/${id}/photo/${r.key}`, b); } finally { go.disabled = false; f.value = ''; }
    const d = await api('/api/items/' + id); if (x?.id !== id) return;
    x = d; part = Math.max(0, x.risks.findIndex(q => q.key === r.key)); shot = x.risks[part].photo ?? shot; draw(); await follow(); loadList();
  }) }), go = h('button', { type: 'button', onclick: () => f.click() }, '补拍');
  return [f, go];
};
const pick = i => { part = i; if (x.risks[i]?.photo != null) shot = x.risks[i].photo; draw(); };

function canvas(rs) {
  const r = rs[part], n = Math.min(shot, x.photos.length - 1), im = picture(x.photos[n], x.name, 'main');
  const box = h('div.shot', { style: { '--r': im.naturalWidth ? im.naturalWidth / im.naturalHeight : 1 } }, im,
    rs.map((q, i) => q.box && q.photo === n && h('button.spot', { cls: `${i === part ? 'on' : ''} ${q.box[1] < 70 ? 'low' : ''} ${q.box[0] > 650 ? 'far' : ''}`, 'aria-label': q.where, style: { left: q.box[0] / 10 + '%', top: q.box[1] / 10 + '%', width: (q.box[2] - q.box[0]) / 10 + '%', height: (q.box[3] - q.box[1]) / 10 + '%' }, onclick: () => pick(i) }, h('span', {}, i === part ? q.where : i + 1))));
  im.onload = () => box.style.setProperty('--r', im.naturalWidth / im.naturalHeight);
  const again = q => safe(async () => { await post(`/api/items/${x.id}/retry${q}`); follow(); });
  const msg = x.error ? h('div.msg.bad', { role: 'alert' }, x.error, h('button', { onclick: again('') }, '重试'))
    : x.queue ? h('div.msg', { role: 'status' }, `排队中，第 ${x.queue} 位`)
    : x.stage === 'scope' ? h('div.msg', { role: 'alert' }, '目前只看玩具和儿童用品', h('button', { onclick: again('?force=1') }, '这件就是'))
      : r?.located && !r.box ? h('div.msg', {}, `照片上看不到：${r.where}`, x.stage === 'done' && !x.running && retake(r)) : null;
  return h('section.can', { 'aria-label': '照片', cls: x.running && (!rs.length || rs.some(q => !q.located)) ? 'busy' : '' }, msg, box,
    x.photos.length > 1 && h('div.film', {}, x.photos.map((p, i) => h('button', { cls: i === n ? 'on' : '', 'aria-label': `第 ${i + 1} 张`, onclick: () => { shot = i; draw(); } }, picture(p, '', 'film')))));
}

const checks = r => ticks(r.key, x.plan.parts[r.key].ask, x.plan.parts[r.key].lab);
function ticks(k0, ask, lab) {
  const key = 'tick-' + x.id, t = store.get(key);
  return [...ask.map((a, i) => [k0 + i, a]), [k0 + 'lab', '送检：' + lab]].map(([k, a]) => h('label.check', {}, h('input', { type: 'checkbox', checked: !!t[k], onchange: e => { const s = store.get(key); s[k] = e.target.checked; store.set(key, s); } }), h('span', {}, a)));
}
const copyFix = () => x.plan.copy.map(c => h('div', {}, h('del', {}, c.quote), h('b', {}, c.better || '删去')));
/** 给 3 岁以下的商品不提供小零件警示语草稿：那不是贴一句话能解决的 */
const warning = r => { const w = x.plan.parts[r.key].warn; return x.age === 'u3' && /small parts/i.test(w) ? '' : w; };
function fixes(r) {
  const p = x.plan, g = p?.parts[r?.key];
  return h('section.panel.do', {}, h('h2', {}, '整改'), h('div', {}, !g ? h('p.nil', {}, x.running ? '等待旧案核对' : '未完成') : h('div.pad', {},
    r.verdict === 'none' ? '没有旧案，暂不给改法' : [r.action && h('p.act', {}, r.action), checks(r), warning(r) && h('p.warn', { lang: 'en' }, warning(r))],
    p.copy.length > 0 && h('div.cp', {}, copyFix()))));
}

function recheck(r, cls, blind) {
  const todo = x.risks.filter(q => q.verdict && q.verdict !== 'none'), ready = r && r.verdict && r.verdict !== 'none', l = r?.history.at(-1);
  const send = async body => {
    const id = x.id, key = r.key; busy.add(id + key); draw();
    try { await post(`/api/items/${id}/recheck/${key}`, body); } catch (e) { toast(e.message); }
    busy.delete(id + key);
    if (x?.id === id) { x = await api('/api/items/' + id); if (x?.id === id && view.querySelector('.desk')) draw(); }
  };
  const report = () => {
    const note = h('input', { required: true, maxlength: 200, 'aria-label': '检测机构和报告编号', placeholder: '检测机构和报告编号' });
    const d = windowed(`检测报告　${r.where}`, h('form.one', { onsubmit: e => { e.preventDefault(); const b = new FormData(); b.set('kind', 'report'); b.set('note', note.value); d.close(); safe(send)(b); } }, note, h('button.btn', {}, '登记')));
  };
  const after = r && [...r.history].reverse().find(q => q.photo), wait = r && busy.has(x.id + r.key);
  const file = ready && h('input', { type: 'file', accept: 'image/*', disabled: wait, 'aria-label': `上传${r.where}整改后的照片`, onchange: () => { if (!file.files[0]) return; const b = new FormData(); b.append('photo', file.files[0]); safe(send)(b); } });
  return h('section.panel.rc', {}, h('h2', {}, '复检', todo.length > 0 && h('span', {}, `${todo.filter(settled).length}/${todo.length}`), h('button', { disabled: !ready || wait, onclick: report }, '登记报告')),
    h('div', {}, !ready ? h('p.nil', {}, blind ? '拍照查不出，要看检测报告' : r?.verdict === 'none' ? '这个部件不用复检' : '') : h('div.re', {},
      h('div.half', {}, crop(x.photos[r.photo ?? 0], r.box), h('u', {}, '改前')),
      h('label.half', { cls: after ? 'has' : '' }, after ? [picture(after.photo, '整改后', 'after'), h('u', {}, '换一张')] : '放改后照片', wait && h('span.run'), file),
      h('div.said', {}, l ? [h('span.flag', { cls: STATUS[l.status][1] }, STATUS[l.status][0]), h('span', { title: l.saw || l.note }, l.saw || l.note)] : ' '))));
}

function monitor() {
  const go = !watch?.public && h('button', { disabled: watch?.busy, onclick: safe(checkNow) }, watch?.busy ? '检查中' : '检查新通报');  // 线上资料只留一天，谈不上长期盯防
  const body = h('div'), rp = replays.get(x.id), fresh = x.alerts;
  if (fresh.length) {
    body.append(...fresh.map(a => caseRow(a, a.unread)), h('button.more', { onclick: () => history(365) }, '近一年同类通报'));
  } else if (x.stage === 'done') {
    if (!rp) safe(async () => { const id = x.id; replays.set(id, null); replays.set(id, await api(`/api/items/${id}/replay?days=365`)); if (x?.id === id && view.querySelector('.desk')) view.querySelector('.wt').replaceWith(monitor()); })();
    else {
      const now = new Date(), ms = Array.from({ length: 12 }, (_, i) => { const d = new Date(now.getFullYear(), now.getMonth() - 11 + i, 1); return [d.getMonth() + 1, rp.months[`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`] || 0]; }), top = Math.max(1, ...ms.map(m => m[1])), first = ms.findIndex(m => m[1] === top);
      body.append(h('div.year', {}, h('button', { onclick: () => history(365) }, '近一年同类通报', h('b', {}, rp.total), '起'),
        h('div.cols', { role: 'img', 'aria-label': ms.map(m => `${m[0]}月${m[1]}起`).join('，') }, ms.map(([m, n], i) => h('div', {}, i === first && h('s', {}, n), n > 0 && h('i', { style: { height: n / top * 80 + '%' } }), h('q', {}, `${m} 月 ${n} 起`)))),
        h('div.ax', { 'aria-hidden': 'true' }, ms.map(m => h('span', {}, m[0])))));
    }
  }
  return h('section.panel.wt', {}, h('h2', {}, watch?.public ? '同类通报' : '盯防', fresh.length > 0 && h('span', {}, `${fresh.length} 条`), go), body);
}
async function history(days) {
  const id = x.id, list = h('div', {}, h('p.nil', {}, '读取中')), tabs = [[90, '90 天'], [365, '1 年'], [1825, '5 年']].map(([n, t]) => h('button', { type: 'button', cls: n === days ? 'on' : '', onclick: () => history(n) }, t));
  const d = windowed('同类通报回放', list, ...tabs);
  await safe(async () => {
    const rp = await api(`/api/items/${id}/replay?days=${days}`), fill = () => list.replaceChildren(...rp.rows.map(c => caseRow(c)), h('p.nil', {}, rp.total > rp.rows.length ? `最近 ${rp.rows.length} 起，共 ${rp.total} 起` : rp.total ? '' : '这段时间没有'));
    fill(); if (await chinese(rp.rows) && d.open) fill();
  })();
}
async function checkNow() {
  await post('/api/watch'); watch = { ...watch, busy: true };
  const redraw = () => { const w = view.querySelector('.wt'); if (w && x) w.replaceWith(monitor()); };
  redraw();
  do { await sleep(1200); watch = await api('/api/watch'); } while (watch.busy);
  toast(watch.error || (watch.hits ? `${watch.hits} 条新提醒` : watch.new ? `${watch.new} 条新通报，都与你的商品无关` : '已是最新'));
  if (watch.new) replays.clear();
  if (x) { const id = x.id, d = await api('/api/items/' + id); if (x?.id === id) { x = d; redraw(); seen(); } }
  drawStatus(); loadList();
}
/** 打开商品就算看过提醒：补中文、标为已读，但这次仍保留红色标记 */
const seen = safe(async () => {
  const id = x.id; if (!x.alerts.length) return;
  if (await chinese(x.alerts) && x?.id === id) view.querySelector('.wt')?.replaceWith(monitor());
  if (x?.id === id && x.alerts.some(a => a.unread)) { await post(`/api/items/${id}/read`); loadList(); }
});

/** 整改单的内容：页面、复制的文字、长图都从这里取，三处不会对不上。先改看得见的，再按相近通报多少排送检先后 */
function sheetRows() {
  const n = r => x.count?.[r.key] || 0;
  return [...x.risks.filter(r => r.verdict !== 'none').map(r => {
    const g = x.plan.parts[r.key], c = r.cases.find(c => c.seen) || r.cases[0];  // 照片对得上的那起优先
    return { r, key: r.key, where: r.where, cls: r.verdict, tag: VERDICT[r.verdict], n: n(r), like: often(r) || '', action: r.box ? r.action : '照片没拍到，请补一张', why: c && because(c), ask: g.ask, lab: g.lab, warn: warning(r) };
  }), ...(x.unseen || []).map(u => ({ key: 'un-' + u.key, where: u.label, cls: 'none', tag: '照片看不出', n: u.n, like: ratio(u.n), why: u.cases[0] && because(u.cases[0]), ask: u.ask, lab: u.lab }))]
    .sort((a, b) => (b.cls === 'fix') - (a.cls === 'fix') || b.n - a.n);
}
const because = c => `相近旧案：${c.source === 'EU' ? '欧盟' : '美国'} ${c.date} 通报「${c.zh_product || c.product}」：${c.zh || c.reason}`;
const NOTE = '仅提示风险，不代表合规或安全';
const aim = () => [{ u3: '3 岁以下', '3+': '3 岁以上' }[x.age], { EU: '欧盟', US: '美国' }[x.market]].filter(Boolean).join('　');

function sheet() {
  const rs = sheetRows(), p = x.plan;
  const text = () => [`【整改单】${x.name}`, aim(), ...rs.flatMap((q, i) => [`\n${i + 1}. ${q.where}（${q.tag}）`, q.action && `改法：${q.action}`, q.why, ...q.ask.map(a => `- ${a}`), `- 送检：${q.lab}`, q.warn && `警示语：${q.warn}`]), ...(p.copy.length ? ['\n文案', ...p.copy.map(c => `- ${c.quote} → ${c.better || '删去'}`)] : []), '\n' + NOTE].filter(Boolean).join('\n');
  windowed(`整改单　${x.name}`, h('div', {}, rs.map(q => h('div.row', {}, q.r?.box ? crop(x.photos[q.r.photo ?? 0], q.r.box) : h('div.crop.blank', {}, q.r ? '没拍到' : '看不出'), h('div', {}, h('h3', {}, q.where, h('span.flag', { cls: q.cls }, q.tag), h('span.like', {}, q.like)), q.action && h('p', {}, q.action), q.why && h('p.why', {}, q.why), ticks(q.key, q.ask, q.lab), q.warn && h('p.warn', { lang: 'en' }, q.warn)))),
    !rs.length && h('p.nil', {}, '没有需要整改的部件'), p.copy.length > 0 && h('div.pad.cpy', {}, copyFix()), h('p.nil', {}, NOTE)),
  h('button', { onclick: safe(poster) }, '长图'), h('button', { onclick: safe(async () => { try { await navigator.clipboard.writeText(text()); } catch { throw Error('浏览器不允许复制，请用打印'); } toast('已复制'); }) }, '复制'), h('button', { onclick: () => print() }, '打印')).addEventListener('close', () => view.querySelector('.desk') && draw());
}

/** 整改单长图：发给工厂用。只画自己的照片，不画官方照片 */
async function poster() {
  const rs = sheetRows(), name = x.name, copy = x.plan.copy, sub = aim();
  const pics = await Promise.all(x.photos.map(async src => { const i = new Image(); i.src = src; try { await i.decode(); return i; } catch { return null; } }));
  const W = 750, P = 32, cv = h('canvas'), c = cv.getContext('2d'), C = { fix: '#c62a1c', lab: '#96610a', none: '#666c73' };
  const font = (n, bold) => { c.font = `${bold ? 700 : 400} ${n}px "Microsoft YaHei","PingFang SC","Noto Sans SC",sans-serif`; };
  /** 画（或只量）一段自动换行的文字，返回下一行的位置 */
  const write = (on, t, x0, y, w, n, color, bold) => {
    font(n, bold); c.fillStyle = color; let line = '';
    const put = () => { if (on) c.fillText(line, x0, y + n); y += n * 1.55; };
    for (const k of t.match(/(?:[\w.,:;'"()%/+-]+\s*|[^])[，。、；：！？」）]*/g) || []) { if (line && c.measureText(line + k.trimEnd()).width > w) { put(); line = k.trimStart(); } else line += k; }
    if (line) put();
    return y;
  };
  const cut = (im, box, dx, dy, dw, dh) => { const [sx, sy, sw, sh] = frame(im.naturalWidth, im.naturalHeight, box, dw / dh); c.drawImage(im, sx, sy, sw, sh, dx, dy, dw, dh); };
  const paint = on => {
    let y = 0;
    if (on) { c.fillStyle = '#f6f7f8'; c.fillRect(0, 0, W, cv.height); c.fillStyle = '#33373c'; c.fillRect(0, 0, W, 72); }
    write(on, '整改单', P, 18, 200, 26, '#fff', true);
    if (on) { font(18); c.fillStyle = '#d3d6da'; c.textAlign = 'right'; c.fillText(new Date().toLocaleDateString('zh-CN'), W - P, 43); c.textAlign = 'left'; }
    y = 72;
    if (pics[0]) { if (on) cut(pics[0], null, 0, y, W, 380); y += 380; }
    y = write(on, name, P, y + 22, W - 2 * P, 30, '#1b1d20', true);
    if (sub) y = write(on, sub, P, y, W - 2 * P, 20, '#5a6068');
    rs.forEach((q, i) => {
      y += 20; if (on) { c.fillStyle = '#c3c7cc'; c.fillRect(P, y, W - 2 * P, 1); } y += 22;
      const top = y, im = q.r?.box && pics[q.r.photo ?? 0], tx = im ? P + 190 : P, w = W - P - tx;
      if (im && on) cut(im, q.r.box, P, y, 168, 168);
      y = write(on, `${i + 1}. ${q.where}`, tx, y - 4, w, 25, '#1b1d20', true);
      font(18); const tw = c.measureText(q.tag).width + 18;
      if (on) { c.fillStyle = C[q.cls]; c.fillRect(tx, y, tw, 28); c.fillStyle = '#fff'; c.fillText(q.tag, tx + 9, y + 20); c.fillStyle = '#5a6068'; c.fillText(q.like, tx + tw + 12, y + 20); }
      y += 40;
      if (q.action) y = write(on, q.action, tx, y, w, 22, '#1b1d20', true) + 2;
      if (q.why) y = write(on, q.why, tx, y, w, 19, '#5a6068') + 4;
      for (const a of [...q.ask, '送检：' + q.lab]) { if (on) { c.strokeStyle = '#5a6068'; c.lineWidth = 1.5; c.strokeRect(tx + 1, y + 6, 16, 16); } y = write(on, a, tx + 28, y, w - 28, 21, '#1b1d20') + 2; }
      if (q.warn) y = write(on, q.warn, tx, y + 4, w, 18, '#1b1d20', true);
      if (im) y = Math.max(y, top + 168);
    });
    if (copy.length) {
      y += 20; if (on) { c.fillStyle = '#c3c7cc'; c.fillRect(P, y, W - 2 * P, 1); }
      y = write(on, '文案', P, y + 18, 200, 25, '#1b1d20', true);
      for (const q of copy) y = write(on, `「${q.quote}」→ ${q.better || '删去'}`, P, y + 2, W - 2 * P, 21, '#c62a1c');
    }
    return write(on, `前车之鉴　${NOTE}`, P, y + 30, W - 2 * P, 18, '#5a6068') + 24;
  };
  cv.width = W; const H = Math.ceil(paint(false)), k = Math.min(2, 8000 / H);  // 太长的图部分手机打不开
  cv.width = W * k; cv.height = H * k; c.scale(k, k); paint(true);
  let q = .9, src; do src = cv.toDataURL('image/jpeg', q); while (src.length > 9e5 && (q -= .1) > .4);  // 用 data 网址，微信里才能长按保存；太大的图部分安卓手机存不下来
  const wx = /MicroMessenger/i.test(navigator.userAgent);  // 微信不支持网页下载，只能长按
  windowed(`长图　${name}`, h('div.long', {}, wx && h('p', {}, '长按图片，保存或发给工厂'), h('img', { src, alt: '整改单长图' })), !wx && h('a', { href: src, download: `整改单-${name.replace(/[\\/:*?"<>|]/g, '')}.jpg` }, '保存'));
}

/** 预审进行中持续刷新；数据没变就不重画 */
async function follow() {
  const me = live, id = x.id; let last = '';
  await safe(async () => {
    while (me === live) {
      const d = await api('/api/items/' + id); if (me !== live) return;
      const now = JSON.stringify(d);
      if (now !== last) { const had = x.risks.length; last = now; x = d; if (!had && d.risks.length) { part = 0; shot = d.risks[0].photo ?? 0; } draw(); }
      if (!d.running) break;
      await sleep(watch?.public ? 1000 : 500);
    }
    loadList();
  })();
}

// ---------- 新建 ----------
async function create() {
  let files = [];
  const thumbs = h('div.th'), hint = h('span', {}, '把照片拖到这里，或点击选择'), go = h('button.btn', { disabled: true }, '开始预审');
  const input = h('input', { type: 'file', accept: 'image/*', multiple: true, 'aria-label': '商品照片，最多 4 张', onchange: () => { add([...input.files]); input.value = ''; } });
  const drop = h('div.drop', { ondragover: e => { e.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'), ondrop: e => { e.preventDefault(); drop.classList.remove('over'); add([...e.dataTransfer.files]); } }, input, thumbs, hint);
  const name = h('input', { maxlength: 120, oninput: () => ready() }), desc = h('textarea', { rows: 3, maxlength: 3000, placeholder: '材质、配件' }), copy = h('textarea', { rows: 3, maxlength: 6000 });
  const choose = (key, label, opts) => h('fieldset', {}, h('legend', {}, label), h('div.seg', {}, opts.map(([v, t], i) => h('label', {}, h('input', { type: 'radio', name: key, value: v, checked: !i }), h('span', {}, t)))));
  const ready = () => { go.disabled = !(files.length && name.value.trim()); };
  const add = fs => { fs = fs.filter(f => f.type.startsWith('image/')); if (files.length + fs.length > 4) toast('最多 4 张'); files = [...files, ...fs].slice(0, 4); show(); };
  const show = () => {
    ready(); hint.textContent = files.length ? files.length < 4 ? '继续添加' : '' : '把照片拖到这里，或点击选择。只拍商品，别放道具';
    thumbs.replaceChildren(...files.map((f, i) => { const u = URL.createObjectURL(f); return h('div', {}, h('img', { src: u, alt: f.name, onload: () => URL.revokeObjectURL(u) }), h('button', { type: 'button', 'aria-label': '移除', onclick: () => { files.splice(i, 1); show(); } }, '×')); }));
  };
  const open = id => { d.close(); location.hash = '#/item/' + id; };
  const ex = h('div.ex');
  const d = windowed('新建商品', h('form', { onsubmit: safe(async e => {
    e.preventDefault(); go.disabled = true;
    const b = new FormData(); b.set('name', name.value.trim()); b.set('desc', desc.value); b.set('copy', copy.value); for (const k of ['age', 'market']) b.set(k, e.target.elements[k].value); files.forEach(f => b.append('photos', f));
    try { open((await post('/api/items', b)).id); } finally { ready(); if (watch?.public) refreshWatch(); }
  }) }, h('div.form', {}, drop, h('div.fields', {}, h('label', {}, '名称', name), choose('age', '给谁玩', [['', '没定'], ['u3', '3 岁以下'], ['3+', '3 岁以上']]), choose('market', '卖到', [['', '欧美都卖'], ['EU', '欧盟'], ['US', '美国']]), h('label', {}, '介绍', desc), h('label', {}, '上架文案', copy), go, watch?.public && h('p.nil.tip', {}, `照片会发给 AI 模型审核，${watch.hours} 小时后删除，请不要上传含人脸或隐私的照片`))), ex));
  const s = await api('/api/samples');
  ex.replaceChildren(...s.map((q, n) => h('button', { type: 'button', onclick: safe(async () => open((await post('/api/samples/' + n)).id)) }, picture(q.photo, '', 'ex'), `示例：${q.name}`)));
}

// ---------- 回测 ----------
async function score() {
  const me = live, b = await api('/api/backtest'); if (me !== live) return;
  const bar = (t, a, on) => [h('span', {}, t), h('div.tr', { cls: on ? 'me' : '', title: `95% 区间 ${a.lo}–${a.hi}%` }, h('i', { style: { width: a.top3 + '%' } }), h('s', { style: { left: a.lo + '%', width: a.hi - a.lo + '%' } })), h('b', {}, a.top3 + '%')];
  let only = false; const body = h('tbody'), miss = b.rows.filter(r => !r.hit).length;
  const fill = () => body.replaceChildren(...b.rows.filter(r => !only || !r.hit).map(r => h('tr', { cls: r.hit ? '' : 'miss' }, h('td', {}, h('b', {}, r.hit ? '命中' : '漏掉')), h('td', {}, official(r.url) ? h('a', { href: r.url, target: '_blank', rel: 'noopener noreferrer' }, r.product) : r.product), h('td', {}, r.gold.join('、')), h('td', {}, r.pred.join('、')))));
  const sw = h('button', { onclick: () => { only = !only; sw.textContent = only ? `看全部 ${b.n}` : `只看漏掉 ${miss}`; fill(); } }, `只看漏掉 ${miss}`);
  fill();
  view.replaceChildren(h('div.score', {}, h('div.sum', {}, h('div', {}, h('b.n', {}, `${b.n - miss} / ${b.n}`), h('p', {}, `${b.n} 件官方已通报、问题部件可见的玩具和儿童用品，前 3 个提示包含官方所指部件的有 ${b.arms.fast.top3}%`)),
    h('div.cmp', {}, bar('当前版本，约 2.5 秒', b.arms.fast, true), bar('首版，约 37 秒', b.arms.slow), bar('只查案例，不用大模型', b.arms.rule))),
  h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, sw), h('th', {}, '商品'), h('th', {}, '官方指出'), h('th', {}, '我们提示'))), body)));
}

// ---------- 新手引导 ----------
const TOUR = [['.can', '圈出容易出事的部件'], ['.ev', '同类部件的官方通报'], ['.do', '改什么、问工厂什么、送检什么'], ['.rc,.wt', '改完传照片复检，对照近一年同类通报'], ['#new', '换成你自己的商品']];
/** 只在线上版第一次访问时出现；一出现就记下，之后不再打扰 */
function tour() {
  if (!watch?.public || x?.stage !== 'done' || document.querySelector('dialog') || store.get('tour').seen) return;
  store.set('tour', { seen: true });
  let n = 0;
  const hole = h('div.hole'), text = h('b', { 'aria-live': 'polite' }), count = h('span'), next = h('button.go', { type: 'button' });
  const tip = h('div.say', {}, text, h('div', {}, count, h('button', { type: 'button', onclick: e => { e.stopPropagation(); d.close(); } }, '跳过'), next));
  const d = h('dialog.tour', { 'aria-label': '新手引导', onclick: e => { if (++n < TOUR.length) return show(); d.close(); if (e.target === hole) $('#new').click(); }, onclose: () => { d.remove(); scrollTo(0, 0); } }, hole, tip);
  const targets = () => [...document.querySelectorAll(TOUR[n][0])];
  const place = () => {  // 界面会重画、手机上会滚动，所以一直跟着目标走
    if (!d.open) return;
    const rs = targets().map(e => e.getBoundingClientRect());
    if (!rs.length) return d.close();
    const W = innerWidth, H = innerHeight, l = Math.max(2, Math.min(...rs.map(r => r.left))), t = Math.max(2, Math.min(...rs.map(r => r.top))), r = Math.min(W - 2, Math.max(...rs.map(q => q.right))), b = Math.min(H - 2, Math.max(...rs.map(q => q.bottom)));
    Object.assign(hole.style, { left: l + 'px', top: t + 'px', width: r - l + 'px', height: b - t + 'px' });
    const w = tip.offsetWidth, k = tip.offsetHeight, y = b + 10 + k < H ? b + 10 : t - 10 - k > 0 ? t - 10 - k : H - k - 10;
    Object.assign(tip.style, { left: Math.max(8, Math.min(l, W - w - 8)) + 'px', top: y + 'px' });
    requestAnimationFrame(place);
  };
  const show = () => {
    text.textContent = TOUR[n][1]; count.textContent = `${n + 1}/${TOUR.length}`; next.textContent = n < TOUR.length - 1 ? '下一步' : '开始';
    targets()[0]?.scrollIntoView({ block: 'center' }); next.focus();
  };
  document.body.append(d); d.showModal(); show(); place();
}

// ---------- 路由 ----------
const route = safe(async () => {
  live++; const me = live; scrollTo(0, 0);
  const [, page, id] = location.hash.split('/'), onScore = page === 'score';
  document.querySelectorAll('[data-nav]').forEach(a => { const on = (a.dataset.nav === 'score') === onScore; a.classList.toggle('on', on); on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); });
  if (onScore) { x = null; await Promise.all([loadList(), score()]); return drawStatus(); }
  if (page !== 'item') {
    x = null; await loadList(); if (me !== live) return;
    if (all.length) return location.replace('#/item/' + all[0].id);
    view.replaceChildren(h('div.hello')); drawStatus(); return create();
  }
  x = await api('/api/items/' + id).catch(() => null); if (me !== live) return;
  if (!x) { toast('这件商品已经不在了'); return location.replace('#/'); }
  part = 0; shot = x.risks[0]?.photo ?? 0; draw(); follow(); await loadList(); seen(); if (me === live) tour();
});
addEventListener('hashchange', route);
addEventListener('keydown', e => { if (x && /^[1-4]$/.test(e.key) && view.querySelectorAll('.tabs button:enabled')[e.key - 1] && !e.target.closest('input,textarea,dialog') && !e.ctrlKey && !e.metaKey && !e.altKey) pick(e.key - 1); });
$('#new').addEventListener('click', safe(create));
$('#sheet').addEventListener('click', () => x?.plan && sheet());
refreshWatch().then(route);  // 先知道是不是线上版，才能给出隐私提醒
