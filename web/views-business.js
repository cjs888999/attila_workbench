(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  function businessState() {
    if (!S.business) {
      S.business = { types: null, typeId: null, key: null, q: '', items: [], total: 0, offset: 0, loading: false, detail: null, projectId: null, projects: null, projectInfo: null, campaign: null, campaigns: null };
    }
    return S.business;
  }

  V.business = async (root) => {
    const b = businessState();
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('业务对象', '业务对象', '');
      root.innerHTML = AP.dataViews.noSnapshotHtml();
      return;
    }
    if (b.typeId && b.key) {
      await renderDetail(root, b);
    } else if (b.typeId) {
      await renderList(root, b);
    } else {
      await renderTypes(root, b);
    }
  };

  async function renderTypes(root, b) {
    AP.setHeader('业务对象', '业务对象', '用表关系把数据组织成兵种、建筑、技能等业务对象，并逐字段展示来源。');
    root.innerHTML = '<div class="empty-state">加载业务对象定义…</div>';
    try {
      const data = await AP.get('/api/object-types');
      if (S.view !== 'business' || b.typeId) return;
      b.types = data.items || [];
      const nav = AP.$('#nav-objects');
      if (nav) nav.textContent = String(b.types.length);
      root.innerHTML = `
        <div class="notice" style="margin-bottom:14px">
          业务对象由 <span class="code">meta/business_objects.json</span> 定义。字段来源沿关系注册表解析：直接列显示主行来源；loc 字段显示命中的 loc key 和 pack；沿关系字段显示目标行来源。派系、建筑链、建筑等级支持按建筑可用性互相反查，关联项可直接跳转到对应业务对象。
        </div>
        <div class="grid-cards object-grid">
          ${b.types.map((t) => `<button class="card object-card" data-object-type="${esc(t.id)}">
            <div class="object-card-kicker mono">${esc(t.id)}</div>
            <div class="object-card-title">${esc(t.name_zh || t.id)}</div>
            <div class="object-card-en">${esc(t.name_en || '')}</div>
            <div class="object-card-desc">${esc(t.description || '')}</div>
            <div class="object-card-foot"><span class="tag mono">${esc(t.primary_table)}</span><span class="muted small">${AP.fmtCount(t.count)} 条</span></div>
          </button>`).join('')}
        </div>`;
      AP.$$('[data-object-type]', root).forEach((btn) => {
        btn.addEventListener('click', async () => {
          b.typeId = btn.dataset.objectType;
          b.key = null;
          b.detail = null;
          b.q = '';
          b.items = [];
          b.total = 0;
          b.offset = 0;
          await AP.renderView();
        });
      });
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  async function ensureTypes(b) {
    if (b.types) return b.types;
    const data = await AP.get('/api/object-types');
    b.types = data.items || [];
    return b.types;
  }

  async function loadProjectOptions(b) {
    try {
      const data = await AP.get('/api/projects');
      b.projects = data.items || [];
    } catch (e) {
      b.projects = b.projects || [];
    }
    if (b.projectId && !(b.projects || []).some((item) => item.id === b.projectId)) {
      b.projectId = null;
      b.projectInfo = null;
    }
    return b.projects || [];
  }

  function projectSelectHtml(b) {
    const projects = b.projects || [];
    return `<label class="small muted" for="biz-project" style="align-self:center">项目视角</label>
      <select id="biz-project" class="input" style="max-width:420px" title="选择工程后显示基线与启用层叠加后的生效值和来源">
        <option value="">游戏当前生效快照</option>
        ${projects.map((p) => `<option value="${esc(p.id)}" ${p.id === b.projectId ? 'selected' : ''}>${esc(p.name)} · 修订 ${esc(p.revision)}</option>`).join('')}
      </select>`;
  }

  function bindProjectSelect(root, b) {
    const select = root.querySelector('#biz-project');
    if (!select) return;
    select.addEventListener('change', async () => {
      b.projectId = select.value || null;
      b.projectInfo = null;
      b.detail = null;
      b.items = [];
      b.total = 0;
      b.offset = 0;
      await AP.renderView();
    });
  }

  function campaignSelectHtml(detail) {
    const b = businessState();
    const campaigns = detail.campaigns || [];
    if (!campaigns.length) return '';
    const current = b.campaign || detail.campaign || campaigns[0].key;
    const options = campaigns.map((item) => `<option value="${esc(item.key)}" ${item.key === current ? 'selected' : ''}>${esc(item.display || item.key)} · ${esc(item.key)}</option>`).join('');
    return `<label class="small muted" for="biz-campaign" style="align-self:center">建筑可用性战役</label>
      <select id="biz-campaign" class="input" style="max-width:300px" title="切换派系/建筑链/建筑可用性反查使用的战役">${options}</select>`;
  }

  function bindCampaignSelect(root, b) {
    const select = root.querySelector('#biz-campaign');
    if (!select) return;
    select.addEventListener('change', async () => {
      b.campaign = select.value || null;
      b.detail = null;
      await AP.renderView();
    });
  }

  async function openBusinessObject(typeId, key) {
    if (!typeId || !key) return;
    const b = businessState();
    b.typeId = typeId;
    b.key = key;
    b.detail = null;
    b.q = '';
    b.items = [];
    b.total = 0;
    b.offset = 0;
    await AP.renderView();
  }

  async function renderList(root, b) {
    let types;
    try {
      types = await ensureTypes(b);
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      return;
    }
    const type = types.find((t) => t.id === b.typeId) || { id: b.typeId, name_zh: b.typeId, description: '' };
    await loadProjectOptions(b);
    const project = (b.projects || []).find((p) => p.id === b.projectId);
    const viewLabel = b.projectId
      ? `工程视角：${project ? `${project.name}（修订 ${project.revision}）` : b.projectId}`
      : '快照视角';
    AP.setHeader('业务对象', type.name_zh || type.id, `${type.description || ''}${type.description ? ' · ' : ''}${viewLabel}`);
    root.innerHTML = `
      <button class="back-link" id="biz-back-types">← 返回业务对象</button>
      <div class="toolbar">
        ${projectSelectHtml(b)}
        <span class="faint small">选择工程后显示基线与启用层叠加后的生效值和来源。</span>
      </div>
      <div class="toolbar">
        <input id="biz-search" class="input" placeholder="按名称或 key 搜索…" autocomplete="off">
        <span class="spacer"></span>
        <span id="biz-total" class="muted small"></span>
      </div>
      <div id="biz-list"></div>`;
    const search = root.querySelector('#biz-search');
    search.value = b.q || '';
    search.addEventListener('input', AP.debounce(() => {
      b.q = search.value.trim();
      loadBusinessList(root, b, true);
    }, 250));
    root.querySelector('#biz-back-types').addEventListener('click', async () => {
      b.typeId = null;
      b.key = null;
      b.q = '';
      b.items = [];
      b.total = 0;
      b.offset = 0;
      b.detail = null;
      b.projectId = null;
      b.projectInfo = null;
      await AP.renderView();
    });
    bindProjectSelect(root, b);
    const holder = root.querySelector('#biz-list');
    holder.addEventListener('click', async (ev) => {
      const row = ev.target.closest('tr[data-biz-key]');
      if (row) {
        b.key = row.dataset.bizKey;
        b.detail = null;
        await AP.renderView();
        return;
      }
      const more = ev.target.closest('#biz-load-more');
      if (more) loadBusinessList(root, b, false);
    });
    await loadBusinessList(root, b, true);
  }

  async function loadBusinessList(root, b, reset) {
    if (b.loading) return;
    b.loading = true;
    if (reset) { b.offset = 0; b.items = []; }
    const holder = root.querySelector('#biz-list');
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载中…</div>';
    try {
      const data = await AP.get('/api/objects' + AP.query({
        type: b.typeId, q: b.q, limit: 100, offset: b.offset,
        project_id: b.projectId || undefined,
      }));
      if (S.view !== 'business' || b.typeId === null || b.key) return;
      b.total = data.total;
      b.projectInfo = data.project || null;
      b.items = b.items.concat(data.items);
      b.offset = b.items.length;
      renderBusinessItems(root, b);
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      b.loading = false;
    }
  }

  function renderBusinessItems(root, b) {
    const holder = root.querySelector('#biz-list');
    const total = root.querySelector('#biz-total');
    if (total) total.textContent = `${AP.fmtCount(b.total)} 条`;
    if (!holder) return;
    const rows = b.items.map((item) => `<tr class="clickable" data-biz-key="${esc(item.key)}">
      <td>${esc(item.display)}</td>
      <td class="mono small" style="word-break:break-word">${esc(item.key)}</td>
      <td>${AP.renderSource(item.source)}</td>
    </tr>`).join('');
    holder.innerHTML = `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>显示名</th><th>key</th><th>来源</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="muted">没有匹配的对象。</td></tr>'}</tbody>
    </table></div>
    ${b.items.length < b.total ? '<div style="margin-top:12px"><button class="btn" id="biz-load-more">加载更多</button></div>' : ''}`;
  }

  function fieldHtml(f) {
    const val = f.found && f.value !== null && f.value !== undefined
      ? esc(AP.fmtVal(f.value))
      : '<span class="null">—</span>';
    const extras = [];
    if (f.source) extras.push(`<div class="object-field-source">${AP.renderSource(f.source)}</div>`);
    if (f.loc_key) extras.push(`<div class="faint small mono">loc key: ${esc(f.loc_key)}</div>`);
    if (f.fallback_used) extras.push('<span class="tag modified">使用回退字段</span>');
    if (f.relation) extras.push(`<div class="faint small mono">relation: ${esc(f.relation)}</div>`);
    if (f.candidates && f.candidates.length > 1) {
      extras.push(`<details><summary class="faint small" style="cursor:pointer">查看候选 loc key</summary><div class="small mono" style="margin-top:6px">${f.candidates.map((c) =>
        `<div>${c.found ? '✓' : '×'} ${esc(c.key)}${c.found ? '' : ' <span class="faint">(候选模板：' + esc(c.template) + ')</span>'}</div>`).join('')}</div></details>`);
    }
    if (f.inputs && f.inputs.length) {
      extras.push(`<details><summary class="faint small" style="cursor:pointer">输入字段与来源（${f.inputs.length}）</summary><div class="small" style="margin-top:6px">${f.inputs.map((input) =>
        `<div style="margin-top:4px"><span class="muted">${esc(input.label || '')}：</span>${input.value === null || input.value === undefined ? '—' : esc(AP.fmtVal(input.value))}${input.source ? ' ' + AP.renderSource(input.source) : ''}${input.error ? ' <span class="danger small">' + esc(input.error) + '</span>' : ''}</div>`).join('')}</div></details>`);
    }
    if (f.items && f.items.length) {
      extras.push(`<details><summary class="faint small" style="cursor:pointer">关联行（${AP.fmtCount(f.items.length)}${f.total !== null && f.total !== undefined && f.total > f.items.length ? ' / ' + AP.fmtCount(f.total) : ''}）</summary><div class="small" style="margin-top:6px">${f.items.map((item) =>
        `<div style="margin-top:4px"><span>${esc(item.display || item.key)}</span> ${AP.renderSource(item.source)}</div>`).join('')}${f.truncated ? '<div class="faint small" style="margin-top:4px">只显示前 ' + AP.fmtCount(f.items.length) + ' 条，共 ' + AP.fmtCount(f.total) + ' 条。</div>' : ''}</div></details>`);
    }
    if (f.error) extras.push(`<div class="small danger">${esc(f.error)}</div>`);
    const editBtn = f.edit && f.edit.editable
      ? `<div class="object-field-edit"><button class="btn btn-sm" data-biz-edit-field="${esc(f.id)}" title="写入所选工程的启用变更层；需要先在工程页创建工程并启用变更层">编辑到工程</button></div>`
      : '';
    return `<div class="object-field">
      <div class="object-field-label"><span>${esc(f.name_zh || f.id)}</span>${f.name_en ? `<span class="faint small">${esc(f.name_en)}</span>` : ''}</div>
      <div class="object-field-value">${val}</div>
      ${extras.join('')}
      ${editBtn}
    </div>`;
  }

  function sectionHtml(s) {
    const cols = s.columns || [];
    const sources = uniqueSources(s.items || []);
    const rows = s.items.map((item) => {
      const rawBtn = `<button class="btn btn-sm btn-ghost" data-biz-row="${esc(s.id)}" data-biz-row-key="${esc(item.key)}" title="查看原始表行">${item.target_object ? '原始' : esc(item.display || item.key)}</button>`;
      const openBtn = item.target_object
        ? `<button class="btn btn-sm btn-ghost" data-biz-target-object="${esc(item.target_object)}" data-biz-target-key="${esc(item.key)}" title="打开业务对象">${esc(item.display || item.key)}</button>`
        : '';
      return `<tr>
      <td><span style="display:inline-flex;gap:4px;flex-wrap:wrap;align-items:center">${openBtn}${rawBtn}</span></td>
      ${cols.map((c) => {
        const v = item.data ? item.data[c] : undefined;
        const t = AP.fmtVal(v);
        return `<td class="cell" title="${esc(t)}"><span>${v === null || v === undefined ? '' : esc(t)}</span></td>`;
      }).join('')}
      <td>${AP.renderSource(item.source)}</td>
    </tr>`;
    }).join('');
    return `<div class="card panel section-card">
      <div class="section-head">
        <div><h3 class="section-title">${esc(s.name_zh || s.id)} <span class="muted small">${AP.fmtCount(s.total)} 条</span>${s.derived ? ' <span class="tag mono">推导</span>' : ''}</h3>
          <div class="section-sub">${esc(s.name_en || '')}${s.relation ? ' · relation: ' + esc(s.relation) : ''}</div></div>
      </div>
      ${sourceSummaryHtml(sources, '来源汇总')}
      ${s.note ? `<div class="faint small" style="margin:0 0 8px 0">${esc(s.note)}</div>` : ''}
      ${s.error ? `<div class="notice error" style="margin-bottom:8px">${esc(s.error)}</div>` : ''}
      ${s.items.length ? `<div class="table-wrap"><table class="sys-table">
        <thead><tr><th>显示</th>${cols.map((c) => `<th class="mono">${esc(c)}</th>`).join('')}<th>来源</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>` : '<div class="muted small">没有关联行。</div>'}
      ${s.truncated ? `<div class="faint small" style="margin-top:8px">只显示前 ${AP.fmtCount(s.items.length)} 条，共 ${AP.fmtCount(s.total)} 条。</div>` : ''}
    </div>`;
  }

  function uniqueSources(items) {
    const seen = new Set();
    const out = [];
    const add = (source) => {
      if (!source) return;
      const key = [source.pack, source.kind, source.file, source.layer_id, source.is_datacore ? 1 : 0].join('|');
      if (seen.has(key)) return;
      seen.add(key);
      out.push(source);
    };
    for (const item of items || []) {
      if (!item) continue;
      add(item.source);
      for (const input of item.inputs || []) add(input.source);
      for (const child of item.items || []) add(child.source);
    }
    return out;
  }

  function sourceSummaryHtml(sources, label) {
    if (!sources.length) return '';
    const packs = [];
    const seenPacks = new Set();
    for (const source of sources) {
      const key = `${source.pack}|${source.kind || ''}`;
      if (seenPacks.has(key)) continue;
      seenPacks.add(key);
      packs.push(source);
    }
    const badges = packs.map((source) => AP.packBadge(source.pack, source.kind)).join(' ');
    return `<div class="source-line" style="margin:4px 0 8px 0"><span class="faint small">${esc(label)}：</span>${badges}<span class="faint small">（${AP.fmtCount(packs.length)} 个 pack / ${AP.fmtCount(sources.length)} 个来源项）</span></div>`;
  }

  async function renderDetail(root, b) {
    root.innerHTML = '<div class="empty-state">加载业务对象…</div>';
    await loadProjectOptions(b);
    let detail;
    try {
      detail = await AP.get('/api/object' + AP.query({
        type: b.typeId, key: b.key, project_id: b.projectId || undefined,
        campaign: b.campaign || undefined,
      }));
    } catch (e) {
      root.innerHTML = `<button class="back-link" id="biz-detail-back">← 返回列表</button>
        <div class="toolbar">${projectSelectHtml(b)}<span class="faint small">选择工程后显示基线与启用层叠加后的生效值和来源。</span></div>
        <div class="notice error">${esc(e.message)}</div>`;
      bindProjectSelect(root, b);
      const back = root.querySelector('#biz-detail-back');
      if (back) back.addEventListener('click', async () => { b.key = null; await AP.renderView(); });
      return;
    }
    if (S.view !== 'business' || b.typeId === null || !b.key) return;
    b.detail = detail;
    b.projectInfo = detail.project || null;
    if (detail.campaign) {
      b.campaign = detail.campaign;
      b.campaigns = detail.campaigns || b.campaigns;
    }
    const type = detail.type || {};
    const fieldSources = uniqueSources(detail.fields || []);
    const project = b.projectInfo || (b.projects || []).find((p) => p.id === b.projectId);
    const viewLabel = b.projectId
      ? `工程视角：${project ? `${project.name}（修订 ${project.revision}）` : b.projectId}`
      : '快照视角';
    AP.setHeader('业务对象', detail.display || detail.key, `${type.name_zh || b.typeId} · ${detail.key} · ${viewLabel}`);
    root.innerHTML = `
      <button class="back-link" id="biz-detail-back">← 返回${esc(type.name_zh || '列表')}</button>
      <div class="toolbar">
        ${projectSelectHtml(b)}
        ${campaignSelectHtml(detail)}
        <span class="faint small">${b.projectId ? '显示工程基线与启用层叠加后的值和来源；未改动字段仍显示原 pack。' : '当前显示游戏生效快照；选择工程可查看工程改动后的值和来源。'}</span>
      </div>
      <div class="detail-head">
        <div class="detail-keyline">
          <span class="code">${esc(b.typeId)}</span>
          <span class="faint">key: ${esc(detail.key)}</span>
          <span class="source-line">${AP.renderSource(detail.source, { layer: true })}</span>
        </div>
      </div>
      <div class="card panel">
        <div class="section-head">
          <div><h3 class="section-title">业务字段</h3><div class="section-sub">每个字段都显示实际来源；loc 字段显示命中的 key，沿关系字段显示目标行来源。带「编辑到工程」的字段会映射到具体表/行/列或 loc key；编辑前需要先在工程页创建工程并启用变更层。</div></div>
        </div>
        ${sourceSummaryHtml(fieldSources, '字段来源汇总')}
        <div class="object-fields">${(detail.fields || []).map(fieldHtml).join('')}</div>
      </div>
      <div class="stack" style="margin-top:14px">
        ${(detail.sections || []).map(sectionHtml).join('')}
      </div>
      <details class="card panel" id="biz-used-by-details" style="margin-top:14px">
        <summary class="small muted" id="biz-used-by-summary" style="cursor:pointer">被谁使用（反向引用，展开加载）</summary>
        <div id="biz-used-by" style="margin-top:8px"></div>
      </details>
      <details class="card panel" style="margin-top:14px">
        <summary class="small muted" style="cursor:pointer">查看主表原始数据（JSON）</summary>
        <pre class="code-block" style="margin-top:8px">${esc(JSON.stringify(detail.raw || {}, null, 2))}</pre>
      </details>`;
    const back = root.querySelector('#biz-detail-back');
    if (back) back.addEventListener('click', async () => {
      b.key = null;
      b.detail = null;
      await AP.renderView();
    });
    bindProjectSelect(root, b);
    bindCampaignSelect(root, b);
    AP.$$('[data-biz-edit-field]', root).forEach((btn) => {
      btn.addEventListener('click', () => {
        const field = (detail.fields || []).find((f) => f.id === btn.dataset.bizEditField);
        if (field) openBusinessEditModal(detail, field);
      });
    });
    AP.$$('[data-biz-row]', root).forEach((btn) => {
      btn.addEventListener('click', () => {
        const section = (detail.sections || []).find((item) => item.id === btn.dataset.bizRow);
        const item = section && (section.items || []).find((row) => row.key === btn.dataset.bizRowKey);
        if (!section || !item || !AP.dataViews || !AP.dataViews.openRow) return;
        AP.dataViews.openRow(section.table, {
          row_key: item.key, data: item.data || {}, source: item.source,
        });
      });
    });
    AP.$$('[data-biz-target-object]', root).forEach((btn) => {
      btn.addEventListener('click', () => {
        openBusinessObject(btn.dataset.bizTargetObject, btn.dataset.bizTargetKey);
      });
    });
    const usedDetails = root.querySelector('#biz-used-by-details');
    const usedBox = root.querySelector('#biz-used-by');
    let usedLoaded = false;
    if (usedDetails && usedBox) {
      usedDetails.addEventListener('toggle', async () => {
        if (!usedDetails.open || usedLoaded) return;
        usedLoaded = true;
        usedBox.innerHTML = '正在读取…';
        try {
          const primaryTable = (detail.type || {}).primary_table;
          if (!primaryTable) throw new Error('业务对象没有主表');
          const impact = await AP.get('/api/table/impact' + AP.query({
            name: primaryTable, row_key: detail.key, limit: 50,
          }));
          if (S.view !== 'business' || b.detail !== detail) return;
          usedBox.innerHTML = AP.dataViews.impactHtml(impact);
          const summary = root.querySelector('#biz-used-by-summary');
          if (summary) summary.textContent = `被谁使用（反向引用） · ${AP.fmtCount(impact.total_rows || 0)} 行 / ${AP.fmtCount(impact.relation_count || 0)} 个关系`;
        } catch (e) {
          usedLoaded = false;
          usedBox.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
        }
      });
    }
  }

  function mappingText(edit) {
    if (!edit) return '';
    if (edit.kind === 'db') {
      return `落点：${edit.table || '?'} / ${edit.row_key || '?'} / ${edit.column || '?'}`;
    }
    if (edit.kind === 'loc') {
      const part = edit.part ? `（片段 ${edit.part.index}，分隔符 ${JSON.stringify(edit.part.separator)}）` : '';
      return `落点：loc key ${edit.loc_key || '?'}${part}`;
    }
    return edit.reason || '';
  }

  async function openBusinessEditModal(detail, field) {
    const edit = field.edit || {};
    if (!edit.editable) {
      AP.toast('该字段当前不可编辑：' + (edit.reason || '没有可编辑映射'), 'error');
      return;
    }
    let projects;
    try {
      projects = (await AP.get('/api/projects')).items || [];
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    projects = projects.filter((p) => !p.error);
    if (!projects.length) {
      AP.toast('还没有工程文件。请先在工程页新建工程和变更层，再回来编辑。', 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    let details;
    try {
      details = await Promise.all(projects.map((p) => AP.get('/api/project' + AP.query({ id: p.id }))));
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    const withLayers = details.filter((d) => (d.layers || []).some((l) => l.enabled && !l.reverted_at));
    const usable = withLayers.filter((d) => !(d.drift && d.drift.drifted));
    if (!usable.length) {
      const msg = withLayers.length
        ? '选中工程存在基线漂移，不能从只读业务页写入。请先到工程页处理基线。'
        : '已有工程里没有启用中的变更层。请先在工程页创建或启用一个层。';
      AP.toast(msg, 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    const byId = {};
    usable.forEach((d) => { byId[d.id] = d; });
    const projectOpts = usable.map((d) => `<option value="${esc(d.id)}">${esc(d.name)} · ${esc(d.output_pack_name)}</option>`).join('');
    function layerOpts(projectId) {
      const d = byId[projectId];
      return (d.layers || []).filter((l) => l.enabled && !l.reverted_at)
        .map((l) => `<option value="${l.id}">层 ${l.id} · ${esc(l.name)}</option>`).join('');
    }
    const valueStr = AP.fmtVal(field.value === null || field.value === undefined ? '' : field.value);
    const useTextarea = typeof field.value === 'string' && valueStr.length > 80;
    const valueInput = useTextarea
      ? `<textarea id="biz-edit-value" class="input">${esc(valueStr)}</textarea>`
      : `<input id="biz-edit-value" class="input" value="${esc(valueStr)}" autocomplete="off">`;
    const mapping = mappingText(edit);
    const modal = AP.showModal({
      title: '编辑业务字段到工程',
      subtitle: `${detail.type.name_zh || detail.type.id} · ${detail.key} · ${field.name_zh || field.id}`,
      wide: true,
      html: `<div class="notice" style="margin-bottom:12px">当前值来自快照；保存后只写入工程变更层，不会立刻改变本业务页显示的只读快照。请到工程页预览并导出。</div>
        <div class="form-grid">
          <div class="field"><label class="field-label">工程</label><select id="biz-edit-project" class="input">${projectOpts}</select></div>
          <div class="field"><label class="field-label">变更层</label><select id="biz-edit-layer" class="input">${layerOpts(usable[0].id)}</select></div>
          <div class="field wide"><label class="field-label">新值</label>${valueInput}
            <div class="field-hint">${esc(mapping)}</div>
          </div>
        </div>`,
      actions: [
        { label: '取消' },
        {
          label: '加入工程', primary: true,
          onClick: async (close) => {
            const projectId = modal.body.querySelector('#biz-edit-project').value;
            const layerId = Number(modal.body.querySelector('#biz-edit-layer').value);
            const newValue = modal.body.querySelector('#biz-edit-value').value;
            const layerSel = modal.body.querySelector('#biz-edit-layer');
            const layerLabel = layerSel.options[layerSel.selectedIndex] ? layerSel.options[layerSel.selectedIndex].textContent : '';
            const res = await AP.post('/api/object/change', {
              project_id: projectId, layer_id: layerId, type: S.business.typeId,
              key: S.business.key, field_id: field.id, new_value: newValue,
            });
            close();
            S.business.projectId = projectId || null;
            S.business.projectInfo = null;
            S.business.detail = null;
            await AP.renderView();
            AP.toast('已加入工程：' + layerLabel, 'success', {
              ms: 7000,
              action: { label: '打开工程', onClick: () => { AP.openProject(res.project_id || projectId); } },
            });
          },
        },
      ],
    });
    const projSel = modal.body.querySelector('#biz-edit-project');
    const layerSel = modal.body.querySelector('#biz-edit-layer');
    projSel.addEventListener('change', () => { layerSel.innerHTML = layerOpts(projSel.value); });
  }
})();
