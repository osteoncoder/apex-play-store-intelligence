/* ================================================================
   app.js — multi-view shell: routing, explorer, details, compare,
   watchlist, category/market/reports. Does not replace charts.js
   or the ML dashboard; it shows those sections as discrete views.
   ================================================================ */

const WL_KEY = 'apex.watchlist.v1';
const HIST_KEY = 'apex.predhistory.v1';
const VIEW_IDS = {
  overview: 'view-overview',
  explorer: 'view-explorer',
  detail: 'view-detail',
  compare: 'view-compare',
  categories: 'view-categories',
  market: 'view-market',
  insights: 'view-insights',
  'rating-pred': 'view-rating-pred',
  'tier-pred': 'view-tier-pred',
  'model-perf': 'view-model-perf',
  anomalies: 'view-anomalies',
  history: 'view-history',
  watchlist: 'view-watchlist',
  reports: 'view-reports',
  data: 'view-data',
  settings: 'view-settings',
  about: 'view-about',
};
const LEGACY_HASH = {
  overview: 'overview', quality: 'overview', reach: 'overview',
  trajectory: 'overview', expansion: 'overview', categories: 'categories',
  monetization: 'market', 'rating-pred': 'rating-pred',
  'tier-pred': 'tier-pred', 'model-perf': 'model-perf',
};

let catalogReady = false;
let explorerState = { page: 1, page_size: 25 };
let compareIds = [];
let lastRoute = '';
let localIndex = null;
let lastInsights = null;

function el(id){ return document.getElementById(id); }
function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
    '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;',
  }[c]));
}
function isMissing(v){
  return v == null || v === '' || (typeof v === 'number' && !isFinite(v));
}
function cell(v, fmt){
  if(isMissing(v)) return '<span class="muted">Unavailable</span>';
  return fmt ? fmt(v) : esc(String(v));
}
function fmtSize(n){ return (n >= 10 ? n.toFixed(1) : n.toFixed(2)) + ' MB'; }
function fmtPrice(n){ return n > 0 ? '$' + n.toFixed(2) : 'Free'; }
function fmtRating(n){ return Number(n).toFixed(2); }
function apiRoot(){
  return (typeof window !== 'undefined' && window.APEX_API_BASE)
    ? String(window.APEX_API_BASE).replace(/\/$/, '') : '';
}
function apiUrl(path){
  if(path.startsWith('http')) return path;
  const root = apiRoot();
  if(!root) return path;
  if(path.startsWith('/')) return root + path;
  return root + '/' + path;
}

async function apiGet(path){
  const urls = [path, '/' + path.replace(/^\//, '')];
  let last = null;
  for(const u of urls){
    try{
      if(typeof fetchJSON === 'function') return await fetchJSON(u);
      const res = await fetch(apiUrl(u), { credentials: 'same-origin' });
      if(!res.ok) throw new Error('HTTP ' + res.status);
      return await res.json();
    }catch(err){ last = err; }
  }
  throw last || new Error('request failed');
}

function fnv1a64Hex(str){
  let h = 14695981039346656037n;
  const bytes = new TextEncoder().encode(str);
  for(const b of bytes){
    h ^= BigInt(b);
    h = (h * 1099511628211n) & 0xFFFFFFFFFFFFFFFFn;
  }
  return h.toString(16).padStart(16, '0');
}
function fmtNum(v, digits){
  if(isMissing(v)) return '';
  return Number(v).toFixed(digits);
}
function identityKey(r){
  const reviews = isMissing(r.reviews) ? '0' : String(Math.floor(r.reviews));
  const installs = isMissing(r.installs) ? '' : String(Math.floor(r.installs));
  return [r.app || '', r.category || '', fmtNum(r.rating, 2), reviews, installs,
          fmtNum(r.size_mb, 3), fmtNum(r.price, 2)].join('|');
}
function makeAppId(r){ return fnv1a64Hex(identityKey(r)); }

function rowFromDF(r){
  const price = r.price;
  let lu = r.last_updated;
  if(lu instanceof Date) lu = lu.toISOString();
  return {
    app_id: r.app_id || makeAppId(r),
    app: r.app,
    category: r.category,
    rating: isFinite(r.rating) ? r.rating : null,
    reviews: isFinite(r.reviews) ? r.reviews : 0,
    installs: isFinite(r.installs) ? r.installs : null,
    size_mb: isFinite(r.size_mb) ? r.size_mb : null,
    price: isFinite(price) ? price : null,
    type: r.type || (isFinite(price) ? (price > 0 ? 'Paid' : 'Free') : 'Unknown'),
    last_updated: lu || null,
    content_rating: r.content_rating || null,
    package_id: r.package_id || null,
  };
}

function ensureLocalIndex(){
  if(localIndex || typeof DF === 'undefined') return localIndex;
  const rows = DF.map(rowFromDF);
  const seen = {};
  rows.forEach(r => {
    if(!seen[r.app_id]){ seen[r.app_id] = 1; return; }
    seen[r.app_id] += 1;
    r.app_id = r.app_id + '-' + seen[r.app_id];
  });
  const byId = {};
  rows.forEach(r => { byId[r.app_id] = r; });
  localIndex = { rows, byId };
  return localIndex;
}

function localFilter(params){
  const idx = ensureLocalIndex();
  if(!idx) return { total: 0, apps: [], page: 1, pages: 1, page_size: params.page_size || 25 };
  let rows = idx.rows.slice();
  const q = (params.q || '').trim().toLowerCase();
  if(q) rows = rows.filter(r => (r.app || '').toLowerCase().includes(q));
  if(params.category) rows = rows.filter(r => r.category === params.category);
  if(params.rating_min != null) rows = rows.filter(r => r.rating != null && r.rating >= params.rating_min);
  if(params.rating_max != null) rows = rows.filter(r => r.rating != null && r.rating <= params.rating_max);
  if(params.installs_min != null) rows = rows.filter(r => r.installs != null && r.installs >= params.installs_min);
  if(params.installs_max != null) rows = rows.filter(r => r.installs != null && r.installs <= params.installs_max);
  if(params.type) rows = rows.filter(r => r.type === params.type);
  const field = ({rating:'rating', installs:'installs', reviews:'reviews', size_mb:'size_mb', size:'size_mb', name:'app', app:'app'}[params.sort] || 'installs');
  const dir = params.order === 'asc' ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[field], vb = b[field];
    const ma = va == null || va === '', mb = vb == null || vb === '';
    if(ma && mb) return 0;
    if(ma) return 1;
    if(mb) return -1;
    if(typeof va === 'string') return va.localeCompare(vb) * dir;
    return (va - vb) * dir;
  });
  const pageSize = params.page_size || 25;
  const page = params.page || 1;
  const total = rows.length;
  const start = (page - 1) * pageSize;
  return {
    total, page, page_size: pageSize, pages: Math.max(1, Math.ceil(total / pageSize) || 1),
    apps: rows.slice(start, start + pageSize),
  };
}

async function listApps(params){
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if(v !== undefined && v !== null && v !== '') qs.set(k, v);
  });
  try{
    return await apiGet('api/apps?' + qs.toString());
  }catch(err){
    return Object.assign({ fallback: true }, localFilter(params));
  }
}

async function getApp(id){
  try{
    return await apiGet('api/apps/' + encodeURIComponent(id));
  }catch(err){
    const idx = ensureLocalIndex();
    const app = idx && idx.byId[id];
    if(!app) throw err;
    return localDetail(app);
  }
}

function localDetail(app){
  const rows = (typeof DF !== 'undefined' ? DF : []).filter(r => r.category === app.category);
  const rated = rows.map(r => r.rating).filter(isFinite);
  const avg = rated.length ? rated.reduce((s, x) => s + x, 0) / rated.length : null;
  let rank = null, pct = null;
  if(app.rating != null && rated.length){
    const gt = rated.filter(x => x > app.rating).length;
    rank = gt + 1;
    pct = Math.round(1000 * rated.filter(x => x <= app.rating).length / rated.length) / 10;
  }
  const similar = rows
    .map(rowFromDF)
    .filter(r => r.app_id !== app.app_id)
    .slice()
    .sort((a, b) => {
      const da = Math.abs((a.rating || 0) - (app.rating || 0));
      const db = Math.abs((b.rating || 0) - (app.rating || 0));
      return da - db;
    })
    .slice(0, 8);
  return {
    app,
    category_benchmark: {
      category: app.category, n_apps: rows.length, n_rated: rated.length,
      avg_rating: avg == null ? null : Math.round(avg * 1000) / 1000,
      app_rating: app.rating, rating_percentile: pct, rank_by_rating: rank, rank_of: rated.length,
    },
    similar,
  };
}

async function compareApps(ids){
  try{
    return await apiGet('api/apps/compare?ids=' + ids.map(encodeURIComponent).join(','));
  }catch(err){
    const idx = ensureLocalIndex();
    const apps = ids.map(id => idx && idx.byId[id]).filter(Boolean);
    if(apps.length < 2) throw err;
    return { apps, missing_ids: ids.filter(id => !idx.byId[id]), insights: localInsights(apps) };
  }
}

function localInsights(apps){
  const pick = (key, label, preferMax) => {
    const scored = apps.filter(a => !isMissing(a[key]));
    if(!scored.length) return { metric: label, status: 'unavailable', detail: 'Unavailable for the selected apps.' };
    const best = scored.reduce((m, a) => preferMax ? (a[key] > m[key] ? a : m) : (a[key] < m[key] ? a : m));
    const names = scored.filter(a => a[key] === best[key]).map(a => a.app);
    return { metric: label, status: 'ok', leaders: names, value: best[key],
      detail: names.join(' and ') + (preferMax ? ' highest' : ' smallest') + ' on ' + label.toLowerCase() + '.' };
  };
  return [
    pick('rating', 'Rating', true),
    pick('installs', 'Reported installs', true),
    pick('reviews', 'Review count', true),
    pick('size_mb', 'App size', false),
  ];
}

async function searchApps(q){
  try{
    const data = await apiGet('api/apps/search?q=' + encodeURIComponent(q) + '&limit=10');
    return data.apps || [];
  }catch(err){
    return localFilter({ q, page: 1, page_size: 10, sort: 'installs', order: 'desc' }).apps;
  }
}

/* ---------- routing ---------- */

function currentHash(){
  try{ return (typeof location !== 'undefined' && location.hash) || ''; }
  catch(e){ return ''; }
}

function parseHash(){
  const raw = currentHash().replace(/^#/, '');
  if(!raw) return { view: 'overview', id: null, query: new URLSearchParams() };
  const [pathPart, qs] = raw.split('?');
  const path = pathPart.replace(/^\//, '');
  const parts = path.split('/').filter(Boolean);
  const query = new URLSearchParams(qs || '');
  if(parts[0] === 'app' && parts[1]) return { view: 'detail', id: decodeURIComponent(parts[1]), query };
  if(LEGACY_HASH[parts[0]] && parts.length === 1 && !pathPart.startsWith('/')) {
    return { view: LEGACY_HASH[parts[0]], id: null, query, scroll: parts[0] };
  }
  const view = VIEW_IDS[parts[0]] ? parts[0] : 'overview';
  return { view, id: null, query };
}

function go(hash, replace){
  const next = hash.startsWith('#') ? hash : '#' + hash;
  try{
    if(replace && typeof history !== 'undefined' && history.replaceState) history.replaceState(null, '', next);
    else if(typeof location !== 'undefined') location.hash = next;
  }catch(e){ /* sandbox / file hosts without history */ }
  if(replace) onRoute();
}

function showView(name){
  Object.entries(VIEW_IDS).forEach(([key, id]) => {
    const node = el(id);
    if(!node) return;
    const on = key === name;
    node.hidden = !on;
    node.classList.toggle('is-active', on);
  });
  const nav = (typeof document.querySelectorAll === 'function') ? document.querySelectorAll('.nav-list a') : [];
  nav.forEach(a => {
    const route = a.getAttribute('data-route');
    a.classList.toggle('active', route === name || (name === 'detail' && route === 'explorer'));
  });
  if(typeof window !== 'undefined' && window.scrollTo) window.scrollTo(0, 0);
  requestAnimationFrame(() => {
    if(typeof Plotly === 'undefined') return;
    const plots = (typeof document.querySelectorAll === 'function') ? document.querySelectorAll('.view.is-active [id^="chart"]') : [];
    plots.forEach(node => {
      try{ if(node && node.data) Plotly.Plots.resize(node); }catch(e){ /* plot not ready */ }
    });
  });
}

function onRoute(){
  const route = parseHash();
  lastRoute = currentHash();
  const mobile = el('appShell');
  if(mobile) mobile.classList.remove('nav-open');
  if(route.view === 'detail' && route.id){
    showView('detail');
    renderDetail(route.id);
    return;
  }
  showView(route.view);
  if(route.view === 'explorer'){
    hydrateExplorerForm(route.query);
    loadExplorer();
  }
  if(route.view === 'compare'){
    const ids = (route.query.get('ids') || '').split(',').filter(Boolean);
    if(ids.length) compareIds = ids.slice(0, 5);
    renderAppCompare();
  }
  if(route.view === 'categories') renderCategories(route.query);
  if(route.view === 'market') renderMarket(route.query);
  if(route.view === 'insights') renderInsights();
  if(route.view === 'anomalies') renderAnomalies(route.query);
  if(route.view === 'history') renderHistory();
  if(route.view === 'model-perf' && typeof window.renderExplainability === 'function') window.renderExplainability(false);
  if(route.view === 'watchlist') renderWatchlist();
  if(route.view === 'reports') renderReports();
  if(route.view === 'data' && typeof window.renderDataCenter === 'function') window.renderDataCenter();
  if(route.view === 'settings' && typeof window.renderSettings === 'function') window.renderSettings();
  if(route.scroll && route.view === 'overview'){
    const sec = el(route.scroll);
    if(sec) setTimeout(() => sec.scrollIntoView({ behavior: 'smooth', block: 'start' }), 50);
  }
}

function initShell(){
  const shell = el('appShell');
  const toggle = el('sidebarToggle');
  const openBtn = el('navOpen');
  const backdrop = el('navBackdrop');
  if(toggle && shell){
    toggle.addEventListener('click', () => {
      shell.classList.toggle('sidebar-collapsed');
      toggle.textContent = shell.classList.contains('sidebar-collapsed') ? '»' : '«';
    });
  }
  if(openBtn && shell){
    openBtn.addEventListener('click', () => shell.classList.add('nav-open'));
  }
  if(backdrop && shell){
    backdrop.addEventListener('click', () => shell.classList.remove('nav-open'));
  }
  if(typeof window !== 'undefined' && window.addEventListener){
    window.addEventListener('hashchange', onRoute);
  }
  const form = el('explorerForm');
  if(form){
    form.addEventListener('submit', e => {
      e.preventDefault();
      explorerState.page = 1;
      go('#/explorer?' + explorerQuery().toString());
    });
  }
  const catSel = el('catSelect');
  if(catSel){
    catSel.addEventListener('change', () => {
      const v = catSel.value;
      go(v ? '#/categories?name=' + encodeURIComponent(v) : '#/categories');
    });
  }
  const mktForm = el('marketForm');
  if(mktForm){
    mktForm.addEventListener('submit', e => {
      e.preventDefault();
      const qs = new URLSearchParams();
      const c = el('mktCategory'); const t = el('mktType'); const r = el('mktRmin');
      if(c && c.value) qs.set('category', c.value);
      if(t && t.value) qs.set('type', t.value);
      if(r && r.value) qs.set('rating_min', r.value);
      go('#/market' + (qs.toString() ? '?' + qs.toString() : ''));
    });
  }
  const mktClear = el('mktClear');
  if(mktClear) mktClear.addEventListener('click', () => go('#/market'));
  const gen = el('btnGenerateInsights');
  if(gen) gen.addEventListener('click', () => generateInsights());
  const anomForm = el('anomForm');
  if(anomForm){
    anomForm.addEventListener('submit', e => {
      e.preventDefault();
      const t = el('anomType');
      go('#/anomalies' + (t && t.value ? '?type=' + encodeURIComponent(t.value) : ''));
    });
  }
  const histClear = el('histClear');
  if(histClear) histClear.addEventListener('click', () => {
    localStorage.removeItem(HIST_KEY);
    renderHistory();
  });
  const perm = el('btnPermImportance');
  if(perm) perm.addEventListener('click', () => window.renderExplainability(true));
  const clear = el('exClear');
  if(clear) clear.addEventListener('click', () => {
    ['exQ','exCategory','exRmin','exRmax','exImin','exImax','exType'].forEach(id => { const n = el(id); if(n) n.value = ''; });
    el('exSort').value = 'installs';
    el('exOrder').value = 'desc';
    explorerState.page = 1;
    go('#/explorer');
  });
  const body = el('explorerBody');
  if(body){
    body.addEventListener('click', e => {
      const tr = e.target.closest('tr[data-id]');
      if(tr) go('#/app/' + encodeURIComponent(tr.getAttribute('data-id')));
    });
  }
  const cs = el('compareSearch');
  if(cs){
    let t = null;
    cs.addEventListener('input', () => {
      clearTimeout(t);
      t = setTimeout(() => suggestCompare(cs.value), 180);
    });
  }
  try{
    if(typeof location !== 'undefined' && !location.hash && typeof history !== 'undefined'){
      history.replaceState(null, '', '#/overview');
    }
  }catch(e){}
}

function explorerQuery(){
  const qs = new URLSearchParams();
  const map = {
    q: 'exQ', category: 'exCategory', rating_min: 'exRmin', rating_max: 'exRmax',
    installs_min: 'exImin', installs_max: 'exImax', type: 'exType',
    sort: 'exSort', order: 'exOrder',
  };
  Object.entries(map).forEach(([k, id]) => {
    const n = el(id);
    if(n && n.value) qs.set(k, n.value);
  });
  if(explorerState.page > 1) qs.set('page', String(explorerState.page));
  qs.set('page_size', String(explorerState.page_size));
  return qs;
}

function hydrateExplorerForm(query){
  const set = (id, key) => { const n = el(id); if(n && query.has(key)) n.value = query.get(key); };
  set('exQ', 'q'); set('exCategory', 'category'); set('exRmin', 'rating_min');
  set('exRmax', 'rating_max'); set('exImin', 'installs_min'); set('exImax', 'installs_max');
  set('exType', 'type'); set('exSort', 'sort'); set('exOrder', 'order');
  explorerState.page = Math.max(1, parseInt(query.get('page') || '1', 10) || 1);
}

function fillSelectOptions(sel, cats){
  if(!sel) return;
  const current = sel.value;
  const first = sel.querySelector('option[value=""]');
  sel.innerHTML = '';
  if(first) sel.appendChild(first);
  else {
    const o = document.createElement('option');
    o.value = ''; o.textContent = 'All';
    sel.appendChild(o);
  }
  cats.forEach(c => {
    const o = document.createElement('option');
    o.value = c; o.textContent = c;
    sel.appendChild(o);
  });
  if(current) sel.value = current;
}

function fillCategorySelects(){
  const cats = [...new Set((typeof DF !== 'undefined' ? DF : []).map(d => d.category))].sort();
  fillSelectOptions(el('exCategory'), cats);
  fillSelectOptions(el('catSelect'), cats);
  fillSelectOptions(el('mktCategory'), cats);
}

async function loadExplorer(){
  const qs = explorerQuery();
  const params = Object.fromEntries(qs.entries());
  if(params.rating_min) params.rating_min = parseFloat(params.rating_min);
  if(params.rating_max) params.rating_max = parseFloat(params.rating_max);
  if(params.installs_min) params.installs_min = parseInt(params.installs_min, 10);
  if(params.installs_max) params.installs_max = parseInt(params.installs_max, 10);
  params.page = explorerState.page;
  params.page_size = explorerState.page_size;
  const body = el('explorerBody');
  if(body) body.innerHTML = '<tr><td colspan="7" class="muted">Loading catalog…</td></tr>';
  const data = await listApps(params);
  const count = el('explorerCount');
  if(count) count.textContent = (data.total || 0).toLocaleString();
  if(!body) return;
  const apps = data.apps || [];
  if(!apps.length){
    body.innerHTML = '<tr><td colspan="7" class="muted">No applications match these filters.</td></tr>';
  }else{
    body.innerHTML = apps.map(a => `<tr data-id="${esc(a.app_id)}" tabindex="0">
      <td><div class="app-name">${esc(a.app)}</div>${a.package_id ? `<div class="app-pkg">${esc(a.package_id)}</div>` : ''}</td>
      <td>${esc(a.category)}</td>
      <td class="num">${cell(a.rating, fmtRating)}</td>
      <td class="num">${cell(a.reviews, v => fmtCompact(v))}</td>
      <td class="num">${cell(a.installs, v => fmtCompact(v))}</td>
      <td class="num">${cell(a.size_mb, fmtSize)}</td>
      <td class="num">${cell(a.price, fmtPrice)}</td>
    </tr>`).join('');
  }
  renderPager(data);
}

function renderPager(data){
  const box = el('explorerPager');
  if(!box) return;
  const page = data.page || 1, pages = data.pages || 1, total = data.total || 0;
  if(!total){ box.innerHTML = ''; return; }
  const btn = (p, label, disabled) =>
    `<button type="button" class="page-btn${p === page ? ' active' : ''}" data-page="${p}" ${disabled ? 'disabled' : ''}>${label}</button>`;
  const windowPages = [];
  const lo = Math.max(1, page - 2), hi = Math.min(pages, page + 2);
  for(let i = lo; i <= hi; i++) windowPages.push(i);
  box.innerHTML = [
    `<span class="pager-meta">Page ${page} of ${pages}</span>`,
    btn(Math.max(1, page - 1), 'Prev', page <= 1),
    ...windowPages.map(p => btn(p, String(p), false)),
    btn(Math.min(pages, page + 1), 'Next', page >= pages),
  ].join('');
  box.querySelectorAll('button[data-page]').forEach(b => {
    b.addEventListener('click', () => {
      explorerState.page = parseInt(b.getAttribute('data-page'), 10);
      go('#/explorer?' + explorerQuery().toString());
    });
  });
}

/* ---------- detail ---------- */

function watchlistIds(){
  if(window._apexWatchCache) return window._apexWatchCache.slice();
  try{ return JSON.parse(localStorage.getItem(WL_KEY) || '[]'); }
  catch(e){ return []; }
}
function saveWatchlist(ids){
  localStorage.setItem(WL_KEY, JSON.stringify(ids));
  window._apexWatchCache = ids.slice();
}
function inWatchlist(id){ return watchlistIds().includes(id); }
function toggleWatch(id){
  const ids = watchlistIds();
  const i = ids.indexOf(id);
  const on = i < 0;
  if(i >= 0) ids.splice(i, 1);
  else ids.push(id);
  saveWatchlist(ids);
  if(window.APEX_USER){
    const method = on ? 'POST' : 'DELETE';
    fetch(apiUrl('/api/me/watchlist/' + encodeURIComponent(id)), { method, credentials: 'same-origin' })
      .then(r => r.json()).then(d => { if(d.ids) saveWatchlist(d.ids); })
      .catch(() => {});
  }
}

function naCard(label, value, fmt){
  return `<div class="stat-card"><div class="kpi-label">${esc(label)}</div>
    <div class="kpi-value small">${cell(value, fmt)}</div></div>`;
}

async function renderDetail(id){
  const root = el('detailRoot');
  const title = el('detailTitle');
  const actions = el('detailActions');
  if(root) root.innerHTML = '<p class="muted">Loading application…</p>';
  let data;
  try{ data = await getApp(id); }
  catch(err){
    if(root) root.innerHTML = `<div class="unavailable"><h3>App not found</h3><p>${esc(err.message || err)}</p></div>`;
    return;
  }
  const a = data.app;
  const b = data.category_benchmark || {};
  if(title) title.textContent = a.app;
  const saved = inWatchlist(a.app_id);
  if(actions){
    actions.innerHTML = `
      <button type="button" class="btn-ghost" id="btnBackExplorer">← Explorer</button>
      <button type="button" class="btn-ghost" id="btnWatch">${saved ? 'Remove from Watchlist' : 'Add to Watchlist'}</button>
      <button type="button" class="btn-primary" id="btnCompareThis">Compare</button>`;
    el('btnBackExplorer').onclick = () => go('#/explorer');
    el('btnWatch').onclick = () => { toggleWatch(a.app_id); renderDetail(id); };
    el('btnCompareThis').onclick = () => {
      compareIds = Array.from(new Set([...compareIds, a.app_id])).slice(0, 5);
      go('#/compare?ids=' + compareIds.join(','));
    };
  }
  const lu = a.last_updated ? esc(String(a.last_updated).slice(0, 10)) : cell(null);
  const benchNote = b.rank_by_rating
    ? `Rated ${fmtRating(a.rating)} — rank ${b.rank_by_rating} of ${b.rank_of} rated apps in ${esc(a.category)} (percentile ${b.rating_percentile}). Category mean ${b.avg_rating == null ? 'unavailable' : fmtRating(b.avg_rating)}.`
    : (a.rating == null
      ? 'This listing has no valid rating (unrated apps are stored as missing, not as 0.0), so a category rank cannot be computed.'
      : 'Category rating average is unavailable.');
  const similar = (data.similar || []).map(s => `
    <a class="similar-card" href="#/app/${encodeURIComponent(s.app_id)}">
      <div class="app-name">${esc(s.app)}</div>
      <div class="tiny">${cell(s.rating, fmtRating)} · ${cell(s.installs, fmtCompact)} installs</div>
    </a>`).join('') || '<p class="muted">No other apps in this category.</p>';

  root.innerHTML = `
    <h3 class="perf-h">A. Application overview</h3>
    <div class="kpi-grid detail-kpis">
      ${naCard('Category', a.category)}
      ${naCard('Rating', a.rating, fmtRating)}
      ${naCard('Reviews', a.reviews, fmtCompact)}
      ${naCard('Reported installs', a.installs, v => fmtCompact(v) + (a.install_tier ? ' · ' + a.install_tier : ''))}
      ${naCard('Size', a.size_mb, fmtSize)}
      ${naCard('Price / type', a.price, v => fmtPrice(v) + ' · ' + (a.type || ''))}
      ${naCard('Content rating', a.content_rating)}
      ${naCard('Last updated', a.last_updated, v => String(v).slice(0, 10))}
    </div>
    <p class="chart-note">Installs are the Play-reported band lower bound, not an exact download count. Package: ${cell(a.package_id)}.</p>

    <h3 class="perf-h">B. Performance analysis</h3>
    <div class="grid-2">
      <div class="card"><div id="chartDetailBars" class="plot" style="height:280px;"></div></div>
      <div class="card detail-copy">
        <p>Rating ${cell(a.rating, fmtRating)} with ${cell(a.reviews, fmtCompact)} reviews and ${cell(a.installs, v => fmtCompact(v))} reported installs.</p>
        <p>Size ${cell(a.size_mb, fmtSize)}; listed price ${cell(a.price, fmtPrice)}. Last updated ${lu}.</p>
        <p class="tiny">These figures describe this snapshot row — they are not growth rates or revenue.</p>
      </div>
    </div>

    <h3 class="perf-h">C. Category benchmark</h3>
    <div class="card">
      <p>${benchNote}</p>
      <p class="tiny">${esc(a.category)}: ${b.n_apps != null ? b.n_apps.toLocaleString() : '—'} apps in this catalog slice (${b.n_rated != null ? b.n_rated.toLocaleString() : '—'} rated).</p>
    </div>

    <h3 class="perf-h">D. Similar applications</h3>
    <p class="section-desc">Same category, ranked by closeness of rating, log-installs and size. Not a collaborative-filter recommender.</p>
    <div class="similar-grid">${similar}</div>
  `;
  drawDetailChart(a);
}

function drawDetailChart(a){
  const node = el('chartDetailBars');
  if(!node || typeof Plotly === 'undefined') return;
  const labels = [], values = [];
  if(!isMissing(a.rating)){ labels.push('Rating'); values.push(a.rating); }
  if(!isMissing(a.reviews)){ labels.push('log10(reviews+1)'); values.push(Math.log10(a.reviews + 1)); }
  if(!isMissing(a.installs)){ labels.push('log10(installs+1)'); values.push(Math.log10(a.installs + 1)); }
  if(!isMissing(a.size_mb)){ labels.push('Size (MB, /50)'); values.push(a.size_mb / 50); }
  if(!labels.length){
    node.innerHTML = '<div class="data-gap"><h3>No numeric fields</h3><p>Rating, reviews, installs and size are all unavailable for this row.</p></div>';
    return;
  }
  Plotly.newPlot(node, [{
    type: 'bar', x: labels, y: values, marker: { color: ['#a855f7','#2dd4ea','#f472b6','#fbbf62'] },
    hovertemplate: '%{x}: %{y:.2f}<extra></extra>',
  }], {
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Inter, sans-serif', color: '#b1a8cf', size: 12 },
    margin: { t: 16, l: 40, r: 16, b: 80 },
    yaxis: { gridcolor: 'rgba(168,85,247,0.08)', title: 'Comparable units (not a single scale)' },
    xaxis: { tickangle: -20 },
  }, { displayModeBar: false, responsive: true });
}

/* ---------- compare ---------- */

async function suggestCompare(q){
  const box = el('compareSuggest');
  if(!box) return;
  if(!q || q.trim().length < 2){ box.hidden = true; box.innerHTML = ''; return; }
  const apps = await searchApps(q.trim());
  if(!apps.length){ box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = apps.map(a => `<button type="button" class="suggest-item" data-id="${esc(a.app_id)}">
    <span>${esc(a.app)}</span><span class="tiny">${esc(a.category)} · ${cell(a.rating, fmtRating)}</span>
  </button>`).join('');
  box.querySelectorAll('button').forEach(b => {
    b.addEventListener('click', () => {
      addCompare(b.getAttribute('data-id'));
      box.hidden = true;
      el('compareSearch').value = '';
    });
  });
}

function addCompare(id){
  if(compareIds.includes(id)) return;
  if(compareIds.length >= 5) return;
  compareIds.push(id);
  go('#/compare?ids=' + compareIds.join(','));
}
function removeCompare(id){
  compareIds = compareIds.filter(x => x !== id);
  go('#/compare' + (compareIds.length ? '?ids=' + compareIds.join(',') : ''));
}

async function renderAppCompare(){
  const chips = el('compareChips');
  const root = el('compareRoot');
  const count = el('compareCount');
  if(count) count.textContent = String(compareIds.length);
  if(chips){
    if(!compareIds.length) chips.innerHTML = '<span class="muted">No apps selected yet.</span>';
    else {
      const idx = ensureLocalIndex();
      chips.innerHTML = compareIds.map(id => {
        const name = (idx && idx.byId[id] && idx.byId[id].app) || id;
        return `<span class="app-chip">${esc(name)} <button type="button" data-rm="${esc(id)}" aria-label="Remove">×</button></span>`;
      }).join('');
      chips.querySelectorAll('button[data-rm]').forEach(b => {
        b.addEventListener('click', () => removeCompare(b.getAttribute('data-rm')));
      });
    }
  }
  if(!root) return;
  if(compareIds.length < 2){
    root.innerHTML = '<div class="card"><p class="muted">Add at least two applications to compare. Search above, or open an app and use Compare.</p></div>';
    return;
  }
  root.innerHTML = '<p class="muted">Building comparison…</p>';
  let data;
  try{ data = await compareApps(compareIds); }
  catch(err){
    root.innerHTML = `<div class="unavailable"><h3>Could not compare</h3><p>${esc(err.message || err)}</p></div>`;
    return;
  }
  const apps = data.apps || [];
  const insights = (data.insights || []).map(i =>
    `<li><strong>${esc(i.metric)}.</strong> ${esc(i.detail)}</li>`).join('');
  root.innerHTML = `
    <div class="compare-cards">${apps.map(a => `
      <div class="card compare-card">
        <a href="#/app/${encodeURIComponent(a.app_id)}" class="app-name">${esc(a.app)}</a>
        <dl class="kv">
          <dt>Category</dt><dd>${esc(a.category)}</dd>
          <dt>Rating</dt><dd>${cell(a.rating, fmtRating)}</dd>
          <dt>Installs</dt><dd>${cell(a.installs, fmtCompact)}</dd>
          <dt>Reviews</dt><dd>${cell(a.reviews, fmtCompact)}</dd>
          <dt>Size</dt><dd>${cell(a.size_mb, fmtSize)}</dd>
          <dt>Price</dt><dd>${cell(a.price, fmtPrice)} · ${esc(a.type || '')}</dd>
          <dt>vs category</dt><dd>${cell(a.rating_vs_category, v => (v > 0 ? '+' : '') + Number(v).toFixed(2))}</dd>
        </dl>
        <button type="button" class="btn-ghost" data-rm="${esc(a.app_id)}">Remove</button>
      </div>`).join('')}</div>
    <div class="grid-2">
      <div class="card"><div id="chartCmpRating" class="plot" style="height:300px;"></div></div>
      <div class="card"><div id="chartCmpInstalls" class="plot" style="height:300px;"></div></div>
    </div>
    <div class="grid-2">
      <div class="card"><div id="chartCmpReviews" class="plot" style="height:300px;"></div></div>
      <div class="card"><div id="chartCmpRadar" class="plot" style="height:300px;"></div></div>
    </div>
    <div class="card">
      <h3 class="perf-h">Comparison insights</h3>
      <p class="tiny">Each line is a single metric. Do not read this as an overall ranking.</p>
      <ul class="limit-list">${insights}</ul>
    </div>`;
  root.querySelectorAll('button[data-rm]').forEach(b => {
    b.addEventListener('click', () => removeCompare(b.getAttribute('data-rm')));
  });
  drawCompareCharts(apps);
}

function drawCompareCharts(apps){
  if(typeof Plotly === 'undefined') return;
  const names = apps.map(a => a.app);
  const bar = (id, values, title, log) => {
    const node = el(id); if(!node) return;
    Plotly.newPlot(node, [{
      type: 'bar', x: names, y: values, marker: { color: '#a855f7' },
      hovertemplate: '%{x}: %{y}<extra></extra>',
    }], {
      paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
      font: { family: 'Inter, sans-serif', color: '#b1a8cf', size: 12 },
      margin: { t: 36, l: 48, r: 16, b: 80 },
      title: { text: title, font: { size: 13, color: '#d8b4fe' } },
      yaxis: { type: log ? 'log' : 'linear', gridcolor: 'rgba(168,85,247,0.08)' },
      xaxis: { tickangle: -25 },
    }, { displayModeBar: false, responsive: true });
  };
  bar('chartCmpRating', apps.map(a => a.rating), 'Rating (1–5)', false);
  bar('chartCmpInstalls', apps.map(a => a.installs), 'Reported installs (band floor)', true);
  bar('chartCmpReviews', apps.map(a => a.reviews), 'Review counts', true);

  const radar = el('chartCmpRadar');
  if(!radar) return;
  const maxInst = Math.max(...apps.map(a => a.installs || 0), 1);
  const maxRev = Math.max(...apps.map(a => a.reviews || 0), 1);
  const maxSize = Math.max(...apps.map(a => a.size_mb || 0), 1);
  const traces = apps.map((a, i) => ({
    type: 'scatterpolar',
    r: [
      isMissing(a.rating) ? 0 : a.rating / 5,
      isMissing(a.installs) ? 0 : Math.log1p(a.installs) / Math.log1p(maxInst),
      isMissing(a.reviews) ? 0 : Math.log1p(a.reviews) / Math.log1p(maxRev),
      isMissing(a.size_mb) ? 0 : 1 - (a.size_mb / maxSize),
      isMissing(a.price) ? 0 : (a.price === 0 ? 1 : Math.max(0, 1 - a.price / 20)),
    ],
    theta: ['Rating', 'Installs (log)', 'Reviews (log)', 'Smaller size', 'Lower price'],
    fill: 'toself',
    name: a.app,
    marker: { color: ['#a855f7','#2dd4ea','#f472b6','#fbbf62','#818cf8'][i % 5] },
  }));
  Plotly.newPlot(radar, traces, {
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Inter, sans-serif', color: '#b1a8cf', size: 11 },
    polar: { bgcolor: 'rgba(0,0,0,0)', radialaxis: { visible: true, range: [0, 1], gridcolor: 'rgba(168,85,247,0.15)' } },
    title: { text: 'Normalized profile (0–1 per axis)', font: { size: 13, color: '#d8b4fe' } },
    showlegend: true, legend: { orientation: 'h', y: -0.15 },
    margin: { t: 40, l: 40, r: 40, b: 60 },
  }, { displayModeBar: false, responsive: true });
}

/* ---------- watchlist / reports / category / market ---------- */

async function renderWatchlist(){
  const root = el('watchRoot');
  if(window.APEX_USER){
    try{
      const d = await fetch(apiUrl('/api/me/watchlist'), { credentials: 'same-origin' }).then(r => r.json());
      if(d.ids) saveWatchlist(d.ids);
    }catch(e){ /* fall back to local */ }
  }
  const ids = watchlistIds();
  const count = el('watchCount');
  if(count) count.textContent = String(ids.length);
  if(!root) return;
  if(!ids.length){
    root.innerHTML = '<p class="muted">Your watchlist is empty. Open any app and choose Add to Watchlist.</p>';
    return;
  }
  const rows = [];
  for(const id of ids){
    try{
      const hit = await getApp(id);
      rows.push(hit.app);
    }catch(e){
      rows.push({ app_id: id, app: id, missing: true });
    }
  }
  root.innerHTML = `<div class="table-wrap"><table class="app-table"><thead><tr>
    <th>Application</th><th>Category</th><th class="num">Rating</th><th class="num">Installs</th><th></th>
  </tr></thead><tbody>${rows.map(a => a.missing ? `
    <tr><td colspan="4" class="muted">Saved id ${esc(a.app_id)} is no longer in the catalog.</td>
    <td><button class="btn-ghost" data-rm="${esc(a.app_id)}">Remove</button></td></tr>` : `
    <tr data-id="${esc(a.app_id)}">
      <td><a href="#/app/${encodeURIComponent(a.app_id)}">${esc(a.app)}</a></td>
      <td>${esc(a.category)}</td>
      <td class="num">${cell(a.rating, fmtRating)}</td>
      <td class="num">${cell(a.installs, fmtCompact)}</td>
      <td><button class="btn-ghost" data-rm="${esc(a.app_id)}">Remove</button></td>
    </tr>`).join('')}</tbody></table></div>`;
  root.querySelectorAll('button[data-rm]').forEach(b => {
    b.addEventListener('click', () => { toggleWatch(b.getAttribute('data-rm')); renderWatchlist(); });
  });
}

async function renderReports(){
  const root = el('reportsRoot');
  if(!root) return;
  let report = {};
  try{
    report = await apiGet('data/cleaning_report.json');
  }catch(e){
    report = {};
  }
  const n = (typeof DF !== 'undefined') ? DF.length : 0;
  const cats = new Set((typeof DF !== 'undefined' ? DF : []).map(d => d.category)).size;
  root.innerHTML = `<div class="card">
    <h3 class="perf-h">Catalog snapshot</h3>
    <dl class="kv">
      <dt>Rows in view</dt><dd>${n.toLocaleString()}</dd>
      <dt>Source</dt><dd>${esc(typeof APP_SOURCE !== 'undefined' ? APP_SOURCE : report.source_file || 'unknown')}</dd>
      <dt>Sample?</dt><dd>${(typeof APP_IS_SAMPLE !== 'undefined' ? APP_IS_SAMPLE : report.is_sample) ? 'Yes — stratified sample' : 'Full cleaned export'}</dd>
      <dt>Categories</dt><dd>${cats}</dd>
      <dt>Raw rows</dt><dd>${cell(report.raw_rows, v => Number(v).toLocaleString())}</dd>
      <dt>Cleaned rows</dt><dd>${cell(report.cleaned_rows, v => Number(v).toLocaleString())}</dd>
      <dt>Missing ratings</dt><dd>${cell(report.missing_rating, v => Number(v).toLocaleString())}</dd>
      <dt>Missing size</dt><dd>${cell(report.missing_size_mb, v => Number(v).toLocaleString())}</dd>
    </dl>
    <p class="tiny">This page only restates measured pipeline outputs. It does not generate a new statistical report.</p>
  </div>`;
}

function plotLayout(extra){
  return Object.assign({
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: 'Inter, sans-serif', color: '#b1a8cf', size: 12 },
    margin: { t: 42, l: 56, r: 16, b: 72 },
    title: { font: { size: 13, color: '#d8b4fe' } },
    xaxis: { gridcolor: 'rgba(168,85,247,0.08)', tickfont: { color: '#8f86ac' } },
    yaxis: { gridcolor: 'rgba(168,85,247,0.08)', tickfont: { color: '#8f86ac' } },
  }, extra || {});
}
const PCFG = { displayModeBar: false, responsive: true };
function plotNew(id, traces, layout){
  const node = el(id);
  if(!node || typeof Plotly === 'undefined') return;
  Plotly.newPlot(node, traces, plotLayout(layout), PCFG);
}
function kpiHtml(items){
  return items.map(x => `<div class="kpi-card" style="--kpi-glow:${x.glow || 'var(--cyan)'}">
    <div class="kpi-label">${esc(x.label)}</div>
    <div class="kpi-value">${x.value}</div>
    <div class="kpi-note">${esc(x.note || '')}</div>
  </div>`).join('');
}
function appRowsHtml(apps, extra){
  if(!apps || !apps.length) return '<tr><td class="muted">None in this slice.</td></tr>';
  return apps.map(a => `<tr data-id="${esc(a.app_id || '')}">
    <td><a href="#/app/${encodeURIComponent(a.app_id || '')}">${esc(a.app)}</a></td>
    <td>${esc(a.category || '')}</td>
    <td class="num">${cell(a.rating, fmtRating)}</td>
    <td class="num">${cell(a.reviews, fmtCompact)}</td>
    <td class="num">${cell(a.installs, v => fmtCompact(v))}</td>
    ${extra ? extra(a) : ''}
  </tr>`).join('');
}

async function renderCategories(query){
  const name = query && query.get ? (query.get('name') || '') : '';
  const sel = el('catSelect');
  if(sel && name) sel.value = name;
  const body = el('categoryBody');
  if(body) body.innerHTML = '<tr><td colspan="7" class="muted">Loading category table…</td></tr>';
  let data;
  try{ data = await apiGet('api/categories'); }
  catch(err){
    if(body) body.innerHTML = `<tr><td colspan="7" class="muted">${esc(err.message || err)}</td></tr>`;
    return;
  }
  const rows = data.categories || [];
  const k = el('catOverviewKpis');
  if(k){
    const n = rows.reduce((s, r) => s + (r.n_apps || 0), 0);
    const rated = rows.filter(r => r.avg_rating != null);
    const mean = rated.length ? rated.reduce((s, r) => s + r.avg_rating * r.n_rated, 0) / Math.max(1, rated.reduce((s, r) => s + r.n_rated, 0)) : null;
    k.innerHTML = kpiHtml([
      { label: 'Categories', value: String(rows.length), note: 'in this catalog' },
      { label: 'Apps', value: n.toLocaleString(), note: 'cleaned listings' },
      { label: 'Mean rating (weighted)', value: mean == null ? '—' : mean.toFixed(2), note: 'rated apps only' },
      { label: 'Sample?', value: data.is_sample ? 'Yes' : 'No', note: data.source || '' },
    ]);
  }
  if(body){
    body.innerHTML = rows.map(r => `<tr data-cat="${esc(r.category)}">
      <td class="num">${r.rank_by_count || ''}</td>
      <td class="app-name">${esc(r.category)}</td>
      <td class="num">${(r.n_apps || 0).toLocaleString()}</td>
      <td class="num">${cell(r.avg_rating, fmtRating)}${r.rank_by_avg_rating ? ` <span class="tiny">#${r.rank_by_avg_rating}</span>` : ''}</td>
      <td class="num">${cell(r.sum_installs, fmtCompact)}</td>
      <td class="num">${cell(r.sum_reviews, fmtCompact)}</td>
      <td class="num">${(r.free_count || 0).toLocaleString()} / ${(r.paid_count || 0).toLocaleString()}</td>
    </tr>`).join('');
    body.querySelectorAll('tr[data-cat]').forEach(tr => {
      tr.addEventListener('click', () => go('#/categories?name=' + encodeURIComponent(tr.getAttribute('data-cat'))));
    });
  }
  const top = rows.slice(0, 18);
  plotNew('chartCatBar', [{
    type: 'bar', y: top.map(r => r.category).reverse(), x: top.map(r => r.n_apps).reverse(),
    orientation: 'h', marker: { color: '#7c3aed' },
  }], { title: { text: 'Listings per category (top 18)', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 } });
  const ratedRows = rows.filter(r => r.avg_rating != null).slice().sort((a, b) => a.avg_rating - b.avg_rating);
  plotNew('chartCatRating', [{
    type: 'bar', y: ratedRows.map(r => r.category), x: ratedRows.map(r => r.avg_rating),
    orientation: 'h', marker: { color: '#2dd4ea' },
  }], { title: { text: 'Average rating by category (unrated excluded)', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 }, xaxis: { range: [3.5, 5] } });
  plotNew('chartCatInstalls', [{
    type: 'bar', x: top.map(r => r.category), y: top.map(r => r.sum_installs),
    marker: { color: '#f472b6' },
  }], { title: { text: 'Σ reported install floors (band lower bounds)', font: { size: 13, color: '#d8b4fe' } }, yaxis: { type: 'log' }, xaxis: { tickangle: -40 } });
  plotNew('chartCatPaid', [{
    type: 'bar', x: top.map(r => r.category), y: top.map(r => r.free_count), name: 'Free', marker: { color: '#2dd4ea' },
  }, {
    type: 'bar', x: top.map(r => r.category), y: top.map(r => r.paid_count), name: 'Paid', marker: { color: '#a855f7' },
  }], { barmode: 'stack', title: { text: 'Free vs paid listings', font: { size: 13, color: '#d8b4fe' } }, xaxis: { tickangle: -40 } });

  const detail = el('catDetailRoot');
  if(!detail) return;
  if(!name){
    detail.innerHTML = '<div class="card"><p class="muted">Select a category to see leaders, rating mix and comparison with the full catalog.</p></div>';
    return;
  }
  detail.innerHTML = '<div class="card"><p class="muted">Loading category detail…</p></div>';
  try{
    const d = await apiGet('api/categories/detail?name=' + encodeURIComponent(name));
    const s = d.stats || {}, vs = d.vs_overall || {}, ov = d.overall || {};
    detail.innerHTML = `
      <h3 class="perf-h">Category detail — ${esc(d.category)}</h3>
      <div class="kpi-grid">
        ${kpiHtml([
          { label: 'Apps in category', value: (s.n_apps || 0).toLocaleString(), note: vs.apps_share != null ? ((vs.apps_share * 100).toFixed(1) + '% of catalog') : '' },
          { label: 'Mean rating', value: s.avg_rating == null ? '—' : fmtRating(s.avg_rating), note: vs.rating_delta == null ? '' : (vs.rating_delta >= 0 ? '+' : '') + vs.rating_delta + ' vs catalog ' + (ov.avg_rating ?? '—') },
          { label: 'Σ reported installs', value: cell(s.sum_installs, fmtCompact), note: 'band lower bounds' },
          { label: 'Paid share', value: s.paid_share == null ? '—' : (s.paid_share * 100).toFixed(1) + '%', note: (s.paid_count || 0) + ' paid / ' + (s.free_count || 0) + ' free' },
        ])}
      </div>
      <div class="grid-2">
        <div class="card"><div id="chartCatDetailHist" class="plot"></div></div>
        <div class="card"><div id="chartCatDetailTier" class="plot"></div></div>
      </div>
      <div class="grid-2">
        <div class="card table-card">
          <h4 class="perf-h5">Highest-rated (min ${d.top_rated_min_reviews} reviews)</h4>
          <div class="table-wrap"><table class="app-table"><thead><tr><th>App</th><th>Category</th><th class="num">Rating</th><th class="num">Reviews</th><th class="num">Installs</th></tr></thead>
          <tbody>${appRowsHtml(d.top_rated)}</tbody></table></div>
        </div>
        <div class="card table-card">
          <h4 class="perf-h5">Most reviewed</h4>
          <div class="table-wrap"><table class="app-table"><thead><tr><th>App</th><th>Category</th><th class="num">Rating</th><th class="num">Reviews</th><th class="num">Installs</th></tr></thead>
          <tbody>${appRowsHtml(d.most_reviewed)}</tbody></table></div>
        </div>
      </div>
      <p class="tiny">${(d.notes || []).join(' · ')}</p>`;
    const hist = d.rating_histogram || {};
    plotNew('chartCatDetailHist', [{ type: 'bar', x: hist.labels || [], y: hist.counts || [], marker: { color: '#a855f7' } }],
      { title: { text: 'Rating distribution in this category', font: { size: 13, color: '#d8b4fe' } } });
    const tiers = d.install_tiers || {};
    plotNew('chartCatDetailTier', [{ type: 'bar', x: Object.keys(tiers), y: Object.values(tiers), marker: { color: '#2dd4ea' } }],
      { title: { text: 'Reported install bands', font: { size: 13, color: '#d8b4fe' } } });
  }catch(err){
    detail.innerHTML = `<div class="unavailable"><h3>Category unavailable</h3><p>${esc(err.message || err)}</p></div>`;
  }
}

async function renderMarket(query){
  const qs = new URLSearchParams();
  const cat = query && query.get && query.get('category');
  const typ = query && query.get && query.get('type');
  const rmin = query && query.get && query.get('rating_min');
  if(el('mktCategory') && cat) el('mktCategory').value = cat;
  if(el('mktType') && typ) el('mktType').value = typ;
  if(el('mktRmin')) el('mktRmin').value = rmin || '';
  if(cat) qs.set('category', cat);
  if(typ) qs.set('type', typ);
  if(rmin) qs.set('rating_min', rmin);
  const note = el('marketNote');
  if(note) note.textContent = 'Loading market snapshot…';
  let d;
  try{ d = await apiGet('api/market' + (qs.toString() ? '?' + qs.toString() : '')); }
  catch(err){
    if(note) note.textContent = String(err.message || err);
    return;
  }
  if(note) note.textContent = (d.n_apps || 0).toLocaleString() + ' apps in this slice of ' + (d.unfiltered_n || d.n_apps || 0).toLocaleString() + ' catalog rows. ' + (d.notes || []).join(' ');
  const k = el('marketKpis');
  if(k) k.innerHTML = kpiHtml([
    { label: 'Applications', value: (d.n_apps || 0).toLocaleString(), note: d.n_categories + ' categories' },
    { label: 'Free share', value: d.free_share == null ? '—' : (d.free_share * 100).toFixed(1) + '%', note: (d.free_count || 0).toLocaleString() + ' free listings' },
    { label: 'Paid share', value: d.paid_share == null ? '—' : (d.paid_share * 100).toFixed(1) + '%', note: 'price tag, not revenue' },
    { label: 'Σ reported installs', value: cell(d.sum_installs, fmtCompact), note: 'sum of band floors' },
  ]);
  const dist = (d.category_distribution || []).slice(0, 16);
  plotNew('chartMarketCats', [{ type: 'bar', y: dist.map(r => r.category).reverse(), x: dist.map(r => r.n_apps).reverse(), orientation: 'h', marker: { color: '#7c3aed' } }],
    { title: { text: 'Category distribution', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 } });
  plotNew('chartMarketType', [{
    type: 'pie', labels: ['Free', 'Paid', 'Unknown'],
    values: [d.free_count || 0, d.paid_count || 0, d.unknown_type_count || 0],
    marker: { colors: ['#2dd4ea', '#a855f7', '#6c6390'] }, hole: 0.45,
  }], { title: { text: 'Free vs paid (price tag)', font: { size: 13, color: '#d8b4fe' } } });
  const tiers = d.install_tiers || {};
  plotNew('chartMarketTier', [{ type: 'bar', x: Object.keys(tiers), y: Object.values(tiers), marker: { color: '#2dd4ea' } }],
    { title: { text: 'Install-tier distribution (reported band floors)', font: { size: 13, color: '#d8b4fe' } } });

  const p = d.pricing || {};
  const pk = el('marketPriceKpis');
  if(pk) pk.innerHTML = kpiHtml([
    { label: 'Mean paid price', value: p.avg_paid_price == null ? '—' : '$' + Number(p.avg_paid_price).toFixed(2), note: (p.paid_count || 0) + ' paid apps' },
    { label: 'Median paid price', value: p.median_paid_price == null ? '—' : '$' + Number(p.median_paid_price).toFixed(2), note: 'among price > $0' },
    { label: 'Free mean rating', value: p.free_avg_rating == null ? '—' : fmtRating(p.free_avg_rating), note: 'unrated excluded' },
    { label: 'Paid mean rating', value: p.paid_avg_rating == null ? '—' : fmtRating(p.paid_avg_rating), note: p.ttest && p.ttest.delta_paid_minus_free != null ? ('delta ' + p.ttest.delta_paid_minus_free) : '' },
  ]);
  plotNew('chartMarketPrice', [{ type: 'bar', x: (p.price_histogram || {}).labels || [], y: (p.price_histogram || {}).counts || [], marker: { color: '#a855f7' } }],
    { title: { text: 'Paid price distribution (USD list price)', font: { size: 13, color: '#d8b4fe' } } });
  plotNew('chartMarketPriceRating', [{
    type: 'scatter', mode: 'lines+markers',
    x: (p.price_vs_rating || []).map(r => r.x), y: (p.price_vs_rating || []).map(r => r.y),
    marker: { color: '#fbbf62' },
  }], { title: { text: 'Mean rating vs listed price (binned paid apps)', font: { size: 13, color: '#d8b4fe' } }, xaxis: { title: 'Price ($)' }, yaxis: { title: 'Mean rating' } });

  const comp = d.competition || {};
  plotNew('chartMarketCrowd', [{ type: 'bar', y: (comp.most_crowded || []).map(r => r.category).reverse(), x: (comp.most_crowded || []).map(r => r.n_apps).reverse(), orientation: 'h', marker: { color: '#f472b6' } }],
    { title: { text: 'Most crowded categories', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 } });
  plotNew('chartMarketHiRate', [{ type: 'bar', y: (comp.highest_avg_rating || []).map(r => r.category).reverse(), x: (comp.highest_avg_rating || []).map(r => r.avg_rating).reverse(), orientation: 'h', marker: { color: '#34d399' } }],
    { title: { text: 'Highest mean ratings (n_rated ≥ 30)', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 } });
  const gapRule = el('marketGapRule');
  if(gapRule) gapRule.textContent = comp.high_installs_low_rating_rule || '';
  const gapBody = el('marketGapBody');
  if(gapBody){
    gapBody.innerHTML = '<tr><th>App</th><th>Category</th><th class="num">Rating</th><th class="num">Reviews</th><th class="num">Installs</th></tr>' + appRowsHtml(comp.high_installs_low_rating);
  }

  const rt = d.ratings || {};
  plotNew('chartMarketRatingHist', [{ type: 'bar', x: (rt.histogram || {}).labels || [], y: (rt.histogram || {}).counts || [], marker: { color: '#818cf8' } }],
    { title: { text: 'Overall rating distribution', font: { size: 13, color: '#d8b4fe' } } });
  const byc = (rt.by_category || []).slice().sort((a, b) => (a.avg_rating || 0) - (b.avg_rating || 0));
  plotNew('chartMarketRatingCat', [{ type: 'bar', y: byc.map(r => r.category), x: byc.map(r => r.avg_rating), orientation: 'h', marker: { color: '#2dd4ea' } }],
    { title: { text: 'Mean rating by category', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 } });
  plotNew('chartMarketRatingRev', [{
    type: 'scatter', mode: 'lines+markers',
    x: (rt.rating_vs_log_reviews || []).map(r => r.x), y: (rt.rating_vs_log_reviews || []).map(r => r.y),
    marker: { color: '#f472b6' },
  }], { title: { text: 'Mean rating vs log1p(reviews) — binned, association not causation', font: { size: 13, color: '#d8b4fe' } } });

  const sz = d.size || {};
  plotNew('chartMarketSize', [{ type: 'bar', x: (sz.histogram || {}).labels || [], y: (sz.histogram || {}).counts || [], marker: { color: '#38bdf8' } }],
    { title: { text: 'App size distribution (MB)', font: { size: 13, color: '#d8b4fe' } } });
  plotNew('chartMarketSizeRating', [{
    type: 'scatter', mode: 'lines+markers',
    x: (sz.size_vs_rating || []).map(r => r.x), y: (sz.size_vs_rating || []).map(r => r.y),
    marker: { color: '#a855f7' },
  }], { title: { text: 'Mean rating vs size (binned)', font: { size: 13, color: '#d8b4fe' } } });
  const szc = (sz.avg_by_category || []).slice().sort((a, b) => (a.avg_size_mb || 0) - (b.avg_size_mb || 0));
  plotNew('chartMarketSizeCat', [{ type: 'bar', y: szc.map(r => r.category), x: szc.map(r => r.avg_size_mb), orientation: 'h', marker: { color: '#fbbf62' } }],
    { title: { text: 'Average size (MB) by category', font: { size: 13, color: '#d8b4fe' } }, margin: { t: 42, l: 150, r: 16, b: 40 } });
}

function insightCards(items){
  if(!items || !items.length) return '<p class="muted">No findings in this section for the current catalog.</p>';
  return `<div class="insight-grid">${items.map(it => `
    <article class="insight-card">
      <h4>${esc(it.title || it.id)}</h4>
      <p>${esc(it.body || '')}</p>
    </article>`).join('')}</div>`;
}

function paintInsights(d){
  const stamp = el('insightsStamp');
  if(stamp) stamp.textContent = d.generated_at ? ('Last generated ' + d.generated_at.replace('T', ' ').slice(0, 19) + ' UTC') : 'Generated';
  const root = el('insightsRoot');
  if(!root) return;
  if(d.is_empty){
    root.innerHTML = '<div class="unavailable"><h3>Empty catalog</h3><p>No rows to analyse.</p></div>';
    return;
  }
  const oppApps = (d.opportunities || []).filter(o => o.apps);
  const oppCats = (d.opportunities || []).filter(o => o.categories);
  root.innerHTML = `
    <p class="tiny">${esc(d.engine || '')} · ${(d.notes || []).join(' · ')}</p>
    <h3 class="perf-h">A. Key insights</h3>
    ${insightCards(d.key_insights)}
    <h3 class="perf-h">B. Category intelligence</h3>
    ${insightCards(d.category_intelligence)}
    <h3 class="perf-h">C. App opportunities</h3>
    ${insightCards(d.opportunities)}
    ${oppApps.map(o => `<div class="card table-card"><h4 class="perf-h5">${esc(o.title)}</h4>
      <div class="table-wrap"><table class="app-table"><thead><tr><th>App</th><th>Category</th><th class="num">Rating</th><th class="num">Reviews</th><th class="num">Installs</th></tr></thead>
      <tbody>${appRowsHtml(o.apps)}</tbody></table></div></div>`).join('')}
    ${oppCats.map(o => `<div class="card"><p class="tiny">${esc(o.body)}</p><ul class="limit-list">${(o.categories || []).map(c => `<li>${esc(c.category)} — ${c.n_apps} apps, mean ${c.avg_rating}</li>`).join('')}</ul></div>`).join('')}
    <h3 class="perf-h">D. Statistical findings</h3>
    ${insightCards(d.statistical_findings)}
    ${(d.statistical_findings || []).filter(s => s.pairs).map(s => `<div class="card table-card"><table class="app-table"><thead><tr><th>Feature</th><th class="num">Pearson r</th><th class="num">n</th></tr></thead>
      <tbody>${s.pairs.map(p => `<tr><td>${esc(p.feature)}</td><td class="num">${p.r == null ? '—' : p.r}</td><td class="num">${p.n}</td></tr>`).join('')}</tbody></table></div>`).join('')}
    <h3 class="perf-h">E. Recommendations</h3>
    ${insightCards(d.recommendations)}
  `;
}

async function renderInsights(){
  const status = el('insightsStatus');
  if(lastInsights){ paintInsights(lastInsights); return; }
  if(status) status.innerHTML = '<p class="muted">Checking for a previous run…</p>';
  try{
    const d = await apiGet('api/insights');
    if(d.generated){ lastInsights = d; paintInsights(d); if(status) status.innerHTML = ''; }
    else if(status){
      status.innerHTML = '<div class="card"><p>No insights generated yet. Click <strong>Generate Insights</strong> to run the Pandas rule engine on the current catalog.</p></div>';
      el('insightsRoot').innerHTML = '';
    }
  }catch(err){
    if(status) status.innerHTML = `<div class="unavailable"><h3>Insights API unavailable</h3><p>${esc(err.message || err)}</p></div>`;
  }
}

async function generateInsights(){
  const btn = el('btnGenerateInsights');
  const status = el('insightsStatus');
  if(btn){ btn.disabled = true; btn.textContent = 'Generating…'; }
  if(status) status.innerHTML = '<p class="muted">Running catalog analysis on the server…</p>';
  try{
    let res;
    try{ res = await fetch('api/insights/generate', { method: 'POST' }); }
    catch(e){ res = await fetch(apiUrl('/api/insights/generate'), { method: 'POST' }); }
    if(!res.ok){
      let msg = 'HTTP ' + res.status;
      try{ const j = await res.json(); if(j.detail) msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail); }catch(e){}
      throw new Error(msg);
    }
    const d = await res.json();
    lastInsights = d;
    if(status) status.innerHTML = '';
    paintInsights(d);
  }catch(err){
    if(status) status.innerHTML = `<div class="unavailable"><h3>Generation failed</h3><p>${esc(err.message || err)}</p></div>`;
  }finally{
    if(btn){ btn.disabled = false; btn.textContent = 'Generate Insights'; }
  }
}

function histLoad(){
  try{ return JSON.parse(localStorage.getItem(HIST_KEY) || '[]'); }
  catch(e){ return []; }
}
window.apexRecordHistory = function(entry){
  try{
    const rows = histLoad();
    rows.unshift(Object.assign({ id: String(Date.now()) }, entry));
    localStorage.setItem(HIST_KEY, JSON.stringify(rows.slice(0, 80)));
  }catch(e){ /* quota / private mode */ }
};

async function renderHistory(){
  const root = el('histRoot');
  if(!root) return;
  let rows = histLoad();
  if(window.APEX_USER){
    try{
      const d = await fetch(apiUrl('/api/me/history'), { credentials: 'same-origin' }).then(r => r.json());
      if(d.rows && d.rows.length){
        rows = d.rows.map(r => ({
          id: String(r.id), at: r.created_at, type: r.pred_type, model: r.model_id,
          input: r.inputs, output: r.output, server: true,
        }));
      }
    }catch(e){ /* local copy */ }
  }
  if(!rows.length){
    root.innerHTML = '<div class="card"><p class="muted">No predictions stored yet. Run the Rating Predictor or Install Classifier.</p></div>';
    return;
  }
  root.innerHTML = `<div class="card table-card"><div class="table-wrap"><table class="app-table">
    <thead><tr><th>When (UTC)</th><th>Type</th><th>Model</th><th>Input</th><th>Output</th><th></th></tr></thead>
    <tbody>${rows.map(r => `<tr>
      <td class="tiny">${esc((r.at || '').replace('T',' ').slice(0,19))}</td>
      <td>${esc(r.type || '')}</td>
      <td>${esc(r.model || '')}</td>
      <td class="tiny">${esc(JSON.stringify(r.input || {}))}</td>
      <td class="tiny">${esc(JSON.stringify(r.output || {}))}</td>
      <td><button type="button" class="btn-ghost" data-hid="${esc(r.id)}">Delete</button></td>
    </tr>`).join('')}</tbody></table></div>
    <p class="tiny">Compare runs by reading outputs side by side. These are stored locally, not on the server.</p></div>`;
  root.querySelectorAll('button[data-hid]').forEach(b => {
    b.addEventListener('click', async () => {
      const hid = b.getAttribute('data-hid');
      const next = histLoad().filter(x => x.id !== hid);
      localStorage.setItem(HIST_KEY, JSON.stringify(next));
      if(window.APEX_USER && /^\d+$/.test(hid)){
        await fetch(apiUrl('/api/me/history/' + hid), { method: 'DELETE', credentials: 'same-origin' }).catch(() => {});
      }
      renderHistory();
    });
  });
}

async function renderAnomalies(query){
  const type = query && query.get ? (query.get('type') || '') : '';
  if(el('anomType') && type) el('anomType').value = type;
  const body = el('anomBody');
  if(body) body.innerHTML = '<tr><td colspan="6" class="muted">Loading anomalies…</td></tr>';
  const qs = new URLSearchParams();
  if(type) qs.set('type', type);
  qs.set('page', (query && query.get && query.get('page')) || '1');
  qs.set('page_size', '25');
  let d;
  try{ d = await apiGet('api/anomalies?' + qs.toString()); }
  catch(err){
    if(body) body.innerHTML = `<tr><td colspan="6">${esc(err.message || err)}</td></tr>`;
    return;
  }
  const count = el('anomCount');
  if(count) count.textContent = String(d.n_flagged || 0);
  const k = el('anomKpis');
  if(k){
    const tc = d.type_counts || {};
    k.innerHTML = kpiHtml([
      { label: 'Records analyzed', value: (d.total_analyzed || 0).toLocaleString(), note: 'cleaned catalog' },
      { label: 'Flagged (any rule)', value: (d.n_flagged || 0).toLocaleString(), note: 'union of detectors' },
      { label: 'Isolation Forest', value: String(tc.isolation_forest || 0), note: 'contamination 2%' },
      { label: 'This filter', value: (d.n_matching || 0).toLocaleString(), note: type || 'all types' },
    ]);
  }
  const note = el('anomNote');
  if(note) note.textContent = (d.disclaimer || []).join(' ');
  if(body){
    body.innerHTML = (d.anomalies || []).map(a => `<tr>
      <td><a href="#/app/${encodeURIComponent(a.app_id)}">${esc(a.app)}</a></td>
      <td>${esc(a.category)}</td>
      <td class="num">${cell(a.rating, fmtRating)}</td>
      <td class="num">${cell(a.installs, fmtCompact)}</td>
      <td class="num">${a.anomaly_score == null ? '—' : a.anomaly_score}</td>
      <td class="tiny">${(a.reasons || []).map(r => esc(r.label) + ': ' + esc(r.detail)).join(' · ')}</td>
    </tr>`).join('') || '<tr><td colspan="6" class="muted">No rows match this filter.</td></tr>';
  }
  const pager = el('anomPager');
  if(pager){
    const page = d.page || 1, pages = d.pages || 1;
    pager.innerHTML = `<span class="pager-meta">Page ${page} of ${pages}</span>
      <button type="button" class="page-btn" ${page<=1?'disabled':''} data-p="${page-1}">Prev</button>
      <button type="button" class="page-btn" ${page>=pages?'disabled':''} data-p="${page+1}">Next</button>`;
    pager.querySelectorAll('button[data-p]').forEach(b => {
      b.addEventListener('click', () => {
        if(b.disabled) return;
        const q = new URLSearchParams();
        if(type) q.set('type', type);
        q.set('page', b.getAttribute('data-p'));
        go('#/anomalies?' + q.toString());
      });
    });
  }
}

window.renderExplainability = async function(withPerm){
  const status = el('explainStatus');
  const copy = el('explainCopy');
  if(status) status.innerHTML = withPerm ? '<p class="muted">Computing permutation importance on a 280-row subsample…</p>' : '';
  let d;
  try{ d = await apiGet('api/explain/global' + (withPerm ? '?permutation=true' : '')); }
  catch(err){
    if(status) status.innerHTML = `<p class="pred-error">${esc(err.message || err)}</p>`;
    return;
  }
  if(status) status.innerHTML = '';
  const draw = (id, block, title) => {
    const grouped = (block && block.deployed_importances && block.deployed_importances.grouped) || [];
    const top = grouped.slice(0, 12).reverse();
    if(!top.length) return;
    plotNew(id, [{ type:'bar', x: top.map(r => r.importance), y: top.map(r => r.feature), orientation:'h', marker:{color:'#a855f7'} }],
      { title:{ text: title, font:{ size:13, color:'#d8b4fe' } }, margin:{ t:42, l:160, r:16, b:40 } });
  };
  draw('chartExplainM1', d.m1_rating, 'M1 deployed model — grouped impurity importance');
  draw('chartExplainM2', d.m2_tier_without_reviews, 'M2-B deployed model — grouped impurity importance');
  if(copy){
    const perm1 = d.m1_rating && d.m1_rating.permutation;
    const perm2 = d.m2_tier_without_reviews && d.m2_tier_without_reviews.permutation;
    copy.innerHTML = `<div class="card">
      <p class="tiny">${(d.notes || []).join(' ')} ${d.shap && d.shap.reason ? d.shap.reason : ''}</p>
      ${perm1 && perm1.available ? `<h5 class="perf-h5">M1 permutation (raw inputs, n=${perm1.n_rows})</h5>
        <ul class="limit-list">${perm1.features.map(f => `<li>${esc(f.feature)}: ${f.importance_mean} ± ${f.importance_std}</li>`).join('')}</ul>` : ''}
      ${perm2 && perm2.available ? `<h5 class="perf-h5">M2 permutation (raw inputs, n=${perm2.n_rows})</h5>
        <ul class="limit-list">${perm2.features.map(f => `<li>${esc(f.feature)}: ${f.importance_mean} ± ${f.importance_std}</li>`).join('')}</ul>` : ''}
    </div>`;
  }
};

/* ---------- boot ---------- */

window.onApexReady = function(){
  catalogReady = true;
  fillCategorySelects();
  ensureLocalIndex();
  onRoute();
};

if(document.readyState === 'loading'){
  document.addEventListener('DOMContentLoaded', initShell);
}else{
  initShell();
}
