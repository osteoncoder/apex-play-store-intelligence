/* Phase 4 workspace: auth chrome, reports, data, alerts, dashboard layout. */
(function () {
  const LAYOUT_KEY = 'apex.dashlayout.v1';
  const THEME_KEY = 'apex.theme.v1';
  const DEFAULT_LAYOUT = {
    widgets: ['kpis', 'quality', 'reach', 'trajectory', 'expansion', 'catviz', 'monetization', 'extras'],
    hidden: ['extras'],
    extra: ['recent_preds', 'anomaly_summary'],
    hidden_kpis: [],
  };
  const WIDGET_LABELS = {
    kpis: 'KPI cards',
    quality: 'Quality benchmark',
    reach: 'Feature correlation',
    trajectory: 'Last-updated month',
    expansion: 'Rating distribution',
    catviz: 'Category analysis',
    monetization: 'Pricing mix',
    extras: 'Workspace widgets',
  };
  const EXTRA_LABELS = {
    free_paid: 'Free vs paid counts',
    cat_dist: 'Category counts',
    top_rated: 'Top-rated apps',
    most_installed: 'Most installed apps',
    recent_preds: 'Recent predictions',
    latest_insights: 'Latest insights',
    anomaly_summary: 'Anomaly summary',
  };

  window.APEX_USER = null;
  window.APEX_DATASET = { label: 'APEX default', is_default: true };

  function $(id) { return document.getElementById(id); }
  function toast(msg, kind) {
    const host = $('toastHost');
    if (!host) return;
    const n = document.createElement('div');
    n.className = 'toast ' + (kind || 'ok');
    n.textContent = msg;
    host.appendChild(n);
    setTimeout(() => n.remove(), 4200);
  }
  window.apexToast = toast;

  function apiRoot() {
    return (window.APEX_API_BASE || '').replace(/\/$/, '');
  }
  async function api(path, opts) {
    const url = path.startsWith('http') ? path : apiRoot() + (path.startsWith('/') ? path : '/' + path);
    const o = Object.assign({ credentials: 'same-origin', headers: {} }, opts || {});
    if (o.body && typeof o.body === 'object' && !(o.body instanceof FormData)) {
      o.headers['Content-Type'] = 'application/json';
      o.body = JSON.stringify(o.body);
    }
    const busy = document.getElementById('globalBusy');
    if (busy) busy.hidden = false;
    try {
      const res = await fetch(url, o);
      if (res.status === 204) return {};
      const ct = res.headers.get('content-type') || '';
      const data = ct.includes('json') ? await res.json() : await res.blob();
      if (!res.ok) {
        let msg = 'HTTP ' + res.status;
        if (data && data.detail) {
          msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
        }
        throw new Error(msg);
      }
      return data;
    } finally {
      if (busy) busy.hidden = true;
    }
  }

  function applyTheme(theme) {
    document.documentElement.classList.toggle('theme-light', theme === 'light');
    try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* ignore */ }
  }

  function loadLayout() {
    try {
      return Object.assign({}, DEFAULT_LAYOUT, JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}'));
    } catch (e) { return Object.assign({}, DEFAULT_LAYOUT); }
  }
  function saveLayoutLocal(layout) {
    try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout)); } catch (e) { /* ignore */ }
  }

  function applyLayout(layout) {
    layout = Object.assign({}, DEFAULT_LAYOUT, layout || {});
    const view = $('overviewDock') || $('view-overview');
    if (!view) return;
    const nodes = {};
    view.querySelectorAll('[data-widget]').forEach(n => { nodes[n.getAttribute('data-widget')] = n; });
    const order = layout.widgets && layout.widgets.length ? layout.widgets : DEFAULT_LAYOUT.widgets;
    order.forEach(id => {
      if (nodes[id]) view.appendChild(nodes[id]);
    });
    Object.keys(nodes).forEach(id => {
      nodes[id].hidden = (layout.hidden || []).includes(id);
    });
    (layout.hidden_kpis || []).forEach(label => {
      view.querySelectorAll('.kpi-card').forEach(card => {
        const lab = card.querySelector('.kpi-label');
        if (lab && lab.textContent.replace(/\s+/g, ' ').includes(label)) card.style.display = 'none';
      });
    });
    renderExtras(layout.extra || []);
    requestAnimationFrame(() => {
      if (typeof Plotly === 'undefined') return;
      view.querySelectorAll('[id^="chart"]').forEach(node => {
        try { if (node.data) Plotly.Plots.resize(node); } catch (e) { /* skip */ }
      });
    });
  }

  function renderExtras(keys) {
    const root = $('extraWidgets');
    if (!root) return;
    if (!keys.length) {
      root.innerHTML = '<p class="muted">No extra widgets selected. Open Customize to add them.</p>';
      return;
    }
    const df = (typeof DF !== 'undefined' && DF) ? DF : [];
    const html = keys.map(k => {
      if (k === 'free_paid') {
        const free = df.filter(d => d.type === 'Free').length;
        const paid = df.filter(d => d.type === 'Paid').length;
        return card('Free vs paid', `${free.toLocaleString()} free · ${paid.toLocaleString()} paid`);
      }
      if (k === 'cat_dist') {
        const m = {};
        df.forEach(d => { m[d.category] = (m[d.category] || 0) + 1; });
        const top = Object.entries(m).sort((a, b) => b[1] - a[1]).slice(0, 6)
          .map(([c, n]) => `${esc(c)} (${n})`).join('<br>');
        return card('Category distribution', top || 'Unavailable');
      }
      if (k === 'top_rated') {
        const rows = df.filter(d => isFinite(d.rating) && d.reviews >= 50)
          .sort((a, b) => b.rating - a.rating).slice(0, 5);
        return card('Top-rated (≥50 reviews)', rows.map(r => `${esc(r.app)} · ${r.rating.toFixed(2)}`).join('<br>') || 'Unavailable');
      }
      if (k === 'most_installed') {
        const rows = df.filter(d => isFinite(d.installs)).sort((a, b) => b.installs - a.installs).slice(0, 5);
        return card('Most installed (band floors)', rows.map(r => `${esc(r.app)} · ${Number(r.installs).toLocaleString()}`).join('<br>') || 'Unavailable');
      }
      if (k === 'recent_preds') {
        let rows = [];
        try { rows = JSON.parse(localStorage.getItem('apex.predhistory.v1') || '[]'); } catch (e) { rows = []; }
        return card('Recent predictions', rows.slice(0, 5).map(r => `${esc(r.type)} · ${esc(JSON.stringify(r.output || {}))}`).join('<br>') || 'None yet');
      }
      if (k === 'latest_insights') {
        const items = (window.lastInsights && lastInsights.insights) || [];
        return card('Latest insights', items.slice(0, 3).map(i => esc(i.title || i.headline || '')).join('<br>') || 'Generate insights first');
      }
      if (k === 'anomaly_summary') {
        return `<article class="insight-card" data-extra="anomaly_summary"><h4>Anomaly summary</h4><p class="muted" id="extraAnom">Open Anomaly Detection or wait for catalog flags.</p></article>`;
      }
      return '';
    }).join('');
    root.innerHTML = html;
    api('/api/anomalies?page_size=1').then(d => {
      const el = $('extraAnom');
      if (el) el.textContent = `${d.n_flagged} flagged of ${d.total_analyzed} analyzed (not fraud).`;
    }).catch(() => {});
  }
  function card(title, body) {
    return `<article class="insight-card"><h4>${esc(title)}</h4><p>${body}</p></article>`;
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function paintChrome(state) {
    window.APEX_USER = state.user;
    window.APEX_DATASET = state.dataset || window.APEX_DATASET;
    const chip = $('datasetChip');
    if (chip && state.dataset) {
      chip.textContent = 'Dataset: ' + state.dataset.label + (state.dataset.is_default ? ' (default)' : ' (upload)');
    }
    const btn = $('accountBtn');
    if (btn) btn.textContent = state.user ? state.user.name : 'Sign in';
    const badge = $('alertBadge');
    if (badge) {
      badge.hidden = !(state.unread > 0);
      badge.textContent = state.unread > 99 ? '99+' : String(state.unread || 0);
    }
    if (state.user && state.user.theme) applyTheme(state.user.theme);
    if (state.layout) {
      saveLayoutLocal(state.layout);
      applyLayout(state.layout);
    }
    setAuthOpen(!state.user);
  }

  async function refreshWorkspace() {
    try {
      const state = await api('/api/workspace');
      paintChrome(state);
      return state;
    } catch (e) {
      return null;
    }
  }

  let authMode = 'login';
  function setAuthOpen(open) {
    const modal = $('authModal');
    if (!modal) return;
    modal.hidden = !open;
    document.body.classList.toggle('auth-locked', !!open);
    if (open) setAuthMode(authMode);
  }
  function setAuthMode(mode) {
    authMode = mode === 'register' ? 'register' : 'login';
    const register = authMode === 'register';
    const title = $('authTitle');
    const sub = $('authSubmit');
    const err = $('authErr');
    const nameRow = $('authNameRow');
    const confirmRow = $('authConfirmRow');
    const name = $('authName');
    const confirm = $('authConfirm');
    const password = $('authPassword');
    if (title) title.textContent = register ? 'Create your workspace' : 'Welcome back';
    if (sub) sub.textContent = register ? 'Register' : 'Log in';
    if (err) { err.hidden = true; err.textContent = ''; }
    if (nameRow) {
      nameRow.hidden = !register;
      nameRow.classList.toggle('is-hidden', !register);
    }
    if (confirmRow) {
      confirmRow.hidden = !register;
      confirmRow.classList.toggle('is-hidden', !register);
    }
    if (name) {
      name.required = register;
      name.disabled = !register;
    }
    if (confirm) {
      confirm.required = register;
      confirm.disabled = !register;
    }
    if (password) password.autocomplete = register ? 'new-password' : 'current-password';
    document.querySelectorAll('.auth-tab').forEach(btn => {
      btn.classList.toggle('is-on', btn.getAttribute('data-mode') === authMode);
    });
  }
  function openAuth(mode) {
    if (mode) setAuthMode(mode);
    setAuthOpen(true);
  }

  async function onAuthSubmit(ev) {
    ev.preventDefault();
    const err = $('authErr');
    const submit = $('authSubmit');
    if (err) { err.hidden = true; err.textContent = ''; }
    const fd = new FormData(ev.target);
    const body = Object.fromEntries(fd.entries());
    if (authMode === 'register' && body.password !== body.confirm_password) {
      if (err) { err.hidden = false; err.textContent = 'Passwords do not match'; }
      return;
    }
    if (submit) { submit.disabled = true; submit.textContent = authMode === 'login' ? 'Signing in…' : 'Creating account…'; }
    try {
      if (authMode === 'login') await api('/api/auth/login', { method: 'POST', body });
      else await api('/api/auth/register', { method: 'POST', body });
      setAuthOpen(false);
      toast(authMode === 'login' ? 'Signed in' : 'Account created');
      await refreshWorkspace();
      if (typeof renderWatchlist === 'function') renderWatchlist();
    } catch (e) {
      if (err) { err.hidden = false; err.textContent = e.message; }
      setAuthOpen(true);
    } finally {
      if (submit) {
        submit.disabled = false;
        submit.textContent = authMode === 'register' ? 'Register' : 'Log in';
      }
    }
  }

  async function toggleAlerts() {
    const panel = $('alertPanel');
    if (!panel) return;
    if (!panel.hidden) { panel.hidden = true; return; }
    if (!window.APEX_USER) { openAuth('login'); toast('Sign in to manage alerts'); return; }
    panel.hidden = false;
    panel.innerHTML = '<p class="muted">Loading…</p>';
    try {
      const [alerts, notes] = await Promise.all([api('/api/alerts'), api('/api/notifications')]);
      panel.innerHTML = `
        <div class="alert-head">
          <strong>Alert center</strong>
          <span class="tiny">Evaluated on this snapshot — not live Play Store monitoring.</span>
        </div>
        <form id="alertForm" class="stack-form compact">
          <input name="name" placeholder="Alert name" required>
          <select name="kind">
            <option value="rating_below">Rating below threshold</option>
            <option value="high_installs_low_rating">High installs, low rating</option>
            <option value="category_stat">Category statistic</option>
            <option value="new_anomaly">Anomaly flags</option>
          </select>
          <input name="threshold" type="number" step="0.1" value="3.5" placeholder="Threshold">
          <input name="category" placeholder="Category (for category rules)">
          <button class="btn-primary" type="submit">Create</button>
        </form>
        <button type="button" class="btn-ghost" id="evalAlerts">Run rules on current dataset</button>
        <h4 class="perf-h5">Rules</h4>
        <ul class="plain-list">${(alerts.alerts || []).map(a => `
          <li>${esc(a.name)} · ${esc(a.rule.kind)}
            <button data-del="${a.id}" class="btn-ghost">Delete</button>
            <button data-tog="${a.id}" data-on="${a.enabled ? 0 : 1}" class="btn-ghost">${a.enabled ? 'Disable' : 'Enable'}</button>
          </li>`).join('') || '<li class="muted">No rules yet.</li>'}</ul>
        <h4 class="perf-h5">Triggered</h4>
        <ul class="plain-list">${(notes.notifications || []).map(n => `
          <li class="${n.read ? '' : 'unread'}">${esc(n.title)}<div class="tiny">${esc(n.body)}</div>
            ${n.read ? '' : `<button class="btn-ghost" data-read="${n.id}">Mark read</button>`}
          </li>`).join('') || '<li class="muted">No notifications.</li>'}</ul>`;
      panel.querySelector('#alertForm').addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const kind = fd.get('kind');
        const rule = { kind, threshold: Number(fd.get('threshold')), category: fd.get('category') };
        if (kind === 'high_installs_low_rating') { rule.installs_min = 1000000; rule.rating_max = Number(fd.get('threshold')) || 3.5; }
        if (kind === 'category_stat') { rule.metric = 'n_apps'; rule.op = 'gt'; rule.value = Number(fd.get('threshold')) || 0; }
        try {
          await api('/api/alerts', { method: 'POST', body: { name: fd.get('name'), enabled: true, rule } });
          toast('Alert saved');
          panel.hidden = true;
          toggleAlerts();
        } catch (err) { toast(err.message, 'err'); }
      });
      panel.querySelector('#evalAlerts').addEventListener('click', async () => {
        try {
          const r = await api('/api/alerts/evaluate', { method: 'POST' });
          toast(`Evaluated snapshot · ${r.evaluated} new notices`);
          await refreshWorkspace();
          panel.hidden = true; toggleAlerts();
        } catch (err) { toast(err.message, 'err'); }
      });
      panel.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', async () => {
        await api('/api/alerts/' + b.getAttribute('data-del'), { method: 'DELETE' });
        panel.hidden = true; toggleAlerts();
      }));
      panel.querySelectorAll('[data-tog]').forEach(b => b.addEventListener('click', async () => {
        const id = b.getAttribute('data-tog');
        const row = (alerts.alerts || []).find(a => String(a.id) === id);
        if (!row) return;
        await api('/api/alerts/' + id, { method: 'PATCH', body: { name: row.name, rule: row.rule, enabled: b.getAttribute('data-on') === '1' } });
        panel.hidden = true; toggleAlerts();
      }));
      panel.querySelectorAll('[data-read]').forEach(b => b.addEventListener('click', async () => {
        await api('/api/notifications/' + b.getAttribute('data-read') + '/read', { method: 'POST' });
        await refreshWorkspace();
        panel.hidden = true; toggleAlerts();
      }));
    } catch (e) {
      panel.innerHTML = `<p class="form-error">${esc(e.message)}</p>`;
    }
  }

  function customizeUI() {
    const panel = $('customizePanel');
    if (!panel) return;
    panel.hidden = !panel.hidden;
    if (panel.hidden) return;
    const layout = loadLayout();
    panel.innerHTML = `<h3 class="perf-h">Dashboard layout</h3>
      <p class="tiny">Order is top to bottom. Layout is saved in this browser and, when signed in, to your account.</p>
      <div class="chip-row">${DEFAULT_LAYOUT.widgets.map(id => `
        <label class="app-chip"><input type="checkbox" data-w="${id}" ${layout.hidden.includes(id) ? '' : 'checked'}> ${WIDGET_LABELS[id]}</label>`).join('')}
      </div>
      <p class="tiny" style="margin-top:12px">Extra widgets</p>
      <div class="chip-row">${Object.keys(EXTRA_LABELS).map(id => `
        <label class="app-chip"><input type="checkbox" data-x="${id}" ${(layout.extra || []).includes(id) ? 'checked' : ''}> ${EXTRA_LABELS[id]}</label>`).join('')}
      </div>
      <div class="btn-row" style="margin-top:14px">
        <button type="button" class="btn-primary" id="saveLayout">Save layout</button>
      </div>`;
    $('saveLayout').addEventListener('click', async () => {
      const hidden = [...panel.querySelectorAll('[data-w]')].filter(i => !i.checked).map(i => i.getAttribute('data-w'));
      const extra = [...panel.querySelectorAll('[data-x]')].filter(i => i.checked).map(i => i.getAttribute('data-x'));
      if (!hidden.includes('extras') && extra.length) hidden.splice(hidden.indexOf('extras'), 1);
      const next = { widgets: DEFAULT_LAYOUT.widgets, hidden, extra, hidden_kpis: layout.hidden_kpis || [] };
      if (extra.length && next.hidden.includes('extras')) next.hidden = next.hidden.filter(x => x !== 'extras');
      if (!extra.length && !next.hidden.includes('extras')) next.hidden.push('extras');
      saveLayoutLocal(next);
      applyLayout(next);
      if (window.APEX_USER) {
        try { await api('/api/me/dashboard', { method: 'PUT', body: next }); } catch (e) { /* guest ok */ }
      }
      toast('Layout saved');
      panel.hidden = true;
    });
  }

  window.renderReports = async function renderReports() {
    const root = $('reportsRoot');
    if (!root) return;
    let cats = [];
    try {
      const c = await api('/api/categories');
      cats = (c.categories || []).map(r => r.category);
    } catch (e) { cats = []; }
    const today = new Date().toISOString().slice(0, 10);
    root.innerHTML = `<div class="card">
      <form id="reportForm" class="explorer-form">
        <label>Report type
          <select name="report_type">
            <option value="overall">Overall analytics</option>
            <option value="category">Category-specific</option>
            <option value="app">Individual application</option>
            <option value="comparison">App comparison</option>
            <option value="ml_performance">ML model performance</option>
            <option value="anomalies">Anomaly detection</option>
          </select>
        </label>
        <label>Title<input name="title" placeholder="Optional title"></label>
        <label>Report date<input name="generated_on" type="date" value="${today}"></label>
        <label>Category
          <select name="category"><option value="">All / not used</option>${cats.map(c => `<option>${esc(c)}</option>`).join('')}</select>
        </label>
        <label>App id<input name="app_id" placeholder="From App Explorer"></label>
        <label>Compare ids<input name="app_ids" placeholder="id1,id2"></label>
        <label class="span-2">Description<textarea name="description" rows="2" placeholder="Optional notes"></textarea></label>
        <fieldset class="span-2"><legend>KPIs</legend>
          <label><input type="checkbox" name="kpi" value="n_apps" checked> Apps</label>
          <label><input type="checkbox" name="kpi" value="avg_rating" checked> Average rating</label>
          <label><input type="checkbox" name="kpi" value="sum_installs" checked> Install floors</label>
          <label><input type="checkbox" name="kpi" value="sum_reviews" checked> Reviews</label>
          <label><input type="checkbox" name="kpi" value="n_free" checked> Free</label>
          <label><input type="checkbox" name="kpi" value="n_paid" checked> Paid</label>
        </fieldset>
        <fieldset class="span-2"><legend>Charts / tables</legend>
          <label><input type="checkbox" name="chart" value="category_counts" checked> Categories</label>
          <label><input type="checkbox" name="chart" value="rating_hist" checked> Ratings</label>
          <label><input type="checkbox" name="chart" value="type_mix" checked> Free vs paid</label>
          <label><input type="checkbox" name="chart" value="top_rated" checked> Top rated</label>
          <label><input type="checkbox" name="chart" value="top_installed" checked> Most installed</label>
        </fieldset>
        <div class="span-2 btn-row">
          <button type="submit" class="btn-primary" id="previewBtn">Preview</button>
        </div>
      </form>
      <p class="tiny" id="reportStatus"></p>
    </div>
    <div id="reportPreview"></div>`;
    $('reportForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const status = $('reportStatus');
      const btn = $('previewBtn');
      const spec = specFromForm(e.target);
      status.textContent = 'Building preview from the active catalog…';
      btn.disabled = true;
      try {
        const out = await api('/api/reports/preview', { method: 'POST', body: spec });
        status.textContent = 'Preview ready.';
        paintPreview(out.report, spec);
        toast('Report preview ready');
      } catch (err) {
        status.textContent = '';
        toast(err.message, 'err');
      } finally { btn.disabled = false; }
    });
  };

  function specFromForm(form) {
    const fd = new FormData(form);
    const kpis = fd.getAll('kpi');
    const charts = fd.getAll('chart');
    const ids = String(fd.get('app_ids') || '').split(',').map(s => s.trim()).filter(Boolean);
    const cat = fd.get('category');
    return {
      report_type: fd.get('report_type'),
      title: fd.get('title'),
      description: fd.get('description'),
      generated_on: fd.get('generated_on'),
      categories: cat ? [cat] : [],
      kpis, charts,
      app_id: fd.get('app_id') || null,
      app_ids: ids,
    };
  }

  function paintPreview(report, spec) {
    const root = $('reportPreview');
    const kpis = Object.entries(report.kpis || {}).map(([k, v]) =>
      `<div class="kpi-card"><div class="kpi-label">${esc(report.kpi_labels[k] || k)}</div><div class="kpi-value">${esc(v)}</div></div>`).join('');
    root.innerHTML = `<div class="card">
      <div class="eyebrow">Preview</div>
      <h3>${esc(report.title)}</h3>
      <p class="tiny">${esc(report.brand)} · ${esc(report.generated_on)} · ${esc(report.dataset.source || '')}</p>
      <div class="kpi-grid">${kpis}</div>
      <ul>${(report.findings || []).map(f => `<li>${esc(f)}</li>`).join('')}</ul>
      <p class="tiny">${(report.limitations || []).map(esc).join(' · ')}</p>
      <div class="btn-row">
        <button class="btn-primary" data-dl="pdf">Download PDF</button>
        <button class="btn-ghost" data-dl="xlsx">Excel</button>
        <button class="btn-ghost" data-dl="csv">CSV</button>
      </div>
    </div>`;
    root.querySelectorAll('[data-dl]').forEach(b => b.addEventListener('click', () => downloadReport(spec, b.getAttribute('data-dl'))));
  }

  async function downloadReport(spec, fmt) {
    try {
      const res = await fetch(apiRoot() + '/api/reports/download?fmt=' + encodeURIComponent(fmt), {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(spec),
      });
      if (!res.ok) {
        const j = await res.json().catch(() => ({}));
        throw new Error(j.detail || ('HTTP ' + res.status));
      }
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'apex-report.' + (fmt === 'xlsx' ? 'xlsx' : fmt);
      a.click();
      toast('Download started');
    } catch (e) { toast(e.message, 'err'); }
  }

  window.renderDataCenter = async function renderDataCenter() {
    const root = $('dataRoot');
    if (!root) return;
    if (!window.APEX_USER) {
      root.innerHTML = '<div class="card"><p>Sign in to upload a personal CSV. The APEX default catalog remains available without an account.</p><button class="btn-primary" id="dataSign">Sign in</button></div>';
      $('dataSign').addEventListener('click', () => openAuth('login'));
      return;
    }
    let list = { datasets: [], selected_dataset_id: null };
    try { list = await api('/api/datasets'); } catch (e) { /* ignore */ }
    root.innerHTML = `
      <div class="card dropzone" id="dropzone">
        <p><strong>Drop a CSV</strong> or <label class="linkish">choose a file<input type="file" id="csvFile" accept=".csv" hidden></label></p>
        <p class="tiny">Max 12 MB. Required columns: app name and category (aliases accepted). The original APEX dataset is never overwritten.</p>
      </div>
      <div id="uploadPreview"></div>
      <div class="card table-card" style="margin-top:16px">
        <h3 class="perf-h">Uploaded datasets</h3>
        <p class="tiny">Active: ${esc((window.APEX_DATASET && APEX_DATASET.label) || 'APEX default')}</p>
        <div class="table-wrap"><table class="app-table"><thead><tr>
          <th>File</th><th>Uploaded</th><th class="num">Rows</th><th>Status</th><th></th>
        </tr></thead><tbody>
          <tr><td>APEX default catalog</td><td>—</td><td class="num">${(typeof DF !== 'undefined' && window.APEX_DATASET && APEX_DATASET.is_default) ? DF.length.toLocaleString() : '—'}</td><td>default</td>
            <td><button class="btn-ghost" id="useDefault">Use default</button></td></tr>
          ${(list.datasets || []).map(d => `<tr>
            <td>${esc(d.filename)}</td><td class="tiny">${esc(d.uploaded_at)}</td>
            <td class="num">${d.n_cleaned || d.n_raw || '—'}</td><td>${esc(d.status)}</td>
            <td>
              ${d.status === 'uploaded' ? `<button class="btn-ghost" data-proc="${d.id}">Clean</button>` : ''}
              ${d.status === 'ready' ? `<button class="btn-ghost" data-act="${d.id}">Use for analysis</button>
                <a class="btn-ghost" href="/api/datasets/${d.id}/cleaned">Download cleaned</a>` : ''}
              <button class="btn-ghost" data-rm="${d.id}">Remove</button>
            </td></tr>`).join('')}
        </tbody></table></div>
      </div>`;
    const zone = $('dropzone');
    const file = $('csvFile');
    zone.addEventListener('dragover', e => { e.preventDefault(); zone.classList.add('hot'); });
    zone.addEventListener('dragleave', () => zone.classList.remove('hot'));
    zone.addEventListener('drop', e => { e.preventDefault(); zone.classList.remove('hot'); if (e.dataTransfer.files[0]) uploadCsv(e.dataTransfer.files[0]); });
    file.addEventListener('change', () => { if (file.files[0]) uploadCsv(file.files[0]); });
    $('useDefault').addEventListener('click', async () => {
      await api('/api/datasets/0/activate', { method: 'POST' });
      toast('APEX default catalog selected');
      await refreshWorkspace();
      renderDataCenter();
    });
    root.querySelectorAll('[data-proc]').forEach(b => b.addEventListener('click', async () => {
      try {
        toast('Cleaning with the APEX pipeline…');
        await api('/api/datasets/' + b.getAttribute('data-proc') + '/process', { method: 'POST' });
        toast('Cleaned copy ready — original upload kept');
        renderDataCenter();
      } catch (e) { toast(e.message, 'err'); }
    }));
    root.querySelectorAll('[data-act]').forEach(b => b.addEventListener('click', async () => {
      await api('/api/datasets/' + b.getAttribute('data-act') + '/activate', { method: 'POST' });
      toast('Upload selected for analysis. ML models still use the APEX training set.');
      await refreshWorkspace();
      renderDataCenter();
    }));
    root.querySelectorAll('[data-rm]').forEach(b => b.addEventListener('click', async () => {
      if (!confirm('Remove this upload from your workspace?')) return;
      await api('/api/datasets/' + b.getAttribute('data-rm'), { method: 'DELETE' });
      toast('Removed');
      await refreshWorkspace();
      renderDataCenter();
    }));
  };

  async function uploadCsv(file) {
    if (file.size > 12 * 1024 * 1024) { toast('File exceeds 12 MB', 'err'); return; }
    const fd = new FormData();
    fd.append('file', file);
    try {
      const out = await api('/api/datasets/upload', { method: 'POST', body: fd });
      const v = out.validation || {};
      $('uploadPreview').innerHTML = `<div class="card">
        <h3 class="perf-h">Preview · ${esc(out.dataset.filename)}</h3>
        <p>${v.n_raw} rows · ${v.columns.length} columns · missing cells ${v.missing_cells} · duplicate rows ${v.duplicate_rows}</p>
        ${(v.errors || []).map(e => `<p class="form-error">${esc(e)}</p>`).join('')}
        ${(v.warnings || []).map(e => `<p class="tiny">${esc(e)}</p>`).join('')}
        <p class="tiny">Columns: ${v.columns.map(esc).join(', ')}</p>
        <div class="table-wrap"><table class="app-table"><thead><tr>${(v.columns || []).map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
        <tbody>${(v.preview || []).slice(0, 12).map(row => `<tr>${v.columns.map(c => `<td class="tiny">${esc(row[c])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>
      </div>`;
      toast(v.ok ? 'Upload stored. Clean it before selecting for analysis.' : 'Upload stored with validation errors.');
      renderDataCenter();
    } catch (e) { toast(e.message, 'err'); }
  }

  window.renderSettings = async function renderSettings() {
    const root = $('settingsRoot');
    if (!root) return;
    const theme = document.documentElement.classList.contains('theme-light') ? 'light' : 'dark';
    const u = window.APEX_USER;
    root.innerHTML = `<div class="card stack-form">
      ${u ? `<p>Signed in as <strong>${esc(u.name)}</strong> · ${esc(u.email)} · created ${esc(u.created_at)}</p>
        <label>Display name<input id="setName" value="${esc(u.name)}"></label>
        <label>Theme
          <select id="setTheme"><option value="dark" ${theme === 'dark' ? 'selected' : ''}>Dark (default)</option>
          <option value="light" ${theme === 'light' ? 'selected' : ''}>Light</option></select>
        </label>
        <label>Default export
          <select id="setExport"><option value="pdf">PDF</option><option value="xlsx">Excel</option><option value="csv">CSV</option></select>
        </label>
        <label>Snapshot notifications
          <select id="setNotif"><option value="on">On</option><option value="off">Off</option></select>
        </label>
        <p class="tiny">Notifications fire when you run alert rules or activate a dataset. They are not a live Play Store feed.</p>
        <button class="btn-primary" id="saveSettings">Save preferences</button>
        <hr>
        <h4>Change password</h4>
        <label>Current<input id="pwOld" type="password"></label>
        <label>New<input id="pwNew" type="password" minlength="8"></label>
        <button class="btn-ghost" id="savePw">Update password</button>
        <button class="btn-ghost" id="signOut">Sign out</button>` :
        `<p>Guest session. Layout and history stay in this browser until you sign in.</p>
         <label>Theme<select id="setTheme"><option value="dark">Dark (default)</option><option value="light">Light</option></select></label>
         <button class="btn-primary" id="guestTheme">Apply theme</button>
         <button class="btn-ghost" id="openAuthFromSettings">Sign in</button>`}
    </div>`;
    if (u) {
      $('setExport').value = u.export_pref || 'pdf';
      $('setNotif').value = u.notif_pref || 'on';
      $('saveSettings').onclick = async () => {
        const themeV = $('setTheme').value;
        applyTheme(themeV);
        await api('/api/auth/profile', { method: 'PATCH', body: {
          name: $('setName').value, theme: themeV,
          export_pref: $('setExport').value, notif_pref: $('setNotif').value,
        }});
        toast('Preferences saved');
        refreshWorkspace();
      };
      $('savePw').onclick = async () => {
        try {
          await api('/api/auth/password', { method: 'POST', body: { current_password: $('pwOld').value, new_password: $('pwNew').value } });
          toast('Password updated');
        } catch (e) { toast(e.message, 'err'); }
      };
      $('signOut').onclick = async () => {
        await api('/api/auth/logout', { method: 'POST' });
        window.APEX_USER = null;
        toast('Signed out');
        await refreshWorkspace();
        setAuthOpen(true);
        renderSettings();
      };
    } else {
      $('guestTheme').onclick = () => { applyTheme($('setTheme').value); toast('Theme applied on this device'); };
      $('openAuthFromSettings').onclick = () => openAuth('login');
    }
  };

  const origHist = window.apexRecordHistory;
  window.apexRecordHistory = function (entry) {
    if (typeof origHist === 'function') origHist(entry);
    if (window.APEX_USER) {
      api('/api/me/history', { method: 'POST', body: {
        pred_type: entry.type, model_id: entry.model, inputs: entry.input || {}, output: entry.output || {},
      }}).catch(() => {});
    }
  };

  function bind() {
    try { applyTheme(localStorage.getItem(THEME_KEY) || 'dark'); } catch (e) { /* ignore */ }
    applyLayout(loadLayout());
    const acc = $('accountBtn');
    if (acc) acc.addEventListener('click', async () => {
      if (window.APEX_USER) { location.hash = '#/settings'; return; }
      openAuth('login');
    });
    const bell = $('alertBell');
    if (bell) bell.addEventListener('click', toggleAlerts);
    const cd = $('customizeDash');
    if (cd) cd.addEventListener('click', customizeUI);
    const rd = $('restoreDash');
    if (rd) rd.addEventListener('click', async () => {
      saveLayoutLocal(DEFAULT_LAYOUT);
      applyLayout(DEFAULT_LAYOUT);
      if (window.APEX_USER) await api('/api/me/dashboard', { method: 'PUT', body: DEFAULT_LAYOUT }).catch(() => {});
      toast('Default overview restored');
    });
    const form = $('authForm');
    if (form) form.addEventListener('submit', onAuthSubmit);
    document.querySelectorAll('.auth-tab').forEach(btn => {
      btn.addEventListener('click', () => setAuthMode(btn.getAttribute('data-mode')));
    });
    document.body.classList.add('auth-locked');
    setAuthMode('login');
    refreshWorkspace();
  }

  window.onApexReady = function () {
    applyLayout(loadLayout());
    refreshWorkspace();
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind);
  else bind();
})();
