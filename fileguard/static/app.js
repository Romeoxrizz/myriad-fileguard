'use strict';

(() => {
  const token = document.body.dataset.token || '';
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = {
    bootstrap: null,
    settings: null,
    roots: [],
    activeTab: 'scan',
    scanId: null,
    scanResult: null,
    scanProgress: null,
    pollTimer: null,
    browsePath: null,
    browseParent: null,
    selectedDup: new Set(),
    selectedLarge: new Set(),
    selectedFiles: new Set(),
    filesOffset: 0,
    filesTotal: 0,
    filesDebounce: null,
    filesCache: new Map(),
    deleteContext: null,
    detailPath: null,
  };

  const icon = {
    folder: '<svg class="folder-icon" width="15" height="15" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H10l2 2h7.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
    file: '<svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3.8A1.8 1.8 0 0 1 7.8 2h6.7L20 7.5v12.7a1.8 1.8 0 0 1-1.8 1.8H7.8A1.8 1.8 0 0 1 6 20.2z" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M14 2v6h6" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>',
  };
  const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch]);
  const formatBytes = (value) => {
    let num = Number(value || 0);
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    for (let i = 0; i < units.length; i++) {
      if (Math.abs(num) < 1024 || i === units.length - 1) return i ? `${num.toFixed(1)} ${units[i]}` : `${Math.round(num)} B`;
      num /= 1024;
    }
    return '0 B';
  };
  const formatDate = (iso) => {
    if (!iso) return '—';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '—' : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(d);
  };
  const shortenPath = (path, max = 52) => {
    const s = String(path || '');
    return s.length > max ? `…${s.slice(-(max - 1))}` : s;
  };

  async function api(path, options = {}) {
    const headers = { 'X-FileGuard-Token': token, ...(options.headers || {}) };
    if (options.body && typeof options.body !== 'string') {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(options.body);
    }
    const response = await fetch(path, { ...options, headers, cache: 'no-store' });
    const type = response.headers.get('content-type') || '';
    if (type.includes('application/json')) {
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || `Request failed (${response.status})`);
      return payload;
    }
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return response;
  }

  function toast(message, type = 'success', duration = 3600) {
    const node = document.createElement('div');
    node.className = `toast ${type === 'error' ? 'error' : type === 'warn' ? 'warn' : ''}`;
    node.textContent = message;
    $('#toasts').append(node);
    window.setTimeout(() => node.remove(), duration);
  }

  function showModal(id) {
    const modal = document.getElementById(id);
    if (!modal) return;
    modal.hidden = false;
    const focusable = $('button:not([disabled]), input:not([disabled]), select:not([disabled])', modal);
    focusable?.focus();
  }
  function closeModal(id) {
    const modal = document.getElementById(id);
    if (modal) modal.hidden = true;
  }
  function closeAllModals() { $$('.modal-backdrop').forEach((m) => { m.hidden = true; }); }

  function switchTab(name) {
    if (!document.getElementById(`panel-${name}`)) return;
    state.activeTab = name;
    $$('.tab').forEach((tab) => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
    });
    $$('.panel').forEach((panel) => panel.classList.toggle('is-active', panel.id === `panel-${name}`));
    if (name === 'quarantine') loadQuarantine().catch((error) => toast(error.message, 'error'));
    if (name === 'storage' && state.scanResult) loadFilesPage().catch((error) => toast(error.message, 'error'));
  }

  function setTheme(theme) {
    const selected = theme === 'system' ? (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark') : theme;
    document.documentElement.dataset.theme = selected;
  }

  function renderRoots() {
    const list = $('#rootChips');
    list.replaceChildren();
    $('#rootsEmpty').hidden = state.roots.length > 0;
    for (const root of state.roots) {
      const li = document.createElement('li');
      li.className = 'root-chip';
      li.innerHTML = `${icon.folder}<span class="path" title="${escapeHtml(root)}">${escapeHtml(root)}</span><button type="button" class="remove-root" aria-label="Remove ${escapeHtml(root)}">×</button>`;
      $('.remove-root', li).addEventListener('click', () => {
        state.roots = state.roots.filter((item) => item !== root);
        renderRoots();
      });
      list.append(li);
    }
  }

  function addRoot(path) {
    const cleaned = String(path || '').trim().replace(/[\\/]+$/, (match) => match.length > 1 ? match[0] : match);
    if (!cleaned) return;
    $('#folderError').hidden = true;
    if (state.roots.some((root) => root.toLowerCase() === cleaned.toLowerCase())) {
      toast('That folder is already selected.', 'warn');
      return;
    }
    if (state.roots.length >= 20) {
      toast('You can scan up to 20 folders at a time.', 'error');
      return;
    }
    state.roots.push(cleaned);
    renderRoots();
    $('#folderInput').value = '';
  }

  function renderQuickAdd() {
    const suggestions = state.bootstrap?.suggestions || [];
    const wrap = $('#suggestions');
    const row = $('#suggestionRow');
    row.replaceChildren();
    wrap.hidden = suggestions.length === 0;
    for (const item of suggestions) {
      const button = document.createElement('button');
      button.className = 'suggestion-chip';
      button.type = 'button';
      button.title = item.path;
      button.textContent = item.label;
      button.addEventListener('click', () => addRoot(item.path));
      row.append(button);
    }
    const recent = state.settings?.recent_roots || [];
    $('#recentWrap').hidden = recent.length === 0;
    const recentRow = $('#recentRow');
    recentRow.replaceChildren();
    recent.forEach((path) => {
      const button = document.createElement('button');
      button.className = 'suggestion-chip';
      button.type = 'button';
      button.title = path;
      button.textContent = shortenPath(path, 38);
      button.addEventListener('click', () => addRoot(path));
      recentRow.append(button);
    });
  }

  function applySettingsToForm(settings) {
    state.settings = settings;
    $('#thresholdInput').value = settings.large_threshold_mb ?? 50;
    $('#settingsThreshold').value = settings.large_threshold_mb ?? 50;
    $('#minSizeInput').value = Math.floor((settings.min_size_bytes ?? 1) / 1024);
    $('#optHidden').checked = !!settings.include_hidden;
    $('#optSymlinks').checked = !!settings.follow_symlinks;
    $('#optVerify').checked = settings.verify_duplicates !== false;
    $('#themeSelect').value = settings.theme || 'system';
    $('#settingsExcluded').value = (settings.excluded_dirs || []).join(', ');
    setTheme(settings.theme || 'system');
    renderQuickAdd();
  }

  function startOptions() {
    const threshold = Number($('#thresholdInput').value);
    const minKB = Number($('#minSizeInput').value);
    if (!Number.isInteger(threshold) || threshold < 1 || threshold > 1048576) throw new Error('Large file threshold must be between 1 and 1048576 MB.');
    if (!Number.isFinite(minKB) || minKB < 0 || minKB > 10485760) throw new Error('Minimum size must be between 0 KB and 10 GB.');
    return {
      large_threshold: threshold * 1024 * 1024,
      min_size: Math.floor(minKB * 1024),
      include_hidden: $('#optHidden').checked,
      follow_symlinks: $('#optSymlinks').checked,
      verify_duplicates: $('#optVerify').checked,
      excluded_dirs: state.settings?.excluded_dirs || [],
    };
  }

  async function startScan() {
    if (!state.roots.length) {
      $('#folderError').textContent = 'Add at least one folder before starting a scan.';
      $('#folderError').hidden = false;
      $('#folderInput').focus();
      return;
    }
    let options;
    try { options = startOptions(); } catch (error) { toast(error.message, 'error'); return; }
    $('#startScanBtn').disabled = true;
    $('#cancelScanBtn').hidden = false;
    $('#progressCard').hidden = false;
    $('#summaryCard').hidden = true;
    $('#progressTitle').textContent = 'Starting scan…';
    $('#progressMessage').textContent = 'Preparing selected folders';
    $('#progressFill').style.width = '0%';
    $('#progressPct').textContent = '0%';
    $('#progressCurrent').textContent = '';
    state.scanResult = null;
    state.scanProgress = null;
    try {
      const data = await api('/api/scan', { method: 'POST', body: { roots: state.roots, options } });
      state.scanId = data.scan_id;
      state.scanProgress = data.progress;
      updateProgress(data.progress);
      if (state.pollTimer) clearInterval(state.pollTimer);
      state.pollTimer = setInterval(() => pollScan().catch((error) => finishScanError(error.message)), 650);
    } catch (error) {
      $('#startScanBtn').disabled = false;
      $('#cancelScanBtn').hidden = true;
      $('#progressTitle').textContent = 'Could not start scan';
      $('#progressMessage').textContent = error.message;
      toast(error.message, 'error');
    }
  }

  async function pollScan() {
    if (!state.scanId) return;
    const data = await api(`/api/scan/${encodeURIComponent(state.scanId)}`);
    updateProgress(data.progress);
    if (['done', 'error', 'cancelled'].includes(data.progress.state)) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
      $('#startScanBtn').disabled = false;
      $('#cancelScanBtn').hidden = true;
      if (data.progress.state === 'error') return finishScanError(data.progress.error || 'The scan failed.');
      if (data.progress.state === 'cancelled') {
        $('#progressTitle').textContent = 'Scan cancelled';
        $('#progressMessage').textContent = 'Partial results are available below.';
      }
      try {
        const resultData = await api(`/api/scan/${encodeURIComponent(state.scanId)}/result`);
        state.scanResult = resultData.result;
        state.scanProgress = resultData.progress;
        state.selectedFiles.clear();
        state.filesCache.clear();
        state.filesOffset = 0;
        renderScanSummary(resultData.result, resultData.progress);
        renderDuplicates();
        renderLarge();
        renderStorageCharts();
        renderBadges();
        if (state.activeTab === 'storage') loadFilesPage().catch((error) => toast(error.message, 'error'));
        if (data.progress.state === 'done') toast('Scan complete. Your report is ready.');
      } catch (error) { finishScanError(error.message); }
    }
  }

  function updateProgress(p) {
    state.scanProgress = p;
    const pct = Math.max(0, Math.min(100, Number(p.percent || 0)));
    $('#progressTitle').textContent = p.state === 'running' ? 'Scanning…' : p.state === 'done' ? 'Scan complete' : p.state === 'cancelled' ? 'Scan cancelled' : 'Preparing scan…';
    $('#progressMessage').textContent = p.message || p.phase || '';
    $('#progressFill').style.width = `${pct}%`;
    $('#progressPct').textContent = `${Math.round(pct)}%`;
    $('#progressBar').setAttribute('aria-valuenow', String(Math.round(pct)));
    $('#progressStats').innerHTML = [
      ['Directories', Number(p.directories_seen || 0).toLocaleString()],
      ['Files found', Number(p.files_seen || 0).toLocaleString()],
      ['Data read', formatBytes(p.bytes_seen || 0)],
      ['Hash progress', `${Number(p.files_hashed || 0).toLocaleString()} / ${Number(p.files_to_hash || 0).toLocaleString()}`],
    ].map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('');
    $('#progressCurrent').textContent = p.current ? `Current: ${p.current}` : '';
  }

  async function finishScanError(message) {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = null;
    $('#startScanBtn').disabled = false;
    $('#cancelScanBtn').hidden = true;
    $('#progressTitle').textContent = 'Scan could not finish';
    $('#progressMessage').textContent = message;
    toast(message, 'error', 6000);
  }

  async function cancelScan() {
    if (!state.scanId) return;
    $('#cancelScanBtn').disabled = true;
    try { await api(`/api/scan/${encodeURIComponent(state.scanId)}/cancel`, { method: 'POST', body: {} }); toast('Cancellation requested.', 'warn'); }
    catch (error) { toast(error.message, 'error'); }
    finally { $('#cancelScanBtn').disabled = false; }
  }

  function renderScanSummary(result, progress) {
    const s = result.summary || {};
    const d = result.duplicates || {};
    const large = result.large_files || {};
    $('#summaryCard').hidden = false;
    const finished = progress?.finished_at || result.finished_at;
    $('#summaryMeta').textContent = `${(result.roots || []).join(' · ')} — ${formatDate(finished)} · ${Number(s.file_count || 0).toLocaleString()} files`;
    const items = [
      ['Scanned files', Number(s.file_count || 0).toLocaleString(), `${Number(result.skipped?.unreadable_files || 0).toLocaleString()} unreadable`],
      ['Storage analysed', s.total_human || formatBytes(s.total_bytes), `${(result.roots || []).length} folder${(result.roots || []).length === 1 ? '' : 's'}`],
      ['Duplicate groups', Number(d.group_count || 0).toLocaleString(), `${Number(d.file_count || 0).toLocaleString()} matching files`],
      ['Potentially reclaimable', formatBytes(d.wasted_bytes || 0), 'From duplicate copies only'],
    ];
    $('#kpis').innerHTML = items.map(([label, value, note]) => `<div class="kpi"><div class="kpi-label">${escapeHtml(label)}</div><div class="kpi-value">${escapeHtml(value)}</div><div class="kpi-note">${escapeHtml(note)}</div></div>`).join('');

    const hint = $('#dupHint');
    hint.hidden = !d.group_count;
    if (d.group_count) {
      $('#dupHintTitle').textContent = `${Number(d.group_count).toLocaleString()} duplicate group${d.group_count === 1 ? '' : 's'}`;
      $('#dupHintBody').textContent = `Review copies carefully. The estimate is ${formatBytes(d.wasted_bytes)}; no files have been removed.`;
    }
    const skippedTotal = Number(result.skipped?.unreadable_dirs || 0) + Number(result.skipped?.unreadable_files || 0);
    const skipped = $('#skippedNote');
    skipped.hidden = skippedTotal === 0 && !(result.skipped?.protected_roots?.length) && !(result.skipped?.missing_roots?.length);
    if (!skipped.hidden) {
      skipped.textContent = `${skippedTotal.toLocaleString()} unreadable item(s), ${(result.skipped?.protected_roots || []).length} protected folder(s), and ${(result.skipped?.missing_roots || []).length} missing folder(s) were skipped.`;
    }
  }

  function renderBadges() {
    const result = state.scanResult;
    const dup = result?.duplicates?.group_count || 0;
    const large = result?.large_files?.count || 0;
    $('#dupBadge').hidden = dup <= 0;
    $('#dupBadge').textContent = String(dup);
    $('#largeBadge').hidden = large <= 0;
    $('#largeBadge').textContent = String(large);
  }

  function renderDuplicates() {
    const target = $('#dupList');
    target.replaceChildren();
    const groups = state.scanResult?.duplicates?.groups || [];
    $('#dupEmpty').hidden = groups.length > 0;
    state.selectedDup.clear();
    updateSelectionBar('dup');
    groups.forEach((group) => {
      const card = document.createElement('article');
      card.className = 'dup-group';
      const headingName = group.files?.[0]?.name || 'Duplicate group';
      card.innerHTML = `<div class="dup-group-head"><div class="dup-title"><strong title="${escapeHtml(headingName)}">${escapeHtml(headingName)}</strong><span>${Number(group.count).toLocaleString()} identical files · ${escapeHtml(group.hash || '').slice(0, 16)}…</span></div><span class="dup-size">${escapeHtml(group.size_human)}</span><span class="dup-waste">${escapeHtml(group.wasted_human)} reclaimable</span></div><div class="dup-files"></div>`;
      const fileList = $('.dup-files', card);
      group.files.forEach((file, index) => {
        const row = document.createElement('div');
        row.className = 'dup-file';
        const isKeep = index === 0;
        row.innerHTML = `<input type="checkbox" aria-label="Select ${escapeHtml(file.path)}" ${isKeep ? 'disabled title="Keep one copy in every group"' : ''} /><div class="file-name"><strong title="${escapeHtml(file.path)}">${escapeHtml(file.name)}</strong><span title="${escapeHtml(file.path)}">${escapeHtml(file.path)}</span></div><span class="file-size mono">${escapeHtml(file.size_human)}</span><div class="file-actions">${isKeep ? '<span class="safe-tag">Keep copy</span>' : ''}<button class="text-btn details-action" type="button">Details</button><button class="text-btn reveal-action" type="button">Open</button></div>`;
        const checkbox = $('input', row);
        if (!isKeep) checkbox.addEventListener('change', () => {
          if (checkbox.checked) state.selectedDup.add(file.path); else state.selectedDup.delete(file.path);
          updateSelectionBar('dup');
        });
        $('.details-action', row).addEventListener('click', () => showDetails(file.path));
        $('.reveal-action', row).addEventListener('click', () => reveal(file.path));
        fileList.append(row);
      });
      target.append(card);
    });
  }

  function renderLarge() {
    const tbody = $('#largeTable tbody');
    tbody.replaceChildren();
    const items = state.scanResult?.large_files?.items || [];
    const threshold = state.scanResult?.large_files?.threshold_human || '—';
    $('#largeMeta').textContent = `${Number(state.scanResult?.large_files?.count || 0).toLocaleString()} files at or above ${threshold} · ${formatBytes(state.scanResult?.large_files?.total_bytes || 0)} total`;
    $('#largeEmpty').hidden = items.length > 0;
    $('#largeTable').hidden = items.length === 0;
    $('#largeSearch').value = '';
    state.selectedLarge.clear();
    items.forEach((file) => tbody.append(renderFileRow(file, true, 'large')));
    $('#largeSelectAll').checked = false;
    updateSelectionBar('large');
  }

  function selectionSet(kind) {
    return kind === 'large' ? state.selectedLarge : state.selectedFiles;
  }

  function renderFileRow(file, selectable = false, kind = 'large') {
    const row = document.createElement('tr');
    const checkboxCell = selectable ? `<td class="col-check"><input type="checkbox" aria-label="Select ${escapeHtml(file.path)}" /></td>` : '';
    row.innerHTML = `${checkboxCell}<td class="name-cell"><strong title="${escapeHtml(file.path)}">${escapeHtml(file.name)}</strong><small title="${escapeHtml(file.path)}">${escapeHtml(file.path)}</small></td><td>${escapeHtml(file.category || 'Other')}</td><td class="num">${escapeHtml(file.size_human || formatBytes(file.size))}</td><td>${escapeHtml(formatDate(file.mtime_iso))}</td><td class="folder-cell" title="${escapeHtml(file.directory)}">${escapeHtml(shortenPath(file.directory, 52))}</td><td><button class="text-btn details-action" type="button">Details</button><button class="text-btn reveal-action" type="button">Open</button></td>`;
    if (selectable) {
      const checkbox = $('input', row);
      checkbox.checked = selectionSet(kind).has(file.path);
      checkbox.addEventListener('change', () => {
        const set = selectionSet(kind);
        if (checkbox.checked) set.add(file.path); else set.delete(file.path);
        updateSelectionBar(kind);
      });
    }
    $('.details-action', row).addEventListener('click', () => showDetails(file.path));
    $('.reveal-action', row).addEventListener('click', () => reveal(file.path));
    return row;
  }

  function renderStorageCharts() {
    const summary = state.scanResult?.summary;
    const categoryChart = $('#categoryChart');
    const rootChart = $('#rootChart');
    categoryChart.replaceChildren();
    rootChart.replaceChildren();
    const cats = summary?.categories || [];
    const roots = summary?.roots || [];
    $('#categoryEmpty').hidden = cats.length > 0;
    $('#rootEmpty').hidden = roots.length > 0;
    if (!summary) return;
    const draw = (container, rows, labelKey) => {
      const max = Math.max(1, ...rows.map((row) => row.bytes));
      rows.slice(0, 10).forEach((row) => {
        const el = document.createElement('div');
        el.className = 'chart-row';
        const label = labelKey === 'path' ? shortenPath(row.path, 27) : row.name;
        const width = Math.max(row.bytes ? 1.5 : 0, row.bytes / max * 100);
        el.innerHTML = `<span class="chart-label" title="${escapeHtml(row[labelKey])}">${escapeHtml(label)}</span><div class="chart-track"><div class="chart-fill"></div></div><span class="chart-value">${escapeHtml(formatBytes(row.bytes))}</span>`;
        // Width goes through CSSOM so a strict script/style CSP stays in force.
        $('.chart-fill', el).style.width = `${width}%`;
        container.append(el);
      });
    };
    draw(categoryChart, cats, 'name');
    draw(rootChart, roots, 'path');
  }

  async function loadFilesPage() {
    if (!state.scanId || !state.scanResult) return;
    const q = $('#filesSearch').value.trim();
    const sort = $('#filesSort').value;
    const params = new URLSearchParams({ offset: String(state.filesOffset), limit: '100', q, sort });
    const data = await api(`/api/scan/${encodeURIComponent(state.scanId)}/files?${params}`);
    state.filesTotal = data.total;
    const tbody = $('#filesTable tbody');
    tbody.replaceChildren();
    $('#filesEmpty').hidden = data.items.length > 0;
    $('#filesTable').hidden = data.items.length === 0;
    data.items.forEach((file) => {
      state.filesCache.set(file.path, file);
      tbody.append(renderFileRow(file, true, 'files'));
    });
    updateSelectionBar('files');
    $('#filesMeta').textContent = `${Number(data.total).toLocaleString()} matching files`;
    $('#filesPager').hidden = data.total <= 100;
    $('#filesPageLabel').textContent = `${data.total ? state.filesOffset + 1 : 0}–${Math.min(state.filesOffset + data.items.length, data.total)} of ${Number(data.total).toLocaleString()}`;
    $('#filesPrev').disabled = state.filesOffset <= 0;
    $('#filesNext').disabled = !data.has_more;
  }

  function renderSelectionBar(kind) {
    const selected = kind === 'dup' ? state.selectedDup : kind === 'large' ? state.selectedLarge : state.selectedFiles;
    const bar = $(`#${kind === 'dup' ? 'dup' : kind === 'large' ? 'large' : 'files'}SelectionBar`);
    const text = $(`#${kind === 'dup' ? 'dup' : kind === 'large' ? 'large' : 'files'}SelectionText`);
    if (!bar || !text) return;
    bar.hidden = selected.size === 0;
    const chosen = filesForSelection(kind);
    const bytes = chosen.reduce((sum, item) => sum + Number(item.size || 0), 0);
    text.textContent = `${selected.size} selected · ${formatBytes(bytes)} total`;
  }
  function updateSelectionBar(kind) { renderSelectionBar(kind); }
  function filesForSelection(kind) {
    if (kind === 'dup') {
      return (state.scanResult?.duplicates?.groups || []).flatMap((g) => g.files).filter((f) => state.selectedDup.has(f.path));
    }
    if (kind === 'large') return (state.scanResult?.large_files?.items || []).filter((f) => state.selectedLarge.has(f.path));
    return [...state.selectedFiles]
      .map((path) => state.filesCache.get(path) || { path, size: 0 })
      .filter(Boolean);
  }

  function selectExtraCopies() {
    // Tick every copy that is not the "keep" copy. Nothing is deleted until the
    // user reviews the list and confirms in the dialog.
    state.selectedDup.clear();
    $$('.dup-group').forEach((group) => {
      $$('input[type="checkbox"]:not(:disabled)', group).forEach((check) => {
        check.checked = true;
        check.dispatchEvent(new Event('change'));
      });
    });
    updateSelectionBar('dup');
  }

  function clearSelection(kind) {
    const set = kind === 'dup' ? state.selectedDup : kind === 'large' ? state.selectedLarge : state.selectedFiles;
    set.clear();
    const scope = kind === 'dup' ? $('#dupList') : kind === 'large' ? $('#largeTable') : $('#filesTable');
    $$('input[type="checkbox"]', scope).forEach((checkbox) => { checkbox.checked = false; });
    if (kind === 'large') $('#largeSelectAll').checked = false;
    updateSelectionBar(kind);
  }

  function openDeleteReview(kind) {
    const selected = [...(kind === 'dup' ? state.selectedDup : kind === 'large' ? state.selectedLarge : state.selectedFiles)];
    if (!selected.length) return;
    state.deleteContext = { kind, paths: selected, token: null };
    $('#confirmIntro').textContent = `Preparing a safety review for ${selected.length} file${selected.length === 1 ? '' : 's'}…`;
    $('#confirmFiles').replaceChildren();
    $('#confirmMore').textContent = '';
    $('#confirmRejected').hidden = true;
    $('#confirmCheck').checked = false;
    $('#confirmDo').disabled = true;
    $('#confirmDo').textContent = 'Move to quarantine';
    showModal('confirmModal');
    prepareDelete(selected).catch((error) => {
      $('#confirmIntro').textContent = error.message;
      $('#confirmDo').disabled = true;
      toast(error.message, 'error');
    });
  }

  async function prepareDelete(paths) {
    const response = await api('/api/delete/prepare', { method: 'POST', body: { paths } });
    if (!state.deleteContext) return;
    state.deleteContext.token = response.token;
    $('#confirmIntro').textContent = `${response.file_count} file${response.file_count === 1 ? '' : 's'} selected · ${response.total_human} total. These files will be moved to quarantine, not permanently deleted.`;
    const list = $('#confirmFiles');
    list.replaceChildren();
    response.files.slice(0, 30).forEach((file) => {
      const li = document.createElement('li');
      li.textContent = `${file.path} — ${file.size_human}`;
      list.append(li);
    });
    $('#confirmMore').textContent = response.files.length > 30 ? `And ${response.files.length - 30} more file(s).` : `This confirmation expires in ${response.expires_in} seconds.`;
    if (response.rejected?.length) {
      const box = $('#confirmRejected');
      box.hidden = false;
      box.textContent = `${response.rejected.length} path(s) were excluded by safety checks: ${response.rejected.slice(0, 3).map((f) => `${f.path}: ${f.reason}`).join(' · ')}`;
    }
    $('#confirmCheck').onchange = () => { $('#confirmDo').disabled = !$('#confirmCheck').checked || !response.token; };
  }

  async function confirmDelete() {
    const context = state.deleteContext;
    if (!context?.token || !$('#confirmCheck').checked) return;
    $('#confirmDo').disabled = true;
    $('#confirmDo').textContent = 'Moving…';
    try {
      const result = await api('/api/delete/confirm', { method: 'POST', body: { token: context.token, confirm: true } });
      closeModal('confirmModal');
      state.deleteContext = null;
      clearSelection(context.kind);
      const failed = result.skipped?.length || 0;
      toast(`${result.moved} file(s) moved to quarantine (${result.freed_human}).${failed ? ` ${failed} could not be moved.` : ''}`, failed ? 'warn' : 'success', 5500);
      await loadQuarantine();
      if (state.scanResult) {
        // The existing scan is a snapshot; clearly mark that it needs refreshing.
        toast('The scan results are a snapshot. Re-scan to refresh storage totals.', 'warn', 5000);
      }
      if (state.activeTab === 'quarantine') switchTab('quarantine');
    } catch (error) {
      $('#confirmDo').textContent = 'Move to quarantine';
      $('#confirmCheck').checked = false;
      toast(error.message, 'error');
      $('#confirmIntro').textContent = error.message;
    }
  }

  async function showDetails(path) {
    state.detailPath = path;
    $('#detailsTitle').textContent = 'File details';
    $('#detailsBody').innerHTML = '<p class="muted">Loading details…</p>';
    showModal('detailsModal');
    try {
      const data = await api(`/api/file?path=${encodeURIComponent(path)}`);
      const f = data.file;
      $('#detailsTitle').textContent = f.name;
      const rows = [
        ['Path', f.path], ['Size', f.size_human], ['Modified', formatDate(f.mtime_iso)],
        ['Type', f.ext || 'No extension'], ['Readable', f.readable ? 'Yes' : 'No'],
        ['Writable', f.writable ? 'Yes' : 'No'], ['Protected', f.protected ? 'Yes' : 'No'],
      ];
      let html = `<dl class="details-grid">${rows.map(([label, value]) => `<dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd>`).join('')}</dl>`;
      if (data.preview) {
        html += data.preview.available
          ? `<div class="preview-box"><h4>Text preview${data.preview.truncated ? ' (first 64 KB)' : ''}</h4><pre>${escapeHtml(data.preview.text)}</pre></div>`
          : `<div class="preview-box"><h4>Preview</h4><p class="hint">${escapeHtml(data.preview.reason)}</p></div>`;
      }
      $('#detailsBody').innerHTML = html;
      $('#detailsReveal').disabled = !f.path;
    } catch (error) {
      $('#detailsBody').innerHTML = `<p class="field-error">${escapeHtml(error.message)}</p>`;
      $('#detailsReveal').disabled = true;
    }
  }

  async function reveal(path) {
    try {
      const result = await api('/api/reveal', { method: 'POST', body: { path } });
      toast(result.message);
    } catch (error) { toast(error.message, 'error'); }
  }

  async function exportReport(format) {
    if (!state.scanId) return toast('Run a scan first.', 'warn');
    try {
      // Call fetch directly: the JSON export is JSON-flavoured but must land as a file.
      const response = await fetch(
        `/api/scan/${encodeURIComponent(state.scanId)}/export?format=${encodeURIComponent(format)}`,
        { headers: { 'X-FileGuard-Token': token }, cache: 'no-store' },
      );
      if (!response.ok) {
        let message = `Export failed (${response.status})`;
        try { message = (await response.json()).error || message; } catch { /* non-JSON error body */ }
        throw new Error(message);
      }
      const blob = await response.blob();
      const disposition = response.headers.get('content-disposition') || '';
      const name = disposition.match(/filename="([^"]+)"/)?.[1] || `fileguard-report.${format}`;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = name;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      toast(`${format.toUpperCase()} report downloaded.`);
    } catch (error) { toast(error.message, 'error'); }
  }

  async function loadQuarantine() {
    const data = await api('/api/quarantine');
    const list = $('#quarList');
    list.replaceChildren();
    const batches = data.batches || [];
    $('#quarEmpty').hidden = batches.length > 0;
    $('#quarRoot').textContent = `Quarantine folder: ${data.stats.root} · ${data.stats.file_count} file(s) · ${formatBytes(data.stats.total_bytes)}`;
    $('#quarBadge').hidden = data.stats.file_count <= 0;
    $('#quarBadge').textContent = String(data.stats.file_count);
    batches.forEach((batch) => {
      const node = document.createElement('article');
      node.className = 'batch';
      node.innerHTML = `<div class="batch-main"><strong>${escapeHtml(batch.file_count)} file(s) · ${escapeHtml(formatBytes(batch.total_bytes))}</strong><small>${escapeHtml(batch.created_at)} · batch ${escapeHtml(batch.id)}</small></div><div class="batch-stats"><span>${escapeHtml(String(batch.restorable ?? batch.file_count))} restorable</span></div><div class="batch-actions"><button class="btn subtle small restore-batch" type="button">Restore</button><button class="btn danger small purge-batch" type="button">Purge…</button></div>`;
      $('.restore-batch', node).addEventListener('click', () => restoreBatch(batch.id));
      $('.purge-batch', node).addEventListener('click', () => purgeBatch(batch.id, batch.file_count));
      list.append(node);
    });
  }

  async function restoreBatch(id) {
    if (!window.confirm('Restore this quarantine batch to its original locations? Existing files will never be overwritten; conflicting files get a .restored-N name.')) return;
    try {
      const result = await api('/api/quarantine/restore', { method: 'POST', body: { batch_id: id } });
      await loadQuarantine();
      toast(`${result.restored.length} file(s) restored.${result.renamed.length ? ` ${result.renamed.length} conflict(s) received a new name.` : ''}${result.failed.length ? ` ${result.failed.length} failed.` : ''}`, result.failed.length ? 'warn' : 'success', 5500);
    } catch (error) { toast(error.message, 'error'); }
  }

  async function purgeBatch(id, count) {
    if (!window.confirm(`Permanently delete ${count} quarantined file(s)? This cannot be undone.`)) return;
    try {
      const result = await api('/api/quarantine/purge', { method: 'POST', body: { batch_id: id, confirm: true } });
      await loadQuarantine();
      toast(`Quarantine batch permanently purged (${formatBytes(result.freed_bytes)}).`, 'warn');
    } catch (error) { toast(error.message, 'error'); }
  }

  async function purgeAll() {
    const stats = await api('/api/quarantine');
    if (!stats.stats.file_count) return toast('Quarantine is already empty.', 'warn');
    if (!window.confirm(`Permanently delete all ${stats.stats.file_count} quarantined files (${formatBytes(stats.stats.total_bytes)})? This cannot be undone.`)) return;
    try {
      const result = await api('/api/quarantine/purge-all', { method: 'POST', body: { confirm: true } });
      await loadQuarantine();
      toast(`${result.purged_batches} batch(es) permanently purged.`, 'warn');
    } catch (error) { toast(error.message, 'error'); }
  }

  async function saveSettings() {
    const threshold = Number($('#settingsThreshold').value);
    if (!Number.isInteger(threshold) || threshold < 1 || threshold > 1048576) return toast('Threshold must be between 1 and 1048576 MB.', 'error');
    const excluded = $('#settingsExcluded').value.split(',').map((s) => s.trim()).filter(Boolean);
    try {
      const data = await api('/api/settings', { method: 'POST', body: {
        theme: $('#themeSelect').value,
        large_threshold_mb: threshold,
        min_size_bytes: Math.max(0, Number($('#minSizeInput').value || 0) * 1024),
        include_hidden: $('#optHidden').checked,
        follow_symlinks: $('#optSymlinks').checked,
        verify_duplicates: $('#optVerify').checked,
        excluded_dirs: excluded,
      } });
      applySettingsToForm(data.settings);
      toast('Settings saved.');
    } catch (error) { toast(error.message, 'error'); }
  }

  async function loadBrowse(path) {
    try {
      const data = await api('/api/browse', { method: 'POST', body: { path: path || '' } });
      state.browsePath = data.path;
      state.browseParent = data.parent;
      $('#browsePath').textContent = data.path;
      $('#browseUp').disabled = !data.parent;
      const list = $('#browseList');
      list.replaceChildren();
      data.folders.forEach((folder) => {
        const button = document.createElement('button');
        button.className = 'browse-item';
        button.type = 'button';
        button.innerHTML = `${icon.folder}<strong>${escapeHtml(folder.name)}</strong><span>Open ›</span>`;
        button.addEventListener('click', () => loadBrowse(folder.path));
        list.append(button);
      });
      if (!data.folders.length) list.innerHTML = '<p class="muted">No subfolders here.</p>';
      if (data.truncated) list.insertAdjacentHTML('beforeend', '<p class="hint">Showing the first 500 folders.</p>');
    } catch (error) { toast(error.message, 'error'); }
  }

  async function startBrowse() {
    showModal('browseModal');
    await loadBrowse(state.roots.at(-1) || state.bootstrap?.app?.home || '');
  }

  function setupEvents() {
    $$('.tab').forEach((tab) => tab.addEventListener('click', () => switchTab(tab.dataset.tab)));
    $('#themeBtn').addEventListener('click', async () => {
      const current = document.documentElement.dataset.theme;
      const theme = current === 'dark' ? 'light' : 'dark';
      setTheme(theme);
      $('#themeSelect').value = theme;
      try { const data = await api('/api/settings', { method: 'POST', body: { theme } }); state.settings = data.settings; }
      catch (error) { toast(error.message, 'error'); }
    });
    $('#helpBtn').addEventListener('click', () => showModal('shortcutsModal'));
    $$('#addFolderForm').forEach((form) => form.addEventListener('submit', (event) => {
      event.preventDefault();
      const path = $('#folderInput').value;
      if (!path.trim()) { $('#folderError').textContent = 'Enter a folder path.'; $('#folderError').hidden = false; return; }
      addRoot(path);
    }));
    $('#browseBtn').addEventListener('click', startBrowse);
    $('#browseUp').addEventListener('click', () => {
      // The server computes the real parent, which keeps Windows drive roots working.
      if (state.browseParent) loadBrowse(state.browseParent);
    });
    $('#browseHome').addEventListener('click', () => loadBrowse(state.bootstrap?.app?.home || ''));
    $('#browseSelect').addEventListener('click', () => { addRoot(state.browsePath); closeModal('browseModal'); });
    $$('[data-close-modal]').forEach((button) => button.addEventListener('click', () => button.closest('.modal-backdrop').hidden = true));
    $$('.modal-backdrop').forEach((backdrop) => backdrop.addEventListener('mousedown', (event) => { if (event.target === backdrop) backdrop.hidden = true; }));
    $('#startScanBtn').addEventListener('click', startScan);
    $('#cancelScanBtn').addEventListener('click', cancelScan);
    $('#goDuplicates').addEventListener('click', () => switchTab('duplicates'));
    $('#exportJsonBtn').addEventListener('click', () => exportReport('json'));
    $('#exportCsvBtn').addEventListener('click', () => exportReport('csv'));
    $('#exportMdBtn').addEventListener('click', () => exportReport('markdown'));
    $('#selectSafeBtn').addEventListener('click', selectExtraCopies);
    $('#clearSelectionBtn').addEventListener('click', () => clearSelection('dup'));
    $('#dupDeleteBtn').addEventListener('click', () => openDeleteReview('dup'));
    $('#largeDeleteBtn').addEventListener('click', () => openDeleteReview('large'));
    $('#filesDeleteBtn').addEventListener('click', () => openDeleteReview('files'));
    $('#confirmDo').addEventListener('click', confirmDelete);
    $('#largeSelectAll').addEventListener('change', () => {
      $$('#largeTable tbody input[type="checkbox"]').forEach((checkbox) => {
        checkbox.checked = $('#largeSelectAll').checked;
        checkbox.dispatchEvent(new Event('change'));
      });
    });
    $('#largeSearch').addEventListener('input', () => {
      const q = $('#largeSearch').value.trim().toLowerCase();
      $$('#largeTable tbody tr').forEach((row) => row.hidden = !row.textContent.toLowerCase().includes(q));
    });
    $('#filesSearch').addEventListener('input', () => {
      clearTimeout(state.filesDebounce);
      state.filesDebounce = setTimeout(() => { state.filesOffset = 0; loadFilesPage().catch((e) => toast(e.message, 'error')); }, 250);
    });
    $('#filesSort').addEventListener('change', () => { state.filesOffset = 0; loadFilesPage().catch((e) => toast(e.message, 'error')); });
    $('#filesPrev').addEventListener('click', () => { state.filesOffset = Math.max(0, state.filesOffset - 100); loadFilesPage().catch((e) => toast(e.message, 'error')); });
    $('#filesNext').addEventListener('click', () => { state.filesOffset += 100; loadFilesPage().catch((e) => toast(e.message, 'error')); });
    $('#quarRefresh').addEventListener('click', () => loadQuarantine().then(() => toast('Quarantine refreshed.')).catch((e) => toast(e.message, 'error')));
    $('#quarPurgeAll').addEventListener('click', purgeAll);
    $('#saveSettingsBtn').addEventListener('click', saveSettings);
    $('#themeSelect').addEventListener('change', () => setTheme($('#themeSelect').value));
    $('#detailsReveal').addEventListener('click', () => state.detailPath && reveal(state.detailPath));

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') { closeAllModals(); return; }
      if (event.ctrlKey || event.metaKey || event.altKey || ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
      if (event.key === '/') {
        event.preventDefault();
        const search = state.activeTab === 'large' ? $('#largeSearch') : state.activeTab === 'storage' ? $('#filesSearch') : null;
        search?.focus();
      }
      if (event.key.toLowerCase() === 's') { switchTab('scan'); $('#startScanBtn').focus(); }
      const tabMap = { '1': 'scan', '2': 'duplicates', '3': 'large', '4': 'storage', '5': 'quarantine', '6': 'settings' };
      if (tabMap[event.key]) switchTab(tabMap[event.key]);
    });
  }

  async function init() {
    setupEvents();
    try {
      const bootstrap = await api('/api/bootstrap');
      state.bootstrap = bootstrap;
      applySettingsToForm(bootstrap.settings);
      $('#aboutList').innerHTML = [
        ['Version', bootstrap.app.version], ['Platform', bootstrap.app.platform], ['Python', bootstrap.app.python],
        ['Data folder', bootstrap.app.data_dir], ['Network', 'Local-only; no external API calls'],
      ].map(([label, value]) => `<dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd>`).join('');
      renderRoots();
      renderQuickAdd();
      await loadQuarantine();
    } catch (error) {
      toast(`Could not connect to FileGuard: ${error.message}`, 'error', 8000);
      $('#scanHint').textContent = 'The local service is unavailable. Close this page and start the FileGuard application again.';
    }
  }

  init();
})();
