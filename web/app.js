const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const state = { items: [], version: -1, sel: new Set(), filter: 'all', plat: 'all', sort: 'new', q: '', view: 'grid', settings: {}, cards: new Map(), lastOrder: '' };

const api = async (path, body) => {
  const r = await fetch('/api/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  const j = await r.json();
  if (j.error) { toast(j.error, true); throw new Error(j.error); }
  return j;
};
function toast(msg, err) {
  const t = $('#toast'); t.textContent = msg; t.className = 'toast show' + (err ? ' err' : '');
  clearTimeout(toast._t); toast._t = setTimeout(() => t.className = 'toast', 3200);
}
const fmtNum = n => n == null ? '' : n >= 1e9 ? (n / 1e9).toFixed(1).replace('.0', '') + 'B' : n >= 1e6 ? (n / 1e6).toFixed(1).replace('.0', '') + 'M' : n >= 1e3 ? (n / 1e3).toFixed(1).replace('.0', '') + 'K' : String(n);
const fmtDur = s => { if (!s) return ''; s = Math.round(s); const h = s / 3600 | 0, m = (s % 3600) / 60 | 0, ss = s % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(ss).padStart(2, '0'); };
const fmtDate = ts => { if (!ts) return ''; const d = new Date(ts * 1000); return d.toLocaleDateString('vi-VN'); };
const fmtSize = b => !b ? '' : b > 1073741824 ? (b / 1073741824).toFixed(2) + ' GB' : (b / 1048576).toFixed(1) + ' MB';
const fmtSpeed = b => !b ? '' : b > 1048576 ? (b / 1048576).toFixed(1) + ' MB/s' : (b / 1024).toFixed(0) + ' KB/s';
const esc = s => String(s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const EYE = '<svg viewBox="0 0 24 24"><path d="M12 5c5 0 9 4.5 10 7-1 2.5-5 7-10 7S3 14.5 2 12c1-2.5 5-7 10-7zm0 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"/></svg>';
const PH = '<div class="ph"><svg viewBox="0 0 24 24"><path d="M4 5h11a2 2 0 0 1 2 2v2.5l4-2.5v10l-4-2.5V17a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"/></svg></div>';

/* ---------- lọc & sắp xếp ---------- */
function visibleItems() {
  const q = state.q.trim().toLowerCase();
  let arr = state.items.filter(it => {
    if (state.plat !== 'all' && (it.platform || 'fb') !== state.plat) return false;
    if (state.filter === 'video' && it.kind !== 'video') return false;
    if (state.filter === 'reel' && it.kind !== 'reel') return false;
    if (state.filter === 'done' && it.status !== 'done') return false;
    if (q && !(it.title || '').toLowerCase().includes(q)) return false;
    return true;
  });
  const ts = it => it.timestamp || 0;
  const cmp = {
    new: (a, b) => (ts(b) - ts(a)) || (a.idx - b.idx),
    old: (a, b) => (ts(a) || 9e12) - (ts(b) || 9e12) || (b.idx - a.idx),
    views: (a, b) => (b.views ?? -1) - (a.views ?? -1) || (a.idx - b.idx),
    long: (a, b) => (b.duration || 0) - (a.duration || 0),
    short: (a, b) => (a.duration || 9e9) - (b.duration || 9e9),
  }[state.sort];
  return arr.sort(cmp);
}

function statusHTML(it) {
  switch (it.status) {
    case 'info': return '<span class="spinner"></span> Đang lấy thông tin...';
    case 'queued': return '⏳ Chờ tải...';
    case 'downloading': return `⬇ ${it.progress || 0}% · ${fmtSpeed(it.speed)}${it.eta ? ' · còn ' + fmtDur(it.eta) : ''}`;
    case 'done': return `✔ Đã tải ${fmtSize(it.size)} <button class="mini-btn" data-act="show">Mở</button>`;
    case 'error': return `✖ <span title="${esc(it.error)}">Lỗi – bấm Tải để thử lại</span>`;
    default: return it.error ? `<span title="${esc(it.error)}">⚠ Chưa có đủ thông tin</span>` : (it.size ? '≈ ' + fmtSize(it.size) : (it.height ? it.height + 'p' : 'Sẵn sàng'));
  }
}
const stClass = s => ({ done: 'done', error: 'error', downloading: 'dl', queued: 'dl', info: 'info' }[s] || '');

function makeCard(it) {
  const el = document.createElement('div');
  el.className = 'vc';
  el.dataset.id = it.id;
  el.innerHTML = `<div class="thumb">${PH}<input type="checkbox" class="ck"><span class="badge b-kind"></span><span class="badge b-plat"></span><span class="badge b-views"></span><span class="badge b-dur"></span></div>
    <div class="meta"><div class="title"></div><div class="sub"><span class="d"></span><span class="o"></span></div><div class="bar"><i></i></div><div class="st"></div></div>`;
  el.addEventListener('click', e => {
    const act = e.target.dataset.act;
    if (act === 'show') { e.stopPropagation(); api('open', { path: state.items.find(x => x.id === it.id)?.file, select: true }); return; }
    toggleSel(it.id, e.target.classList.contains('ck') ? e.target.checked : !state.sel.has(it.id));
  });
  el.addEventListener('dblclick', () => window.open(it.url, '_blank'));
  el._k = '';
  return el;
}
function updateCard(el, it) {
  const key = [it.title, it.thumb, it.views, it.duration, it.timestamp, it.status, it.progress, it.speed, it.size, it.error, state.sel.has(it.id)].join('|');
  if (el._k === key) return; el._k = key;
  el.classList.toggle('sel', state.sel.has(it.id));
  el.classList.toggle('done', it.status === 'done');
  el.classList.toggle('reel', it.kind === 'reel');
  el.querySelector('.ck').checked = state.sel.has(it.id);
  const th = el.querySelector('.thumb');
  if (it.thumb && th._src !== it.thumb) {
    th._src = it.thumb;
    let img = th.querySelector('img');
    if (!img) { img = document.createElement('img'); img.referrerPolicy = 'no-referrer'; img.loading = 'lazy'; img.onerror = () => img.remove(); th.prepend(img); }
    img.src = it.thumb;
  }
  const pf = it.platform || 'fb';
  const k = el.querySelector('.b-kind'); k.textContent = it.kind === 'reel' ? (pf === 'yt' ? 'SHORTS' : 'REELS') : 'VIDEO'; k.className = 'badge b-kind ' + it.kind;
  const pb = el.querySelector('.b-plat'); pb.textContent = { fb: 'FB', tt: 'TikTok', yt: 'YouTube', dy: 'Douyin' }[pf]; pb.className = 'badge b-plat ' + pf;
  const v = el.querySelector('.b-views'); v.innerHTML = it.views != null ? (it.metric === 'likes' ? '♥ ' : EYE) + fmtNum(it.views) : ''; v.style.display = it.views != null ? '' : 'none';
  const d = el.querySelector('.b-dur'); d.textContent = fmtDur(it.duration); d.style.display = it.duration ? '' : 'none';
  el.querySelector('.title').textContent = it.title || 'Video ' + it.id;
  el.querySelector('.title').title = it.title || '';
  el.querySelector('.d').textContent = fmtDate(it.timestamp) || (it.status === 'info' ? '' : 'Không rõ ngày');
  el.querySelector('.o').textContent = it.views != null ? fmtNum(it.views) + (it.metric === 'likes' ? ' lượt thích' : ' lượt xem') : '';
  el.querySelector('.bar').style.visibility = ['downloading', 'done', 'queued'].includes(it.status) ? 'visible' : 'hidden';
  el.querySelector('.bar i').style.width = (it.status === 'done' ? 100 : it.progress || 0) + '%';
  const st = el.querySelector('.st'); st.className = 'st ' + stClass(it.status); st.innerHTML = statusHTML(it);
}

function render() {
  const list = $('#list');
  const vis = visibleItems();
  const ids = new Set(state.items.map(i => i.id));
  for (const [id, el] of state.cards) if (!ids.has(id)) { el.remove(); state.cards.delete(id); }
  for (const id of [...state.sel]) if (!ids.has(id)) state.sel.delete(id);
  const orderKey = vis.map(i => i.id).join(',');
  if (orderKey !== state.lastOrder) {
    const frag = document.createDocumentFragment();
    for (const it of vis) {
      let el = state.cards.get(it.id);
      if (!el) { el = makeCard(it); state.cards.set(it.id, el); }
      frag.appendChild(el);
    }
    const visIds = new Set(vis.map(v => v.id));
    for (const [id, el] of state.cards) if (!visIds.has(id)) el.remove();
    list.appendChild(frag);
    state.lastOrder = orderKey;
  }
  for (const it of vis) updateCard(state.cards.get(it.id), it);
  $('#empty').classList.toggle('hidden', state.items.length > 0);

  // thống kê
  $('#sTotal').textContent = state.items.length;
  $('#sSel').textContent = state.sel.size;
  $('#sDone').textContent = state.items.filter(i => i.status === 'done').length;
  $('#sViews').textContent = fmtNum(state.items.reduce((s, i) => s + (i.views || 0), 0)) || 0;
  $('#dlCount').textContent = state.sel.size;
  $('#btnDownload').disabled = state.sel.size === 0;
  $('#chkAll').checked = vis.length > 0 && vis.every(i => state.sel.has(i.id));

  // thanh trạng thái tải
  const active = state.items.filter(i => ['queued', 'downloading'].includes(i.status));
  const batch = state.items.filter(i => ['queued', 'downloading', 'done'].includes(i.status));
  const speed = state.items.reduce((s, i) => s + (i.status === 'downloading' ? i.speed || 0 : 0), 0);
  $('#sbSpeed').textContent = speed ? '⚡ ' + fmtSpeed(speed) : '';
  if (active.length) {
    const pct = batch.reduce((s, i) => s + (i.status === 'done' ? 100 : i.progress || 0), 0) / batch.length;
    $('#sbBar').style.width = pct.toFixed(1) + '%';
    $('#sbState').textContent = `Đang tải ${active.filter(i => i.status === 'downloading').length} · chờ ${active.filter(i => i.status === 'queued').length} · xong ${batch.length - active.length}/${batch.length}`;
  } else {
    $('#sbBar').style.width = batch.length ? '100%' : '0';
  }
}

function toggleSel(id, on) {
  on ? state.sel.add(id) : state.sel.delete(id);
  render();
}

/* ---------- đồng bộ với backend ---------- */
let scanWasRunning = false;
async function poll() {
  try {
    const r = await fetch('/api/state?v=' + state.version);
    const s = await r.json();
    state.version = s.version;
    if (s.items) state.items = s.items;
    state.settings = s.settings;
    // đăng nhập
    const chip = $('#loginChip');
    chip.classList.toggle('on', s.logged_in);
    chip.classList.toggle('busy', s.login_running);
    $('#loginText').textContent = s.login_running ? 'Đang chờ đăng nhập...' : s.logged_in ? 'Đã đăng nhập Facebook' : 'Chưa đăng nhập';
    if (s.dy_bookmarklet) state.dyBm = s.dy_bookmarklet;
    $('#dyState').textContent = s.dy_login_running ? '· đang chờ đăng nhập…' : s.dy_logged_in ? '· đã đăng nhập ✔' : '· chưa đăng nhập';
    // quét
    const sc = s.scan;
    const btn = $('#btnScan');
    btn.querySelector('span').textContent = sc.running ? 'Dừng quét' : 'Quét video';
    btn.classList.toggle('scanning', sc.running);
    $('#scanStatus').innerHTML = sc.running ? `<span class="spinner"></span> Đã thấy <b>${sc.found}</b> video · ${esc(sc.phase)}` : '';
    if (scanWasRunning && !sc.running) toast(`Quét xong: ${sc.found} video`);
    scanWasRunning = sc.running;
    $('#btnCancel').classList.toggle('hidden', !s.downloading);
    if (!s.downloading && !sc.running && s.logs.length) $('#sbState').textContent = s.logs[s.logs.length - 1].m;
    $('#logBox').textContent = s.logs.map(l => `[${l.t}] ${l.m}`).join('\n');
    state.tools = s.tools;
    renderLicense(s.license || {});
    renderTg(s.telegram || {});
    state.update = s.update || {};
    renderUpdate(s);
    render();
  } catch (e) { $('#sbState').textContent = 'Mất kết nối với FDown...'; }
  setTimeout(poll, 700);
}

/* ---------- sự kiện ---------- */
$('#scanForm').addEventListener('submit', async e => {
  e.preventDefault();
  if ($('#btnScan').classList.contains('scanning')) { await api('stop_scan'); return; }
  const url = $('#url').value.trim();
  if (!url) { toast('Hãy dán link kênh hoặc video (Facebook, TikTok, YouTube, Douyin)', true); $('#url').focus(); return; }
  const kinds = [];
  if ($('#kVideo').checked) kinds.push('video');
  if ($('#kReel').checked) kinds.push('reel');
  if (!kinds.length) { toast('Chọn ít nhất Video hoặc Reels', true); return; }
  state.sel.clear();
  await api('scan', { url, kinds, limit: +$('#limit').value || 0 });
  api('settings', { kinds, limit: +$('#limit').value || 0 });
});
$('#btnPaste').onclick = async () => { try { $('#url').value = await navigator.clipboard.readText(); $('#url').focus(); } catch { toast('Không đọc được clipboard, hãy Ctrl+V', true); } };
$$('#platSeg button').forEach(b => b.onclick = () => { $$('#platSeg button').forEach(x => x.classList.remove('on')); b.classList.add('on'); state.plat = b.dataset.p; render(); });
function detectPlat(v) { v = v.toLowerCase(); if (v.includes('douyin.com')) return 'dy'; if (/youtu\.?be/.test(v)) return 'yt'; if (v.includes('tiktok.com') || /^@/.test(v.trim())) return 'tt'; if (v.trim()) return 'fb'; return ''; }
$('#url').addEventListener('input', () => { const p = detectPlat($('#url').value); $$('#plats .plat').forEach(x => x.classList.toggle('on', x.dataset.p === p)); });
$('#sort').onchange = e => { state.sort = e.target.value; render(); };
$('#q').oninput = e => { state.q = e.target.value; render(); };
$$('#filterSeg button').forEach(b => b.onclick = () => { $$('#filterSeg button').forEach(x => x.classList.remove('on')); b.classList.add('on'); state.filter = b.dataset.f; render(); });
$$('.view-seg button').forEach(b => b.onclick = () => { $$('.view-seg button').forEach(x => x.classList.remove('on')); b.classList.add('on'); $('#list').className = b.dataset.v; localStorage.view = b.dataset.v; });
$('#chkAll').onchange = e => { visibleItems().forEach(i => e.target.checked ? state.sel.add(i.id) : state.sel.delete(i.id)); render(); };
$$('[data-top]').forEach(b => b.onclick = () => { state.sel.clear(); visibleItems().slice(0, +b.dataset.top).forEach(i => state.sel.add(i.id)); render(); toast(`Đã chọn top ${Math.min(+b.dataset.top, visibleItems().length)} theo "${$('#sort').selectedOptions[0].text.replace(/^\W+/, '')}"`); });
$('#btnInvert').onclick = () => { visibleItems().forEach(i => state.sel.has(i.id) ? state.sel.delete(i.id) : state.sel.add(i.id)); render(); };
$('#btnRemove').onclick = async () => { if (!state.sel.size) return toast('Chưa chọn video nào', true); await api('remove', { ids: [...state.sel] }); state.sel.clear(); };
$('#btnDownload').onclick = async () => {
  const ids = visibleItems().filter(i => state.sel.has(i.id)).map(i => i.id);
  const all = ids.length ? ids : [...state.sel];
  const r = await api('download', { ids: all });
  toast(r.count ? `Đã thêm ${r.count} video vào hàng tải` : 'Các video đã chọn đang được tải');
};
$('#btnCancel').onclick = () => api('cancel');
$('#btnFolder').onclick = () => api('open', {});
$('#btnLog').onclick = () => $('#logModal').classList.remove('hidden');
$('#loginChip').onclick = () => { if (!state.settings) return; openSettings(); };

/* cài đặt */
function openSettings() {
  const s = state.settings;
  $('#setFolder').value = s.folder; $('#setQuality').value = s.quality; $('#setParallel').value = String(s.parallel);
  $('#setFrag').value = s.fragments; $('#fragVal').textContent = s.fragments; $('#setShow').checked = s.show_browser; $('#setSub').checked = s.subfolder;
  const t = state.tools || {};
  $('#toolsInfo').innerHTML = `<span class="${t.ffmpeg ? 'y' : 'n'}">${t.ffmpeg ? '✔' : '⚠'} ffmpeg ${t.ffmpeg ? '' : '(cần để ghép HD)'}</span><span class="${t.aria2c ? 'y' : 'n'}">${t.aria2c ? '✔ aria2c (tăng tốc)' : '○ aria2c chưa có – tuỳ chọn tăng tốc'}</span>`;
  $('#setAutoUpd').checked = s.auto_update !== false;
  if (state.dyBm) $('#dyBm').setAttribute('href', state.dyBm);
  $('#setTg').checked = !!s.tg_enabled; $('#setTgToken').value = s.tg_token || ''; $('#setTgFile').checked = !!s.tg_send_file;
  const u = state.update || {};
  $('#verInfo').textContent = 'Đang dùng v' + (u.current || '?') + (u.available ? ' · có bản mới v' + u.latest : u.checked ? ' · đã là bản mới nhất' : '');
  $('#settingsModal').classList.remove('hidden');
}
$('#btnSettings').onclick = openSettings;
$('#setFrag').oninput = e => $('#fragVal').textContent = e.target.value;
$('#btnPick').onclick = async () => { const r = await api('pick_folder'); $('#setFolder').value = r.folder; };
$('#btnSave').onclick = async () => {
  await api('settings', { quality: $('#setQuality').value, parallel: +$('#setParallel').value, fragments: +$('#setFrag').value, show_browser: $('#setShow').checked, auto_update: $('#setAutoUpd').checked,
    tg_enabled: $('#setTg').checked, tg_token: $('#setTgToken').value.trim(), tg_send_file: $('#setTgFile').checked, subfolder: $('#setSub').checked });
  $('#settingsModal').classList.add('hidden'); toast('Đã lưu cài đặt');
};
$('#btnLogin').onclick = async () => { await api('login'); $('#settingsModal').classList.add('hidden'); toast('Đang mở trình duyệt, hãy đăng nhập rồi đóng cửa sổ đó'); };
$('#btnCookies').onclick = async () => { const r = await api('import_cookies'); if (r.path) toast('Đã nhập cookies'); };
$('#btnLogout').onclick = async () => { await api('logout'); toast('Đã đăng xuất'); };
$('#btnDyLogin').onclick = async () => { await api('login_dy'); $('#settingsModal').classList.add('hidden'); toast('Đang mở trình duyệt: bấm 登录 và quét mã QR bằng app Douyin, xong đóng cửa sổ'); };
$('#dyBm').onclick = e => { e.preventDefault(); toast('Hãy KÉO nút này lên thanh dấu trang của trình duyệt (không bấm ở đây)'); };
$('#btnDyBmCopy').onclick = async () => { await api('copy', { text: state.dyBm || '' }); toast('Đã copy — tạo dấu trang mới, dán vào ô URL, đặt tên "Lấy link Douyin"'); };
$('#btnDyLogout').onclick = async () => { await api('logout_dy'); toast('Đã đăng xuất Douyin'); };
$$('[data-close]').forEach(b => b.onclick = () => b.closest('.modal').classList.add('hidden'));
$$('.modal').forEach(m => m.addEventListener('mousedown', e => { if (e.target === m) m.classList.add('hidden'); }));
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') $$('.modal').forEach(m => m.classList.add('hidden'));
  if (e.ctrlKey && e.key.toLowerCase() === 'a' && !['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) { e.preventDefault(); $('#chkAll').click(); }
});

if (localStorage.view === 'list') $('.view-seg [data-v=list]').click();
$('#url').focus();
poll();

/* ---------- cập nhật ---------- */
let updHidden = false;
function renderUpdate(s) {
  const u = state.update;
  $('#appVer').textContent = u.current ? 'v' + u.current : '';
  const bar = $('#updateBar');
  bar.classList.toggle('hidden', !u.available || (updHidden && !u.installing));
  if (u.available) {
    $('#updVer').textContent = 'v' + u.latest;
    $('#updNote').textContent = u.installing ? (u.status || 'Đang tải bản cập nhật...') : (u.notes || '');
    $('#btnUpdate').disabled = !!u.installing;
    $('#btnUpdate').textContent = u.installing ? (u.progress ? `Đang tải ${u.progress}%` : 'Đang cập nhật...') : (u.can_install ? 'Cập nhật ngay' : 'Tải bản mới');
  }
}
$('#btnUpdate').onclick = async () => {
  const u = state.update || {};
  if (!u.can_install) { window.open(u.url, '_blank'); return; }
  if (state.items.some(i => ['downloading', 'queued'].includes(i.status)) && !confirm('Đang tải video, cập nhật sẽ dừng tải. Tiếp tục?')) return;
  await api('update_install'); toast('Đang tải bản cập nhật, app sẽ tự khởi động lại');
};
$('#btnUpdLater').onclick = () => { updHidden = true; $('#updateBar').classList.add('hidden'); };
$('#btnCheckUpd').onclick = async () => {
  $('#verInfo').textContent = 'Đang kiểm tra...';
  const r = await api('update_check');
  $('#verInfo').textContent = r.available ? `Có bản mới v${r.latest} (đang dùng v${r.current})` : (r.error ? 'Lỗi: ' + r.error : `v${r.current} là bản mới nhất`);
  updHidden = false;
};

/* ---------- bản quyền ---------- */
let licForced = false;
function licLabel(l) {
  if (!l.mode) return '...';
  if (l.ok && l.lifetime) return 'Bản quyền vĩnh viễn';
  if (l.ok && l.mode === 'trial') return `Dùng thử · còn ${l.days} ngày`;
  if (l.ok) return `Bản quyền · còn ${l.days} ngày`;
  return 'Chưa kích hoạt';
}
function renderLicense(l) {
  state.license = l;
  const chip = $('#licChip');
  $('#licText').textContent = licLabel(l);
  chip.classList.toggle('on', !!l.ok && l.mode === 'key');
  chip.classList.toggle('trial', !!l.ok && l.mode === 'trial');
  document.body.classList.toggle('locked', l.mode && !l.ok);
  if (l.mode && !l.ok && !licForced) { licForced = true; openLic(); }
  if (l.ok) licForced = false;
  $('#licClose').classList.toggle('hidden', l.mode && !l.ok);
}
function openLic() {
  const l = state.license || {};
  $('#licMid').value = l.mid || '';
  const st = $('#licState');
  st.className = 'lic-state ' + (l.ok ? (l.mode === 'key' ? 'ok' : '') : 'bad');
  st.innerHTML = l.ok
    ? (l.mode === 'trial' ? `🎁 <b>Đang dùng thử</b> — còn <b>${l.days}</b> ngày. Mua key để dùng lâu dài.`
                          : `✅ <b>Đã kích hoạt</b> — ${l.lifetime ? 'vĩnh viễn' : 'còn ' + l.days + ' ngày'}.`)
    : `🔒 <b>Chưa kích hoạt</b><br>${l.msg || 'Hãy mua key để tiếp tục sử dụng FDown.'}`;
  $('#licErr').textContent = '';
  $('#licBot').textContent = '@' + (l.bot || 'mmoappstore_bot');
  $('#licModal').classList.remove('hidden');
}
const botUrl = () => 'https://t.me/' + ((state.license || {}).bot || 'mmoappstore_bot') + '?start=fdown';
$('#licChip').onclick = openLic;
$('#licClose').onclick = () => $('#licModal').classList.add('hidden');
$('#licBot').onclick = e => { e.preventDefault(); window.open(botUrl(), '_blank'); };
$('#btnBuy').onclick = () => window.open(botUrl(), '_blank');
$('#btnCopyMid').onclick = async () => { await api('copy', { text: $('#licMid').value }); toast('Đã copy mã máy'); };
$('#btnActivate').onclick = async () => {
  const key = $('#licKey').value.trim();
  if (!key) { $('#licErr').textContent = 'Hãy dán key vào ô trên.'; return; }
  const r = await api('activate', { key });
  if (r.ok_activate) { renderLicense(r); $('#licModal').classList.add('hidden'); $('#licKey').value = ''; toast('🎉 Kích hoạt thành công!'); }
  else $('#licErr').textContent = r.error || 'Kích hoạt thất bại';
};

/* ---------- telegram ---------- */
function renderTg(t) {
  const chip = $('#tgChip');
  chip.classList.toggle('hidden', !t.enabled);
  chip.classList.toggle('on', !!t.running && !!t.owner);
  chip.classList.toggle('wait', !!t.running && !t.owner);
  $('#tgText').textContent = t.running ? (t.owner ? 'Telegram @' + t.bot : 'Chờ ghép nối') : (t.error ? 'Telegram lỗi' : 'Telegram tắt');
  const box = $('#tgStatus');
  if (!box) return;
  if (!t.enabled) box.innerHTML = 'Tạo bot riêng: mở Telegram → <b>@BotFather</b> → /newbot → copy token dán vào ô trên → bật công tắc → Lưu.';
  else if (t.error) box.innerHTML = '❌ ' + t.error;
  else if (!t.running) box.innerHTML = 'Đang kết nối...';
  else if (!t.owner) box.innerHTML = `Mở bot <b>@${t.bot}</b> trên Telegram và gửi mã ghép nối:<br><span class="code">${t.pair_code}</span><br>Sau đó bảng điều khiển sẽ được ghim trong chat.`;
  else box.innerHTML = `✅ Đã kết nối bot <b>@${t.bot}</b>${t.owner_name ? ' với ' + t.owner_name : ''}. Gửi link vào chat là FDown tự tải.`;
}
$('#tgChip').onclick = openSettings;
$('#btnTgPanel').onclick = async () => { await api('tg_panel'); toast('Đã ghim lại bảng điều khiển trên Telegram'); };
$('#btnTgUnpair').onclick = async () => { await api('tg_unpair'); toast('Đã huỷ ghép nối, mã mới đã tạo'); };
