const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const fmtDate = n => n ? new Date(n * 1000).toLocaleString([], { month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short' }) : '—';
const fmtSize = n => n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : n === 0 ? '0 KB' : Math.max(1, Math.round(n / 1024)) + ' KB';
const catLabels = { banner: 'Banner', logo: 'Logo', game_art: 'Game Art', other: 'Other' };

let session = null, csrf = '', assets = [], memberMap = {};

const note = (text, error = false) => {
  $('#notice').textContent = text;
  $('#notice').className = error ? 'error' : '';
};

async function api(path, body) {
  const headers = {};
  let payload = body;
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  if (body !== undefined) headers['X-CSRF-Token'] = csrf;
  const res = await fetch('/assets/api/' + path, {
    method: body === undefined ? 'GET' : 'POST',
    credentials: 'same-origin',
    headers,
    body: payload,
  });
  let data;
  try { data = await res.json(); } catch { data = { error: res.status === 401 ? 'Session expired.' : 'Request failed.' }; }
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
}

function canManage(asset) {
  return session?.roles?.some(r => r === 'admin' || r === 'event_lead') || asset.uploaded_by === String(session?.user);
}

function roleLabel() {
  if (session?.roles?.includes('admin')) return 'Admin';
  if (session?.roles?.includes('event_lead')) return 'Event Lead';
  return 'Event Staff';
}

function memberChip(uid) {
  const m = memberMap[String(uid)];
  const av = m?.avatar ? `<img src="${esc(m.avatar)}" alt="" style="width:18px;height:18px;border-radius:50%;vertical-align:middle;margin-right:4px">` : '';
  return `${av}${esc(m?.name || uid)}`;
}

async function resolveMembers(ids) {
  const missing = [...new Set(ids.map(String))].filter(x => /^\d+$/.test(x) && !memberMap[x]);
  if (!missing.length) return;
  const batch = await fetch('/events/api/directory/members?ids=' + encodeURIComponent(missing.slice(0, 100).join(',')), { credentials: 'same-origin' })
    .then(r => r.ok ? r.json() : {})
    .catch(() => ({}));
  Object.assign(memberMap, batch);
}

async function openModal(title, text, bodyHtml) {
  const dialog = $('#modal');
  $('#modal-title').textContent = title;
  $('#modal-text').textContent = text;
  $('#modal-body').innerHTML = bodyHtml;
  dialog.showModal();
  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      const form = dialog.querySelector('form');
      const result = dialog.returnValue === 'confirm' ? new FormData(form) : null;
      $('#modal-body').innerHTML = '';
      resolve(result);
    }, { once: true });
  });
}

function filteredAssets() {
  const q = ($('#search')?.value || '').trim().toLowerCase();
  const cat = $('#category')?.value || 'all';
  return assets.filter(a => (cat === 'all' || a.category === cat) && (!q || a.title.toLowerCase().includes(q) || a.tags.some(t => t.includes(q))));
}

async function copyAssetUrl(url) {
  try { await navigator.clipboard.writeText(url); note('Copied public asset URL.'); }
  catch { prompt('Copy asset URL:', url); }
}

let viewerId = null;

function renderViewer() {
  const dialog = $('#viewer');
  const list = filteredAssets();
  const idx = list.findIndex(a => a.id === viewerId);
  if (idx === -1) {
    if (dialog.open) dialog.close();
    return;
  }
  const a = list[idx];
  const multi = list.length > 1;
  dialog.innerHTML = `
    <div class="viewer-shell">
      <div class="viewer-head">
        <div class="viewer-title">
          <strong>${esc(a.title)}</strong>
          <span class="badge">${esc(catLabels[a.category] || a.category)}</span>
          <small class="muted">${idx + 1} of ${list.length}</small>
        </div>
        <button type="button" id="viewer-close" aria-label="Close preview">×</button>
      </div>
      <div class="viewer-stage">
        ${multi ? '<button type="button" class="viewer-nav prev" id="viewer-prev" aria-label="Previous asset">‹</button>' : ''}
        <img src="${esc(a.url)}" alt="${esc(a.title)}">
        ${multi ? '<button type="button" class="viewer-nav next" id="viewer-next" aria-label="Next asset">›</button>' : ''}
      </div>
      <div class="viewer-foot">
        <div class="viewer-meta">
          <small>${fmtSize(a.size)} · ${esc(a.mime.replace('image/', '').toUpperCase())} · By ${memberChip(a.uploaded_by)} · ${fmtDate(a.created_at)}</small>
          ${a.tags.length ? `<div class="tags">${a.tags.map(t => `<span class="tag">${esc(t)}</span>`).join('')}</div>` : ''}
        </div>
        <div class="actions">
          <button type="button" id="viewer-copy">Copy URL</button>
          <a class="btn" href="${esc(a.url)}?download=1">Download</a>
          ${canManage(a) ? '<button type="button" id="viewer-edit">Edit</button><button type="button" class="danger" id="viewer-delete">Delete</button>' : ''}
        </div>
      </div>
    </div>
  `;

  const step = delta => {
    const next = list[(idx + delta + list.length) % list.length];
    viewerId = next.id;
    renderViewer();
  };
  $('#viewer-close').onclick = () => dialog.close();
  if ($('#viewer-prev')) $('#viewer-prev').onclick = () => step(-1);
  if ($('#viewer-next')) $('#viewer-next').onclick = () => step(1);
  $('#viewer-copy').onclick = () => copyAssetUrl(a.public_url);
  if ($('#viewer-edit')) $('#viewer-edit').onclick = async () => { await editAsset(a); if (dialog.open) renderViewer(); };
  if ($('#viewer-delete')) $('#viewer-delete').onclick = async () => {
    const nextId = list[idx + 1]?.id || list[idx - 1]?.id || null;
    const deleted = await deleteAsset(a);
    if (deleted && dialog.open) {
      viewerId = nextId;
      renderViewer();
    }
  };
}

function openViewer(id) {
  viewerId = id;
  const dialog = $('#viewer');
  renderViewer();
  if (!dialog.open) dialog.showModal();
}

function renderList() {
  const filtered = filteredAssets();
  const grid = $('#asset-grid');
  if (!grid) return;
  if (!filtered.length) {
    grid.innerHTML = '<div class="empty">No assets match this view.</div>';
    return;
  }
  grid.innerHTML = filtered.map(a => `
    <article class="asset-card">
      <div class="asset-thumb" data-view="${esc(a.id)}" role="button" tabindex="0" aria-label="View ${esc(a.title)}"><img src="${esc(a.url)}" alt="${esc(a.title)}" loading="lazy"></div>
      <div class="asset-body">
        <div class="asset-head">
          <strong>${esc(a.title)}</strong>
          <span class="badge">${esc(catLabels[a.category] || a.category)}</span>
        </div>
        <small>${fmtSize(a.size)} · ${esc(a.mime.replace('image/', '').toUpperCase())}</small>
        <small>By ${memberChip(a.uploaded_by)}</small>
        ${a.tags.length ? `<div class="tags">${a.tags.map(t => `<span class="tag">${esc(t)}</span>`).join('')}</div>` : ''}
      </div>
      <div class="asset-actions">
        <button type="button" data-copy="${esc(a.public_url)}">Copy URL</button>
        <a class="btn" href="${esc(a.url)}?download=1">Download</a>
        ${canManage(a) ? `<button type="button" data-edit="${esc(a.id)}">Edit</button><button type="button" class="danger" data-delete="${esc(a.id)}">Delete</button>` : ''}
      </div>
    </article>
  `).join('');

  grid.querySelectorAll('[data-view]').forEach(el => {
    el.onclick = () => openViewer(el.dataset.view);
    el.onkeydown = ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); openViewer(el.dataset.view); } };
  });
  grid.querySelectorAll('[data-copy]').forEach(b => b.onclick = () => copyAssetUrl(b.dataset.copy));
  grid.querySelectorAll('[data-edit]').forEach(b => b.onclick = () => editAsset(assets.find(x => x.id === b.dataset.edit)));
  grid.querySelectorAll('[data-delete]').forEach(b => b.onclick = () => deleteAsset(assets.find(x => x.id === b.dataset.delete)));
}

async function uploadAsset() {
  const dialog = $('#modal');
  const formEl = dialog.querySelector('form');
  const confirmBtn = dialog.querySelector('[value="confirm"]');
  $('#modal-title').textContent = 'Upload assets';
  $('#modal-text').textContent = 'PNG, JPG, WebP, or GIF (max 8 MB each).';
  $('#modal-body').innerHTML = `
    <div class="form-grid">
      <div class="wide">
        <input type="file" id="upload-files" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden>
        <div class="dropzone" id="dropzone" tabindex="0" role="button" aria-label="Select or drop image files">
          <strong>Drag &amp; drop images here, or click to browse</strong>
          <small>Select one or multiple files</small>
        </div>
        <div class="file-queue" id="file-queue"></div>
        <div class="modal-error" id="upload-error" hidden></div>
      </div>
      <label>Title<input type="text" name="title" maxlength="100" placeholder="Optional (defaults to filename)"></label>
      <label>Category<select name="category"><option value="banner">Banner</option><option value="logo">Logo</option><option value="game_art">Game Art</option><option value="other">Other</option></select></label>
      <label class="wide">Tags (comma separated)<input type="text" name="tags" placeholder="splitgate, tournament, promo"></label>
    </div>
  `;

  let queued = [];
  const fileInput = $('#upload-files');
  const dropzone = $('#dropzone');
  const queueEl = $('#file-queue');
  const errEl = $('#upload-error');
  const titleInput = formEl.elements.title;

  const renderQueue = () => {
    errEl.hidden = true;
    titleInput.disabled = queued.length > 1;
    if (queued.length > 1) titleInput.placeholder = 'Filename used for multiple files';
    else titleInput.placeholder = 'Optional (defaults to filename)';
    queueEl.innerHTML = queued.map((f, i) => `
      <div class="file-item">
        <span>${esc(f.name)} <small class="muted">(${fmtSize(f.size)})</small></span>
        <button type="button" data-rm="${i}" aria-label="Remove ${esc(f.name)}">×</button>
      </div>
    `).join('');
    queueEl.querySelectorAll('[data-rm]').forEach(btn => {
      btn.onclick = () => { queued.splice(Number(btn.dataset.rm), 1); renderQueue(); };
    });
  };

  const addFiles = list => {
    for (const f of list || []) {
      if (!queued.some(q => q.name === f.name && q.size === f.size && q.lastModified === f.lastModified)) {
        queued.push(f);
      }
    }
    renderQueue();
  };

  dropzone.onclick = () => fileInput.click();
  dropzone.onkeydown = ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); fileInput.click(); } };
  fileInput.onchange = () => { addFiles(fileInput.files); fileInput.value = ''; };
  dropzone.ondragover = ev => { ev.preventDefault(); dropzone.classList.add('dragover'); };
  dropzone.ondragleave = () => dropzone.classList.remove('dragover');
  dropzone.ondrop = ev => {
    ev.preventDefault();
    dropzone.classList.remove('dragover');
    addFiles(ev.dataTransfer?.files);
  };

  const onConfirm = ev => {
    if (queued.length) return;
    ev.preventDefault();
    errEl.textContent = 'Select or drop at least one image file.';
    errEl.hidden = false;
  };
  confirmBtn.addEventListener('click', onConfirm);

  dialog.showModal();
  const payload = await new Promise(resolve => {
    dialog.addEventListener('close', () => {
      confirmBtn.removeEventListener('click', onConfirm);
      const ok = dialog.returnValue === 'confirm' && queued.length > 0;
      const meta = ok ? {
        title: titleInput.value.trim(),
        category: formEl.elements.category.value,
        tags: formEl.elements.tags.value,
        files: [...queued],
      } : null;
      $('#modal-body').innerHTML = '';
      resolve(meta);
    }, { once: true });
  });
  if (!payload) return;

  let uploaded = 0;
  const errors = [];
  for (const file of payload.files) {
    const fd = new FormData();
    fd.append('file', file);
    if (payload.files.length === 1 && payload.title) fd.append('title', payload.title);
    fd.append('category', payload.category);
    fd.append('tags', payload.tags);
    try {
      await api('assets', fd);
      uploaded += 1;
    } catch (err) {
      errors.push(`${file.name}: ${err.message}`);
    }
  }
  if (uploaded) await loadAssets();
  if (errors.length) {
    note(`Uploaded ${uploaded} of ${payload.files.length}. Failed: ${errors.join('; ')}`, true);
  } else {
    note(uploaded === 1 ? 'Asset uploaded.' : `Uploaded ${uploaded} assets.`);
  }
}

async function editAsset(a) {
  if (!a) return;
  const form = await openModal('Edit asset', a.filename, `
    <div class="form-grid">
      <label>Title<input type="text" name="title" value="${esc(a.title)}" maxlength="100" required></label>
      <label>Category<select name="category">${Object.entries(catLabels).map(([k, v]) => `<option value="${k}" ${a.category === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
      <label class="wide">Tags (comma separated)<input type="text" name="tags" value="${esc(a.tags.join(', '))}"></label>
    </div>
  `);
  if (!form) return;
  try {
    await api(`assets/${a.id}/update`, { title: form.get('title'), category: form.get('category'), tags: form.get('tags') });
    note('Asset updated.');
    await loadAssets();
  } catch (err) {
    note(err.message, true);
  }
}

async function deleteAsset(a) {
  if (!a) return false;
  const ok = await openModal('Delete asset?', `Delete "${a.title}"? Events currently referencing its URL will lose their image.`, '');
  if (!ok) return false;
  try {
    await api(`assets/${a.id}/delete`, {});
    note('Asset deleted.');
    await loadAssets();
    return true;
  } catch (err) {
    note(err.message, true);
    return false;
  }
}

async function loadAssets() {
  assets = await api('assets');
  await resolveMembers([session.user, ...assets.map(a => a.uploaded_by)]);
  $('#identity').innerHTML = `${memberChip(session.user)} · ${esc(roleLabel())}`;
  renderList();
}

function renderLibraryShell() {
  $('#content').innerHTML = `
    <header>
      <div>
        <div class="eyebrow">SGL / Staff workspace</div>
        <h1>Asset Library</h1>
        <small>Shared logos, event banners, and community art.</small>
      </div>
      <div class="actions">
        <button class="primary" id="upload-btn">Upload asset</button>
      </div>
    </header>
    <section class="panel">
      <div class="toolbar">
        <input id="search" placeholder="Search titles or tags…" aria-label="Search assets">
        <select id="category" aria-label="Filter by category">
          <option value="all">All categories</option>
          <option value="banner">Banners</option>
          <option value="logo">Logos</option>
          <option value="game_art">Game Art</option>
          <option value="other">Other</option>
        </select>
        <button type="button" id="refresh-btn">Refresh</button>
      </div>
      <div id="asset-grid" class="asset-grid"></div>
    </section>
  `;
  $('#upload-btn').onclick = uploadAsset;
  $('#refresh-btn').onclick = loadAssets;
  $('#search').oninput = renderList;
  $('#category').onchange = renderList;
}

async function renderAdmin() {
  if (!session.roles?.includes('admin')) throw new Error('Administrator access required.');
  const [health, audit] = await Promise.all([api('admin/health'), api('admin/audit')]);
  await resolveMembers([session.user, ...audit.map(r => r.actor)]);
  $('#identity').innerHTML = `${memberChip(session.user)} · ${esc(roleLabel())}`;
  const orphans = health.missing_files.length + health.untracked_files.length;
  $('#content').innerHTML = `
    <header>
      <div>
        <div class="eyebrow">Assets Administration</div>
        <h1>Storage & Audit</h1>
        <small>Disk health, orphan cleanup, and asset activity · restricted to admins</small>
      </div>
      <div class="actions">
        <button type="button" id="admin-refresh">Refresh</button>
      </div>
    </header>
    <div class="stats">
      <div class="stat"><small>Total assets</small><strong>${health.total_assets}</strong></div>
      <div class="stat"><small>Tracked size</small><strong>${fmtSize(health.total_bytes)}</strong></div>
      <div class="stat"><small>Disk usage</small><strong>${fmtSize(health.disk_bytes)}</strong></div>
      <div class="stat"><small>Max upload size</small><strong>${fmtSize(health.max_bytes)}</strong></div>
    </div>
    <section class="panel">
      <div class="toolbar" style="justify-content:space-between">
        <h2>Storage health</h2>
        <button type="button" class="${orphans ? 'danger' : ''}" id="cleanup-btn" ${orphans ? '' : 'disabled'}>Clean up orphans (${orphans})</button>
      </div>
      <div class="form-grid" style="margin-bottom:16px">
        <div><small>Missing files (DB row without file)</small><p>${health.missing_files.length ? health.missing_files.map(x => esc(x.filename)).join(', ') : 'None'}</p></div>
        <div><small>Untracked files (file without DB row)</small><p>${health.untracked_files.length ? health.untracked_files.map(x => `${esc(x.filename)} (${fmtSize(x.size)})`).join(', ') : 'None'}</p></div>
      </div>
      <div class="tags">${Object.entries(health.by_category).map(([k, v]) => `<span class="tag">${esc(catLabels[k] || k)}: ${v.count} (${fmtSize(v.bytes)})</span>`).join('')}</div>
    </section>
    <section class="panel">
      <h2>Audit log</h2>
      ${audit.length ? `<div class="table-wrap"><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Asset</th><th>Details</th></tr></thead><tbody>${audit.map(r => `<tr><td>${esc(fmtDate(r.at))}</td><td>${memberChip(r.actor)}</td><td><span class="badge">${esc(r.action)}</span></td><td><small>${esc(r.asset_id)}</small></td><td><small>${esc(typeof r.detail === 'string' ? r.detail : JSON.stringify(r.detail))}</small></td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No asset activity recorded yet.</div>'}
    </section>
  `;
  $('#admin-refresh').onclick = renderAdmin;
  $('#cleanup-btn').onclick = async () => {
    const ok = await openModal('Clean up storage orphans?', `Remove ${health.missing_files.length} broken database record(s) and ${health.untracked_files.length} untracked file(s) from disk?`, '');
    if (!ok) return;
    try {
      const res = await api('admin/cleanup', {});
      note(`Cleaned up ${res.removed_rows} DB record(s) and ${res.removed_files} file(s).`);
      await renderAdmin();
    } catch (err) {
      note(err.message, true);
    }
  };
}

async function route() {
  const page = location.hash.slice(1) || 'library';
  document.querySelectorAll('nav a').forEach(a => a.classList.toggle('active', a.hash === '#' + page));
  note('');
  try {
    if (page === 'admin') {
      await renderAdmin();
    } else {
      renderLibraryShell();
      await loadAssets();
    }
  } catch (err) {
    note(err.message, true);
  }
}

$('#logout').onclick = async () => {
  await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf } });
  location.reload();
};
window.addEventListener('hashchange', route);
$('#viewer')?.addEventListener('click', ev => { if (ev.target === $('#viewer')) $('#viewer').close(); });
window.addEventListener('keydown', ev => {
  const viewer = $('#viewer');
  if (!viewer?.open || $('#modal')?.open) return;
  if (ev.key === 'ArrowLeft') { ev.preventDefault(); $('#viewer-prev')?.click(); }
  else if (ev.key === 'ArrowRight') { ev.preventDefault(); $('#viewer-next')?.click(); }
});

try {
  const [sess, ident] = await Promise.all([
    api('session'),
    fetch('/_identity/session', { credentials: 'same-origin' }).then(r => r.json()),
  ]);
  session = sess;
  csrf = ident.csrf;
  if ($('#assets-admin-link')) $('#assets-admin-link').hidden = !session.roles?.includes('admin');
  await route();
} catch (err) {
  note(err.message, true);
}
