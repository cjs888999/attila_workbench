(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;
  const uiText = (text) => (AP.i18n ? AP.i18n.t(text) : text);
  const isEnglish = () => !!(AP.i18n && AP.i18n.lang === 'en');
  function typeLabel(type) {
    return isEnglish()
      ? (type.name_en || type.name_zh || type.id || '')
      : (type.name_zh || type.id || '');
  }
  function viewLabelFor(session, layer) {
    if (session.open_project_id && session.project) {
      if (isEnglish()) {
        return `Project view: ${session.project.name} (revision ${session.project.revision})${layer ? ` · Current layer: ${layer.name}` : ' · No current layer selected'}`;
      }
      return `工程视角：${session.project.name}（修订 ${session.project.revision}）${layer ? ` · 当前层：${layer.name}` : ' · 未选择当前层'}`;
    }
    return isEnglish() ? 'Snapshot view' : '快照视角';
  }
  function labelPair(item, fallback = '') {
    const zh = item && item.name_zh ? String(item.name_zh) : '';
    const en = item && item.name_en ? String(item.name_en) : '';
    const id = item && item.id ? String(item.id) : '';
    if (isEnglish()) {
      return { primary: en || zh || id || fallback, secondary: '' };
    }
    return { primary: zh || id || fallback, secondary: en };
  }

  const ACTION_TAG_LABELS = {
    spear: '矛', sword: '剑', axe: '斧', lance: '骑枪', pike: '长枪', falx: '弯刀',
    bow: '弓', longbow: '长弓', reflex_bow: '反曲弓', composite_bow: '复合弓',
    crossbow: '弩', javelin: '标枪', sling: '投石索', shield: '盾',
    horse: '马', camel: '骆驼', elephant: '象', unarmed: '徒手',
  };

  function businessState() {
    if (!S.business) {
      S.business = { types: null, typeId: null, key: null, q: '', items: [], total: 0, offset: 0, loading: false, detail: null, projectId: null, projects: null, projectInfo: null, campaign: null, campaigns: null };
    }
    return S.business;
  }

  V.business = async (root) => {
    const b = businessState();
    try { await AP.refreshProjectSession(); } catch (_) { /* session state is optional for read-only */ }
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
            <div class="object-card-title">${esc(typeLabel(t))}</div>
            <div class="object-card-en">${esc(isEnglish() ? '' : (t.name_en || ''))}</div>
            <div class="object-card-desc">${esc(uiText(t.description || ''))}</div>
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
    AP.pushReturnState();
    const b = businessState();
    b.typeId = typeId;
    b.key = key;
    b.detail = null;
    b.modelRowKey = null;
    b.modelPending = [];
    b.modelApplyAll = false;
    b.mountModelState = null;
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
    const session = S.session || {};
    const sessionReady = !!session.edit_ready;
    const layer = session.open_project_id && session.layers
      ? (session.layers.find((item) => item.id === session.current_layer_id) || null) : null;
    const viewLabel = viewLabelFor(session, layer);
    AP.setHeader('业务对象', typeLabel(type), `${uiText(type.description || '')}${type.description ? ' · ' : ''}${viewLabel}`);
    root.innerHTML = `
      <button class="back-link" id="biz-back-types">← 返回业务对象</button>
      <div class="toolbar">
        <span class="faint small">${esc(viewLabel)}。工程由工程页统一开启；本页会自动显示「快照 + 当前工程」的生效数据。</span>
        <span class="spacer"></span>
        <button class="btn btn-sm" data-nav="projects">工程页</button>
      </div>
      ${editBlockerNoticeHtml()}
      <div class="toolbar">
        <input id="biz-search" class="input" placeholder="按名称或 key 搜索…" autocomplete="off">
        <span class="spacer"></span>
        <span id="biz-total" class="muted small"></span>
        ${b.typeId === 'units' ? `<button class="btn btn-sm" id="biz-create-unit" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '填写完整兵种数据并从模板兵种复用模型/单位卡' : '请先在工程页开启工程并选择当前编辑层'}">新建兵种</button>` : ''}
        <button class="btn btn-sm btn-primary" id="biz-add" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? (b.typeId === 'effects' ? '新增效果及实际效果' : '新增一条主表记录') : '请先在工程页开启工程并选择当前编辑层'}">新增</button>
        <button class="btn btn-sm" id="biz-export-list" title="按当前搜索条件导出全部匹配记录">导出 Excel</button>
      </div>
      <div id="biz-list"></div>`;
    const search = root.querySelector('#biz-search');
    search.value = b.q || '';
    search.addEventListener('input', AP.debounce(() => {
      b.q = search.value.trim();
      loadBusinessList(root, b, true);
    }, 250));
    const exportList = root.querySelector('#biz-export-list');
    exportList.addEventListener('click', async () => {
      const label = exportList.textContent;
      exportList.disabled = true;
      exportList.textContent = '导出中…';
      try {
        await AP.download('/api/object/export', {
          type: b.typeId, q: b.q, include_sections: false,
        }, `${b.typeId}.xlsx`);
        AP.toast('已导出 Excel', 'success');
      } catch (e) {
        AP.toast(e.message, 'error');
      } finally {
        exportList.disabled = false;
        exportList.textContent = label;
      }
    });
    const addButton = root.querySelector('#biz-add');
    if (addButton) addButton.addEventListener('click', () => openRowFormModal(b.typeId, null, 'add'));
    const createUnitButton = root.querySelector('#biz-create-unit');
    if (createUnitButton) createUnitButton.addEventListener('click', () => openUnitCreateModal());
    root.querySelector('#biz-back-types').addEventListener('click', async () => {
      b.typeId = null;
      b.key = null;
      b.q = '';
      b.items = [];
      b.total = 0;
      b.offset = 0;
      b.detail = null;
      b.mountModelState = null;
      await AP.renderView();
    });
    const holder = root.querySelector('#biz-list');
    holder.addEventListener('click', async (ev) => {
      const clone = ev.target.closest('[data-biz-clone]');
      if (clone) {
        if (clone.disabled) return;
        await openRowFormModal(b.typeId, clone.dataset.bizClone, 'clone');
        return;
      }
      const row = ev.target.closest('tr[data-biz-key]');
      if (row) {
        AP.pushReturnState();
        b.key = row.dataset.bizKey;
        b.detail = null;
        b.modelRowKey = null;
        b.modelPending = [];
        b.modelApplyAll = false;
        b.mountModelState = null;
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
      }));
      if (S.view !== 'business' || b.typeId === null || b.key) return;
      b.total = data.total;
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
    const sessionReady = !!(S.session && S.session.edit_ready);
    const rows = b.items.map((item) => `<tr class="clickable" data-biz-key="${esc(item.key)}">
      <td>${esc(item.display)}</td>
      <td class="mono small" style="word-break:break-word">${esc(item.key)}</td>
      <td>${AP.renderSource(item.source)}</td>
      <td><button class="btn btn-sm btn-ghost" data-biz-clone="${esc(item.key)}" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? (b.typeId === 'effects' ? '克隆这个效果（含语义和数值）' : '克隆这一行（只复制主表）') : '请先在工程页开启工程并选择当前编辑层'}">克隆</button></td>
    </tr>`).join('');
    holder.innerHTML = `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>显示名</th><th>key</th><th>来源</th><th>操作</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="4" class="muted">没有匹配的对象。</td></tr>'}</tbody>
    </table></div>
    ${b.items.length < b.total ? '<div style="margin-top:12px"><button class="btn" id="biz-load-more">加载更多</button></div>' : ''}`;
  }

  function fieldHtml(f) {
    const val = f.found && f.value !== null && f.value !== undefined
      ? esc(AP.fmtVal(f.value))
      : '<span class="null">—</span>';
    const valHtml = f.link_object && f.found && f.value !== null && f.value !== undefined && f.value !== ''
      ? `<button class="btn btn-sm btn-ghost" data-biz-field-link-object="${esc(f.link_object)}" data-biz-field-link-key="${esc(AP.fmtVal(f.link_key || f.raw || f.value))}" title="打开 ${esc(f.link_object)}">${val}</button>`
      : val;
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
    const sessionReady = !!(S.session && S.session.edit_ready);
    const editBtn = f.edit && f.edit.editable
      ? `<div class="object-field-edit"><button class="btn btn-sm" data-biz-edit-field="${esc(f.id)}" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '写入当前工程的当前编辑层' : '请先在工程页开启工程并选择当前编辑层'}">编辑到工程</button></div>`
      : '';
    const names = labelPair({ id: f.id, name_zh: f.name_zh, name_en: f.name_en }, f.id);
    return `<div class="object-field">
      <div class="object-field-label"><span>${esc(names.primary)}</span>${names.secondary ? `<span class="faint small">${esc(names.secondary)}</span>` : ''}</div>
      <div class="object-field-value">${valHtml}</div>
      ${extras.join('')}
      ${editBtn}
    </div>`;
  }

  function sectionHtml(s) {
    const cols = s.columns || [];
    const sources = uniqueSources(s.items || []);
    const sessionReady = !!(S.session && S.session.edit_ready);
    const edit = s.edit || null;
    const canUpdate = !!(edit && edit.update && edit.update.length);
    const canDelete = !!(edit && edit.delete);
    const canAdd = !!(edit && edit.add);
    const hasRowActions = canUpdate || canDelete;
    const rows = s.items.map((item) => {
      const rawBtn = `<button class="btn btn-sm btn-ghost" data-biz-row="${esc(s.id)}" data-biz-row-key="${esc(item.key)}" title="查看原始表行">${item.target_object ? '原始' : esc(item.display || item.key)}</button>`;
      const openBtn = item.target_object
        ? `<button class="btn btn-sm btn-ghost" data-biz-target-object="${esc(item.target_object)}" data-biz-target-key="${esc(item.target_key || item.key)}" title="打开业务对象">${esc(item.display || item.key)}</button>`
        : '';
      return `<tr>
      <td><span style="display:inline-flex;gap:4px;flex-wrap:wrap;align-items:center">${openBtn}${rawBtn}</span></td>
      ${cols.map((c) => {
        const v = item.data ? item.data[c] : undefined;
        const t = AP.fmtVal(v);
        return `<td class="cell" title="${esc(t)}"><span>${v === null || v === undefined ? '' : esc(t)}</span></td>`;
      }).join('')}
      <td>${AP.renderSource(item.source)}</td>
      ${hasRowActions ? `<td><span style="display:inline-flex;gap:4px;flex-wrap:wrap">
        ${canUpdate ? `<button class="btn btn-sm" data-biz-section-update="${esc(s.id)}" data-biz-section-row="${esc(item.key)}" ${sessionReady ? '' : 'disabled'}>编辑</button>` : ''}
        ${canDelete ? `<button class="btn btn-sm btn-danger" data-biz-section-delete="${esc(s.id)}" data-biz-section-row="${esc(item.key)}" ${sessionReady ? '' : 'disabled'}>删除</button>` : ''}
      </span></td>` : ''}
    </tr>`;
    }).join('');
    const sectionNames = labelPair(s, s.id);
    return `<div class="card panel section-card">
      <div class="section-head">
        <div><h3 class="section-title">${esc(sectionNames.primary)} <span class="muted small">${AP.fmtCount(s.total)} 条</span>${s.derived ? ' <span class="tag mono">推导</span>' : ''}${edit ? ' <span class="tag schema">可编辑</span>' : ''}</h3>
          <div class="section-sub">${esc(sectionNames.secondary)}${s.relation ? ' · relation: ' + esc(s.relation) : ''}</div></div>
        <div class="toolbar" style="gap:6px">
          ${canAdd ? `<button class="btn btn-sm" data-biz-section-add="${esc(s.id)}" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '选择目标并新增到当前工程' : '请先在工程页开启工程并选择当前编辑层'}">新增</button>` : ''}
          ${s.add_action ? `<button class="btn btn-sm" data-biz-section-action="${esc(s.add_action)}" data-biz-section-id="${esc(s.id)}" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '打开操作弹窗' : '请先在工程页开启工程并选择当前编辑层'}">${esc(s.add_label || '操作')}</button>` : ''}
        </div>
      </div>
      ${sourceSummaryHtml(sources, '来源汇总')}
      ${s.note ? `<div class="faint small" style="margin:0 0 8px 0">${esc(s.note)}</div>` : ''}
      ${s.error ? `<div class="notice error" style="margin-bottom:8px">${esc(s.error)}</div>` : ''}
      ${s.items.length ? `<div class="table-wrap"><table class="sys-table">
        <thead><tr><th>显示</th>${cols.map((c) => `<th class="mono">${esc(c)}</th>`).join('')}<th>来源</th>${hasRowActions ? '<th>操作</th>' : ''}</tr></thead>
        <tbody>${rows}</tbody>
      </table></div>` : '<div class="muted small">没有关联行。</div>'}
      ${s.truncated ? `<div class="faint small" style="margin-top:8px">只显示前 ${AP.fmtCount(s.items.length)} 条，共 ${AP.fmtCount(s.total)} 条。</div>` : ''}
    </div>`;
  }

  function modelWeaponLabel(weapon) {
    const w = weapon || {};
    if (!w.type_key) return '';
    const name = w.weapon_name ? `（${w.weapon_name}）` : '';
    return `${w.type_label || w.type_key}${name}`;
  }

  function modelContextHtml(info) {
    const fields = ((info.context || {}).fields) || [];
    if (!fields.length) return '';
    return `<div class="model-context">${fields.map((field) => {
      const actionName = field.column === 'man_animation' ? String(field.value || '') : '';
      return `<span class="model-context-item"><span class="faint small">${esc(field.label || field.column || '')}</span>
        <span class="mono small">${esc(AP.fmtVal(field.display !== undefined ? field.display : field.value))}</span>
        ${actionName ? `<button class="btn btn-sm btn-ghost" data-action-open="${esc(actionName)}" title="打开动作详情">动作页</button>` : ''}</span>`;
    }).join('')}</div>`;
  }

  function modelWarningsHtml(warnings, emptyText) {
    const items = warnings || [];
    if (!items.length) return `<div class="faint small" style="margin-top:6px">${esc(emptyText || '未发现明显的模型 / 动作 / 卡片不一致。')}</div>`;
    return `<div class="model-warnings">${items.map((item) => (
      `<div class="notice warn small">${esc(item.message || item.code || '')}</div>`
    )).join('')}</div>`;
  }

  function modelWeaponSummaryHtml(model) {
    const summary = (model && model.weapon_summary) || [];
    if (!summary.length) return '<span class="faint small">未识别到武器部件。</span>';
    return summary.map((item) => {
      const names = (item.names || []).filter(Boolean).join('、');
      return `<span class="tag" title="${esc((item.slots || []).join(' / '))}">${esc(item.type_label || item.type_key || '')}${names ? '：' + esc(names) : ''}</span>`;
    }).join(' ');
  }

  function modelPendingList(b) {
    return Array.isArray(b && b.modelPending) ? b.modelPending : [];
  }

  function modelPendingKey(group) {
    return JSON.stringify(group.slot_path || []) + '|' + (group.kind || '') + '|' + (group.path || '');
  }

  function modelPendingFor(b, group) {
    const key = modelPendingKey(group);
    return modelPendingList(b).find((item) => item.key === key) || null;
  }

  function modelClearPending(b) {
    if (!b) return;
    b.modelPending = [];
    b.modelApplyAll = false;
  }

  function modelRemovePending(b, group) {
    if (!b) return;
    const key = modelPendingKey(group);
    b.modelPending = modelPendingList(b).filter((item) => item.key !== key);
  }

  function modelSetPending(b, group, selected) {
    if (!b) return;
    const key = modelPendingKey(group);
    const pending = modelPendingList(b).filter((item) => item.key !== key);
    if (!selected || selected.path === group.path) {
      b.modelPending = pending;
      return;
    }
    b.modelPending = pending.concat([{
      key,
      slot_path: group.slot_path || [],
      kind: group.kind || 'vmd',
      old_path: group.path || '',
      new_path: selected.path,
      new_name: selected.name || '',
      new_weapon: selected.weapon || null,
    }]);
  }

  function modelPreviewBarHtml(info, b, sessionReady) {
    const pending = modelPendingList(b);
    const count = pending.length;
    const rowsCount = (info.variant_rows || []).length;
    const canApplyAll = !!(info.apply_all && rowsCount > 1);
    const enabled = sessionReady && count > 0;
    return `<div class="model-preview-bar">
      <div class="model-preview-note">
        <span class="tag warning">预览</span>
        部件替换现在只是预览，不会立刻生成新 VMD；可以连续选择多个部件，点右侧「保存预览」后才会合并成一次模型改动并写入当前工程。保存后会重新识别模型武器并刷新部件列表。
        ${count ? `<div class="small" style="margin-top:4px">待保存 ${AP.fmtCount(count)} 项；当前只改选中的变体行。</div>` : ''}
      </div>
      <div class="model-preview-actions">
        ${canApplyAll ? `<label class="checkbox-row"><input type="checkbox" data-model-apply-all ${b.modelApplyAll ? 'checked' : ''} ${enabled ? '' : 'disabled'}>
          同时应用到该兵种所有变体行（${AP.fmtCount(rowsCount)} 行）</label>` : ''}
        <button class="btn btn-sm btn-ghost" data-model-discard-preview ${enabled ? '' : 'disabled'}>放弃全部</button>
        <button class="btn btn-sm btn-primary" data-model-save-preview ${enabled ? '' : 'disabled'}>保存预览${count ? `（${count}）` : ''}</button>
      </div>
    </div>`;
  }

  function modelVariantRowsHtml(info) {
    const rows = info.variant_rows || [];
    if (!rows.length) return '<div class="notice warn small">没有找到 unit_variants 行。</div>';
    if (rows.length === 1 && (rows[0].unit_role === 'mount')) return '';
    const body = rows.map((row) => {
      const selected = row.row_key === info.selected_row_key;
      return `<tr class="clickable ${selected ? 'selected' : ''}" data-model-row="${esc(row.row_key)}">
        <td>${esc(row.unit_role_label || row.unit_role || '')}${row.faction ? ' · ' + esc(row.faction) : ' · 空派系'}</td>
        <td class="mono small">${esc(row.unit_key || '')}</td>
        <td class="mono small">${esc(row.variant || '')}</td>
        <td class="mono small">${esc(row.unit_card || '')}</td>
        <td>${AP.renderSource(row.source)}</td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap model-variant-wrap"><table class="sys-table model-variant-table">
      <thead><tr><th>变体行</th><th>单位 key</th><th>variant</th><th>unit_card</th><th>来源</th></tr></thead>
      <tbody>${body}</tbody>
    </table></div>`;
  }

  function modelSlotsHtml(info, b) {
    const model = info.model || {};
    const slots = model.slots || [];
    if (!model.exists) return `<div class="notice warn">${esc(model.parse_error || 'VMD 文件不存在')}</div>`;
    if (model.parse_error) return `<div class="notice warn">${esc(model.parse_error)}</div>`;
    if (!slots.length) return '<div class="faint small">当前 VMD 没有解析到部件。</div>';
    const sessionReady = !!(S.session && S.session.edit_ready);
    const rows = slots.map((group) => {
      const pending = modelPendingFor(b, group);
      const slotPath = (group.slot_path || []).join(' / ') || group.slot || '';
      const weaponText = modelWeaponLabel((pending && pending.new_weapon) || group.weapon || {});
      const kindLabel = group.kind === 'rigid' ? 'RigidModel' : 'VMD';
      const disabled = sessionReady ? '' : 'disabled';
      const title = sessionReady ? '替换该部件' : '请先在工程页打开工程并选择当前编辑层';
      const previewPath = pending ? pending.new_path : (group.path || '');
      const previewTitle = pending
        ? `预览新部件：${pending.new_name || pending.new_path}`
        : '预览该部件的首个 RigidModel';
      const pendingHtml = pending
        ? `<div class="model-pending-part"><span class="faint small">待保存 →</span> <span class="mono small">${esc(pending.new_name || pending.new_path)}</span></div>`
        : '';
      return `<tr class="${pending ? 'pending' : ''}">
        <td class="mono small">${esc(slotPath)}${group.attach_point ? `<div class="faint small">挂点：${esc(group.attach_point)}</div>` : ''}</td>
        <td>${esc(group.part_type || '—')}</td>
        <td>${esc(kindLabel)}</td>
        <td class="mono small">${esc(group.name || '')}${group.occurrences > 1 ? ` <span class="faint">×${group.occurrences}</span>` : ''}${pendingHtml}</td>
        <td class="small">${weaponText ? esc(weaponText) : '<span class="faint">—</span>'}</td>
        <td>
          <button class="btn btn-sm" title="${esc(title)}"
            data-model-replace
            data-model-slot="${esc(JSON.stringify(group.slot_path || []))}"
            data-model-kind="${esc(group.kind || '')}"
            data-model-part-path="${esc(group.path || '')}"
            data-model-part-name="${esc(group.name || '')}"
            ${disabled}>${pending ? '重新选择' : '替换'}</button>
          ${pending ? `<button class="btn btn-sm btn-ghost" title="移除这个部件的预览"
            data-model-discard-pending
            data-model-slot="${esc(JSON.stringify(group.slot_path || []))}"
            data-model-kind="${esc(group.kind || '')}"
            data-model-part-path="${esc(group.path || '')}">撤销</button>` : ''}
          <button class="btn btn-sm btn-ghost" title="${esc(previewTitle)}"
            data-model-preview
            data-model-preview-path="${esc(previewPath)}"
            data-model-preview-kind="${esc(group.kind || '')}"
            data-model-preview-title="${esc(((group.slot_path || []).join(' / ') || '') + ' · ' + (pending ? (pending.new_name || pending.new_path) : (group.name || '')))}">${pending ? '3D 预览' : '3D'}</button>
        </td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap model-slots-wrap"><table class="sys-table model-slot-table">
      <thead><tr><th>槽位路径</th><th>部件类型</th><th>载体</th><th>部件名称</th><th>武器类型</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  function modelRelatedHtml(info) {
    const related = info.related || [];
    if (!related.length) return '';
    return `<div class="model-related">${related.map((item) => {
      const fields = (item.fields || []).filter((f) => f.value !== null && f.value !== undefined && f.value !== '')
        .map((f) => `${f.label || f.column}：${AP.fmtVal(f.value)}`).join(' · ');
      const target = item.object_type && item.object_key
        ? `<button class="btn btn-sm btn-ghost" data-model-open-object="${esc(item.object_type)}" data-model-object-key="${esc(item.object_key)}">打开${esc(item.label || '对象')}</button>`
        : '';
      return `<div class="model-related-item">
        <span class="section-title" style="font-size:13px">${esc(item.label || '关联模型')}</span>
        <span class="mono small">${esc(item.variant || '—')}</span>
        <span class="tag ${item.variant_exists ? '' : 'warning'}">${item.variant_exists ? 'VMD 存在' : 'VMD 缺失'}</span>
        ${fields ? `<span class="faint small">${esc(fields)}</span>` : ''}
        ${target}
      </div>`;
    }).join('')}</div>`;
  }

  function modelFieldGroupsHtml(info) {
    const groups = info.groups || [];
    if (!groups.length) return '<div class="muted small">没有模型字段。</div>';
    return groups.map((group) => {
      const fields = group.fields || [];
      const labelColumns = group.label_columns || [];
      const columns = labelColumns.concat(fields.map((f) => f.column));
      const headers = labelColumns.concat(fields.map((f) => f.label || f.column));
      const rows = (group.items || []).map((item) => {
        const values = item.values || {};
        return `<tr>${columns.map((column) => {
          const value = values[column];
          const text = value === null || value === undefined ? '' : AP.fmtVal(value);
          return `<td class="cell" title="${esc(text)}"><span>${text === '' ? '<span class="null">—</span>' : esc(text)}</span></td>`;
        }).join('')}<td>${AP.renderSource(item.source)}</td></tr>`;
      }).join('');
      const table = group.items.length
        ? `<div class="table-wrap"><table class="sys-table">
            <thead><tr>${headers.map((label) => `<th>${esc(label)}</th>`).join('')}<th>来源</th></tr></thead>
            <tbody>${rows}</tbody>
          </table></div>`
        : '<div class="muted small">没有匹配的模型字段行。</div>';
      const truncated = group.truncated
        ? `<div class="faint small" style="margin-top:6px">只显示前 ${AP.fmtCount((group.items || []).length)} 行，共 ${AP.fmtCount(group.total || 0)} 行。</div>`
        : '';
      const assets = [];
      const seenAssets = new Set();
      for (const item of group.items || []) {
        for (const match of item.resource_matches || []) {
          for (const asset of match.assets || []) {
            if (!asset.path || seenAssets.has(asset.path)) continue;
            seenAssets.add(asset.path);
            assets.push({ ...asset, field: match.label || match.column || '', value: match.value || '' });
          }
        }
      }
      const assetsHtml = assets.length
        ? `<div class="model-field-assets"><span class="faint small">模型资源匹配：</span>${assets.slice(0, 30).map((asset) => {
          const preview = (asset.kind === 'rigid' || asset.kind === 'component')
            ? `<button class="btn btn-sm" title="3D 预览" data-model-field-preview
                data-model-field-preview-path="${esc(asset.path)}"
                data-model-field-preview-kind="${esc(asset.kind)}"
                data-model-field-preview-title="${esc(asset.name || asset.path)}">3D</button>`
            : '';
          return `<span class="model-field-asset"><span class="faint small">${esc(asset.field)}：</span>
            <button class="btn btn-sm btn-ghost" data-model-field-asset="${esc(asset.path)}">${esc(asset.name || asset.path)}</button>${preview}</span>`;
        }).join('')}${assets.length > 30 ? '<span class="faint small">…</span>' : ''}</div>`
        : '';
      return `<div class="model-field-group">
        <div class="section-head" style="margin-bottom:6px">
          <div><h3 class="section-title" style="font-size:14px">${esc(group.name_zh || group.table || '模型字段')}</h3>
            <div class="section-sub">${esc(group.table || '')}${group.match_column ? ' · ' + esc(group.match_column) + ' = ' + esc(group.match_value || '') : ''}</div></div>
        </div>
        ${table}${assetsHtml}${truncated}
      </div>`;
    }).join('');
  }

  function modelMountRelated(info) {
    return ((info && info.related) || []).find((item) => (
      item.id === 'mount_model' && item.model
    )) || null;
  }

  function modelMountInfo(info) {
    if (!info || info.object_type !== 'units') return null;
    const related = modelMountRelated(info);
    if (!related) return null;
    const rowKey = related.row_key || 'field:mounts:variant';
    const model = related.model || {};
    return {
      system: 'vmd_variants',
      object_type: 'mounts',
      object_key: related.object_key,
      name_zh: '坐骑模型',
      subtitle: '坐骑外观由 mounts.variant → VMD 控制；修改坐骑模型会影响所有引用该 mount 的兵种。',
      model,
      selected_row_key: rowKey,
      variant_rows: [{
        row_key: rowKey,
        unit_role: 'mount',
        unit_role_label: '坐骑',
        unit_key: related.object_key,
        variant: related.variant,
        unit_card: '',
        source: related.source,
      }],
      apply_all: false,
      card: {},
      related: [],
      warnings: [],
      context: { fields: related.fields || [] },
      project_id: info.project_id,
      snapshot: info.snapshot,
    };
  }

  function modelMountState(b, mountInfo) {
    if (!mountInfo) return null;
    if (!b.mountModelState || b.mountModelState.key !== mountInfo.object_key) {
      b.mountModelState = {
        typeId: 'mounts',
        key: mountInfo.object_key,
        modelPending: [],
        modelApplyAll: false,
      };
    }
    return b.mountModelState;
  }

  function modelCardHtml(detail, info, sessionReady, b, cardId = 'biz-model-card') {
    if (!info || !info.system || info.system === 'none') return '';
    if (info.system === 'model_fields') {
      return `<div class="card panel model-card" id="biz-model-card" style="margin-top:14px">
        <div class="section-head">
          <div><h3 class="section-title">${esc(info.name_zh || '模型字段')}</h3>
            <div class="section-sub">当前对象引用的模型字段与资源引用；这里只展示模型信息，不改变原业务字段。</div></div>
        </div>
        ${modelFieldGroupsHtml(info)}
      </div>`;
    }
    if (info.system !== 'vmd_variants') return '';
    const model = info.model || {};
    const rows = info.variant_rows || [];
    const selected = rows.find((row) => row.row_key === info.selected_row_key) || rows[0] || {};
    const pendingCount = modelPendingList(b).length;
    const card = info.card || {};
    const modelPath = model.path || '';
    const mountRelated = modelMountRelated(info);
    const sourceLine = modelPath
      ? `<div class="source-line" style="margin-top:4px">${AP.renderSource(model.source)}${model.operation ? ` <span class="tag modified">${esc(model.operation)}</span>` : ''}</div>`
      : '';
    const cardImage = card.image
      ? `<div class="model-card-thumb"><img src="${card.image}" alt="${esc(card.key || 'unit card')}"><div class="faint small">单位卡：${esc(card.key || '')}</div></div>`
      : '';
    return `<div class="card panel model-card" id="${esc(cardId)}" style="margin-top:14px">
      <div class="section-head">
        <div><h3 class="section-title">${esc(info.name_zh || '模型')} <span class="muted small">${AP.fmtCount(rows.length)} 个变体行</span></h3>
          <div class="section-sub">${esc(info.subtitle || '兵种外观由 variant → VMD 控制；VMD 内部按槽位引用部件。模型信息基于当前工程视角。')}</div></div>
        <div class="toolbar">
          ${(info.object_type === 'units' || info.object_type === 'naval_units')
            ? `<button class="btn btn-sm" data-model-change-card ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '更换当前变体行的单位卡' : '请先在工程页打开工程并选择当前编辑层'}">更换单位卡</button>`
            : ''}
          ${info.object_type === 'units'
            ? `<button class="btn btn-sm" data-model-generate-card ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '在独立页面渲染完整兵模并生成单位卡' : '请先在工程页打开工程并选择当前编辑层'}">生成单位卡</button>`
            : ''}
          <button class="btn btn-sm" data-model-change-variant ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '直接更换当前变体行的模型 key' : '请先在工程页打开工程并选择当前编辑层'}">更换模型 key</button>
          ${modelPath ? `<button class="btn btn-sm" data-model-open-asset="${esc(modelPath)}">在模型对象中打开</button>` : ''}
          ${model.exists ? `<button class="btn btn-sm" data-model-open-resource="${esc(modelPath)}">原始 XML</button>` : ''}
        </div>
      </div>
      ${modelContextHtml(info)}
      ${modelVariantRowsHtml(info)}
      <div class="model-selected">
        <div class="model-selected-head">
          <div class="model-selected-title"><span class="mono">${esc(model.variant || selected.variant || '')}</span>
            <span class="tag">${esc(selected.unit_role_label || selected.unit_role || '')}</span>
            ${pendingCount ? `<span class="tag warning">预览 ${AP.fmtCount(pendingCount)} 项</span>` : ''}
            ${selected.unit_card ? `<span class="faint small">card: ${esc(selected.unit_card)}</span>` : ''}
            ${model.size ? `<span class="faint small">${esc(AP.fmtBytes(model.size))}</span>` : ''}
          </div>
          ${sourceLine}
        </div>
        ${cardImage}
        ${modelWarningsHtml((info.warnings || []).filter((item) => item.code !== 'weapon_animation_mismatch'), '未发现明显的模型 / 卡片不一致。')}
        <div class="model-weapon-summary"><span class="faint small">模型武器：</span>${modelWeaponSummaryHtml(model)}</div>
        <div class="model-parts-head">
          <div><div class="section-title" style="font-size:14px">模型部件列表</div>
            <div class="section-sub">按 VMD 槽位展平；替换先进入预览，保存后才会生成或切换模型 key。</div></div>
        </div>
        ${mountRelated ? `<div class="notice small" style="margin:6px 0">
          坐骑外观是独立的 VMD，不在骑手部件里；当前坐骑模型：<span class="mono">${esc(mountRelated.variant || '—')}</span>，见下方「坐骑模型」卡片。
        </div>` : ''}
        ${modelPreviewBarHtml(info, b, sessionReady)}
        ${modelSlotsHtml(info, b)}
      </div>
      ${modelRelatedHtml(info)}
    </div>`;
  }

  function unitActionTagLabel(tag) {
    return ACTION_TAG_LABELS[tag] || tag || '';
  }

  function unitActionTagsHtml(tags) {
    const list = tags || [];
    if (!list.length) return '<span class="faint">—</span>';
    return list.map((tag) => (
      `<span class="tag" title="${esc(tag)}">${esc(unitActionTagLabel(tag))}</span>`
    )).join(' ');
  }

  function unitActionCardHtml(info, sessionReady, b) {
    const action = info && info.action;
    if (!action) return '';
    if (action.error) {
      return `<div class="card panel model-card" id="biz-action-card" style="margin-top:14px">
        <div class="section-head"><div><h3 class="section-title">动作</h3>
          <div class="section-sub">动作独立于模型。</div></div></div>
        <div class="notice warn small">${esc(action.error)}</div>
      </div>`;
    }
    const fragments = action.fragments || [];
    const warnings = (info.warnings || []).filter((item) => item.code === 'weapon_animation_mismatch');
    const warningHtml = warnings.length
      ? `<div class="model-warnings">${warnings.map((item) => `<div class="notice warn small">${esc(item.message || item.code || '')}</div>`).join('')}</div>`
      : '<span class="faint small">未发现动作与主武器的明显冲突。</span>';
    const unitButtons = (action.unit_keys || []).map((unitKey) => (
      `<button class="btn btn-sm btn-ghost" data-action-open-unit="${esc(unitKey)}">${esc(unitKey)}</button>`
    )).join(' ');
    const fragmentList = fragments.length
      ? `<div class="action-fragment-list">${fragments.map((fragment) => (
        `<div class="action-fragment-item"><span class="tag mono">${esc(fragment)}</span></div>`
      )).join('')}</div>`
      : '<div class="muted small">当前动作表没有 fragment。</div>';
    const source = action.source
      ? `${AP.renderSource(action.source)}${action.operation ? ` <span class="tag modified">${esc(action.operation)}</span>` : ''}`
      : '<span class="faint">—</span>';
    const disabled = sessionReady ? '' : 'disabled';
    const disabledTitle = sessionReady ? '' : '请先在工程页打开工程并选择当前编辑层';
    return `<div class="card panel model-card" id="biz-action-card" style="margin-top:14px">
      <div class="section-head">
        <div><h3 class="section-title">动作 <span class="muted small">${esc(action.current_animation || '未设置')}</span></h3>
          <div class="section-sub">动作独立于模型；这里修改 <span class="mono">land_units.man_animation</span>。共享同一 land_unit 的兵种会一起变化。</div></div>
        <div class="toolbar">
          ${action.current_animation ? `<button class="btn btn-sm" data-action-page="${esc(action.current_animation)}">动作页</button>` : ''}
          <button class="btn btn-sm" data-action-change ${disabled} title="${esc(disabledTitle)}">更换动作</button>
          <button class="btn btn-sm" data-action-compose ${disabled} title="${esc(disabledTitle)}">组合新动作</button>
        </div>
      </div>
      <div class="kv"><div class="kv-key">当前动作</div><div class="kv-val mono">${esc(action.current_animation || '—')}</div></div>
      <div class="kv"><div class="kv-key">主武器</div><div class="kv-val small">
        ${action.primary_melee_weapon ? `<span class="mono">${esc(action.primary_melee_weapon)}</span>${action.melee_type_label ? `（${esc(action.melee_type_label)}）` : ''}` : '<span class="faint">无</span>'}
        ${action.primary_missile_weapon ? ` · <span class="mono">${esc(action.primary_missile_weapon)}</span>${action.missile_type_label ? `（${esc(action.missile_type_label)}）` : ''}` : ''}
      </div></div>
      ${action.mount_key ? `<div class="kv"><div class="kv-key">坐骑</div><div class="kv-val small">${esc(action.mount_key)}${action.mount_type ? ' · ' + esc(action.mount_type) : ''}${action.mount_table ? ' · ' + esc(action.mount_table) : ''}</div></div>` : ''}
      <div class="kv"><div class="kv-key">动作片段</div><div class="kv-val">${unitActionTagsHtml(action.fragment_tags || [])}</div></div>
      <div class="kv"><div class="kv-key">片段列表</div><div class="kv-val"><details><summary class="small">${esc(AP.fmtCount(fragments.length))} 个 fragment</summary>${fragmentList}</details></div></div>
      <div class="kv"><div class="kv-key">主武器匹配</div><div class="kv-val">${warningHtml}</div></div>
      <div class="kv"><div class="kv-key">共享 land_unit</div><div class="kv-val small">${unitButtons || '<span class="faint">—</span>'}</div></div>
      <div class="kv"><div class="kv-key">来源</div><div class="kv-val">${source}</div></div>
    </div>`;
  }

  function bindUnitActionCard(root, b, detail, info) {
    const card = root.querySelector('#biz-action-card');
    if (!card || !info) return;
    card.querySelectorAll('[data-action-page]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.actionViews && AP.actionViews.openAction) {
          AP.actionViews.openAction(btn.dataset.actionPage);
        }
      });
    });
    card.querySelectorAll('[data-action-open-unit]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.openBusinessObject) AP.openBusinessObject('units', btn.dataset.actionOpenUnit);
      });
    });
    card.querySelectorAll('[data-action-change]').forEach((btn) => {
      btn.addEventListener('click', () => openUnitActionPickerModal(b, detail, info, root));
    });
    card.querySelectorAll('[data-action-compose]').forEach((btn) => {
      btn.addEventListener('click', () => openUnitActionComposerModal(b, detail, info, root));
    });
  }

  function unitActionPickerRowHtml(item, currentName) {
    const current = String(item.name || '').toLowerCase() === String(currentName || '').toLowerCase();
    return `<label class="model-component-row${current ? ' current' : ''}">
      <input type="radio" name="unit-action-choice" value="${esc(item.name || '')}" ${current ? 'disabled' : ''}>
      <span class="mono small">${esc(item.name || '')}</span>
      ${unitActionTagsHtml(item.fragment_tags || [])}
      <span class="faint small">使用兵种 ${esc(AP.fmtCount(item.unit_count || 0))}</span>
      ${current ? '<span class="tag">当前</span>' : ''}
    </label>`;
  }

  async function openUnitActionPickerModal(b, detail, info, root) {
    const action = info.action || {};
    let selected = '';
    let modal;
    async function loadOptions() {
      const search = modal.body.querySelector('#unit-action-search');
      const holder = modal.body.querySelector('#unit-action-list');
      if (!holder) return;
      selected = '';
      holder.innerHTML = '<div class="empty-state">加载动作表…</div>';
      try {
        const data = await AP.get('/api/actions' + AP.query({
          q: search ? search.value.trim() : '', limit: 500, offset: 0,
        }));
        const items = data.items || [];
        holder.innerHTML = items.length
          ? items.map((item) => unitActionPickerRowHtml(item, action.current_animation || '')).join('')
          : '<div class="empty-state">没有匹配的动作表。</div>';
      } catch (e) {
        holder.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      }
    }
    modal = AP.showModal({
      title: '更换兵种动作',
      subtitle: `${action.land_unit || ''} · 当前 ${action.current_animation || '未设置'}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">
          更换的是 <span class="mono">land_units.man_animation</span>，会影响共享当前 land_unit 的 ${esc(AP.fmtCount((action.unit_keys || []).length))} 个主单位/变体。动作表本身独立于 VMD 模型。
        </div>
        <div class="toolbar">
          <input id="unit-action-search" class="input" placeholder="搜索动作名、片段或兵种 key…" autocomplete="off">
          <span class="spacer"></span>
        </div>
        <div id="unit-action-list" class="model-component-list"><div class="empty-state">加载动作表…</div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '更换动作',
          primary: true,
          onClick: async () => {
            if (!selected) throw new Error('请选择一个动作表');
            const result = await AP.post('/api/action/unit/apply', {
              land_unit: action.land_unit, new_animation: selected,
            });
            await finishModelEdit(root, `已更换兵种动作：${result.target_animation || selected}`);
            return true;
          },
        },
      ],
    });
    const search = modal.body.querySelector('#unit-action-search');
    const list = modal.body.querySelector('#unit-action-list');
    if (search) search.addEventListener('input', AP.debounce(() => loadOptions(), 250));
    if (list) {
      list.addEventListener('change', (ev) => {
        const input = ev.target && ev.target.closest ? ev.target.closest('input[name="unit-action-choice"]') : null;
        if (input) selected = input.value;
      });
    }
    await loadOptions();
  }

  function actionComposerSelectHtml(id, label, options, current) {
    return `<div class="field">
      <label class="field-label" for="${esc(id)}">${esc(label)}</label>
      <select id="${esc(id)}" class="input">
        <option value="">不选择</option>
        ${(options || []).map((option) => (
          `<option value="${esc(option.id)}" ${option.id === current ? 'selected' : ''}>${esc(option.label || option.id)}</option>`
        )).join('')}
      </select>
    </div>`;
  }

  async function openUnitActionComposerModal(b, detail, info, root) {
    const action = info.action || {};
    const composer = action.composer || {};
    const current = action.current_recipe || {};
    const mountType = composer.mount_type || '';
    const mountBase = composer.mount_base_fragment || '';
    const baseName = String(action.land_unit || 'unit')
      .replace(/^cj_land_/i, '')
      .replace(/[^A-Za-z0-9_.-]+/g, '_')
      .slice(0, 80);
    const defaultName = `cj_anim_${baseName || 'custom'}`;
    let modal;
    const groups = composer;
    const selectIds = {
      foot_melee: 'unit-action-foot-melee',
      foot_ranged: 'unit-action-foot-ranged',
      mounted_melee: 'unit-action-mounted-melee',
      mounted_ranged: 'unit-action-mounted-ranged',
    };

    function collectFragments() {
      const fragments = (groups.common || []).slice();
      const addOption = (id, options) => {
        const select = modal.body.querySelector('#' + id);
        const value = select ? select.value : '';
        const option = (options || []).find((item) => item.id === value);
        for (const fragment of (option && option.fragments) || []) {
          if (!fragments.includes(fragment)) fragments.push(fragment);
        }
      };
      addOption(selectIds.foot_melee, groups.foot_melee);
      addOption(selectIds.foot_ranged, groups.foot_ranged);
      if (mountType) {
        addOption(selectIds.mounted_melee, groups.mounted_melee);
        addOption(selectIds.mounted_ranged, groups.mounted_ranged);
        if (mountBase && !fragments.includes(mountBase)) fragments.push(mountBase);
      }
      return fragments;
    }

    function updatePreview() {
      const holder = modal.body.querySelector('#unit-action-compose-preview');
      if (!holder) return;
      holder.innerHTML = collectFragments().map((fragment) => (
        `<span class="tag mono">${esc(fragment)}</span>`
      )).join(' ') || '<span class="faint">至少选择一个动作类别。</span>';
    }

    modal = AP.showModal({
      title: '组合新动作表',
      subtitle: `${action.land_unit || ''} · ${mountType ? '骑乘兵' : '步兵'}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">
          同一类别只能选一个：步战近战、步战远程、骑乘近战、骑乘远程分开控制；matched combat 片段会按所选近战自动带上。公共片段始终附带。新表会完整覆盖写入当前工程的 <span class="mono">animations/animation_tables/animation_tables.txt</span>。
        </div>
        ${mountType ? `<div class="notice small">当前坐骑类型：<span class="mono">${esc(mountType)}</span>${action.mount_table ? ` · mount_table：<span class="mono">${esc(action.mount_table)}</span>` : ''}。更换骑乘类别时保留当前 mount_table。</div>` : '<div class="notice small">当前兵种没有坐骑，组合器只生成步战动作片段。</div>'}
        <div class="field">
          <label class="field-label" for="unit-action-name">新动作表名称 *</label>
          <input id="unit-action-name" class="input mono" value="${esc(defaultName)}" autocomplete="off">
          <div class="field-hint">建议以 cj_ 开头；名称不能与当前动作表重名。</div>
        </div>
        <div class="grid-2">
          ${actionComposerSelectHtml(selectIds.foot_melee, '步战近战', groups.foot_melee, current.foot_melee)}
          ${actionComposerSelectHtml(selectIds.foot_ranged, '步战远程', groups.foot_ranged, current.foot_ranged)}
        </div>
        ${mountType && ((groups.mounted_melee || []).length || (groups.mounted_ranged || []).length) ? `<div class="grid-2">
          ${actionComposerSelectHtml(selectIds.mounted_melee, '骑乘近战', groups.mounted_melee, current.mounted_melee)}
          ${actionComposerSelectHtml(selectIds.mounted_ranged, '骑乘远程', groups.mounted_ranged, current.mounted_ranged)}
        </div>` : ''}
        <div class="field">
          <label class="field-label">公共片段（自动附带）</label>
          <div>${(groups.common || []).map((fragment) => (
            `<span class="tag mono">${esc(fragment)}</span>`
          )).join(' ')}</div>
        </div>
        <div class="field">
          <label class="field-label">片段预览</label>
          <div id="unit-action-compose-preview" class="action-tag-line"></div>
        </div>
        <label class="checkbox-row"><input type="checkbox" id="unit-action-assign" checked>
          创建后把这个兵种切换到新动作表</label>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '保存动作表',
          primary: true,
          onClick: async () => {
            const nameInput = modal.body.querySelector('#unit-action-name');
            const name = nameInput ? nameInput.value.trim() : '';
            if (!name) throw new Error('请输入新动作表名称');
            const recipe = {};
            for (const key of ['foot_melee', 'foot_ranged', 'mounted_melee', 'mounted_ranged']) {
              const select = modal.body.querySelector('#' + selectIds[key]);
              if (select) recipe[key] = select.value;
            }
            if (!recipe.foot_melee && !recipe.foot_ranged && !recipe.mounted_melee && !recipe.mounted_ranged) {
              throw new Error('至少选择一个近战或远程片段');
            }
            const assign = !!modal.body.querySelector('#unit-action-assign')?.checked;
            const result = await AP.post('/api/action/table/create', {
              name, mount_type: mountType, recipe,
              mount_table: action.mount_table || '',
              land_unit: action.land_unit || '',
              assign,
            });
            await finishModelEdit(
              root,
              assign
                ? `已创建动作表并切换：${result.name || name}`
                : `已创建动作表：${result.name || name}`,
            );
            return true;
          },
        },
      ],
    });
    const nameInput = modal.body.querySelector('#unit-action-name');
    if (nameInput) {
      nameInput.focus();
      nameInput.select();
    }
    for (const id of Object.values(selectIds)) {
      const select = modal.body.querySelector('#' + id);
      if (select) select.addEventListener('change', updatePreview);
    }
    updatePreview();
  }

  async function refreshModelCard(root, b, detail) {
    const holder = root.querySelector('#biz-model-card');
    if (!holder) return;
    try {
      await AP.refreshProjectSession().catch(() => S.session || {});
      const info = await AP.get('/api/model/info' + AP.query({
        type: b.typeId, key: b.key, row_key: b.modelRowKey || undefined,
      }));
      renderModelCardInPlace(root, b, detail, info);
    } catch (e) {
      if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
    }
  }

  function renderModelCardInPlace(root, b, detail, info, cardId = 'biz-model-card') {
    const holder = root.querySelector('#' + cardId);
    if (!holder) return;
    holder.outerHTML = modelCardHtml(detail, info, !!(S.session && S.session.edit_ready), b, cardId);
    bindModelCard(root, b, detail, info, cardId);
  }

  function bindModelCard(root, b, detail, info, cardId = 'biz-model-card') {
    const card = root.querySelector('#' + cardId);
    if (!card || !info) return;
    card.querySelectorAll('[data-model-row]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (btn.dataset.modelRow === b.modelRowKey) return;
        b.modelRowKey = btn.dataset.modelRow;
        modelClearPending(b);
        await refreshModelCard(root, b, detail);
      });
    });
    card.querySelectorAll('[data-model-open-asset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.modelViews && AP.modelViews.openAsset) AP.modelViews.openAsset(btn.dataset.modelOpenAsset);
      });
    });
    card.querySelectorAll('[data-model-open-resource]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.resourceViews && AP.resourceViews.openResourceModal) AP.resourceViews.openResourceModal(btn.dataset.modelOpenResource);
      });
    });
    card.querySelectorAll('[data-model-open-object]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.dataset.modelOpenObject && btn.dataset.modelObjectKey) {
          openBusinessObject(btn.dataset.modelOpenObject, btn.dataset.modelObjectKey);
        }
      });
    });
    card.querySelectorAll('[data-action-open]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.actionViews && AP.actionViews.openAction) {
          AP.actionViews.openAction(btn.dataset.actionOpen);
        }
      });
    });
    card.querySelectorAll('[data-model-field-asset]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.modelViews && AP.modelViews.openAsset) AP.modelViews.openAsset(btn.dataset.modelFieldAsset);
      });
    });
    card.querySelectorAll('[data-model-field-preview]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.modelPreview && AP.modelPreview.open) {
          AP.modelPreview.open(
            btn.dataset.modelFieldPreviewPath,
            btn.dataset.modelFieldPreviewKind,
            btn.dataset.modelFieldPreviewTitle,
          );
        }
      });
    });
    card.querySelectorAll('[data-model-change-variant]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(S.session && S.session.edit_ready)) {
          AP.toast('请先在工程页打开工程并选择当前编辑层', 'error');
          return;
        }
        await openModelVariantModal(b, detail, info, root);
      });
    });
    card.querySelectorAll('[data-model-change-card]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(S.session && S.session.edit_ready)) {
          AP.toast('请先在工程页打开工程并选择当前编辑层', 'error');
          return;
        }
        await openUnitCardPickerModal(b, detail, info, root);
      });
    });
    card.querySelectorAll('[data-model-generate-card]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(S.session && S.session.edit_ready)) {
          AP.toast('请先在工程页打开工程并选择当前编辑层', 'error');
          return;
        }
        if (AP.unitCardViews && AP.unitCardViews.open) {
          await AP.unitCardViews.open({
            type: b.typeId, key: b.key, rowKey: info.selected_row_key,
          });
        }
      });
    });
    card.querySelectorAll('[data-model-apply-all]').forEach((input) => {
      input.addEventListener('change', () => {
        b.modelApplyAll = !!input.checked;
      });
    });
    card.querySelectorAll('[data-model-save-preview]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await saveModelPreview(root, b, detail, info);
      });
    });
    card.querySelectorAll('[data-model-discard-preview]').forEach((btn) => {
      btn.addEventListener('click', () => {
        modelClearPending(b);
        renderModelCardInPlace(root, b, detail, info, cardId);
      });
    });
    card.querySelectorAll('[data-model-discard-pending]').forEach((btn) => {
      btn.addEventListener('click', () => {
        let slotPath = [];
        try { slotPath = JSON.parse(btn.dataset.modelSlot || '[]'); } catch (_) { slotPath = []; }
        const group = ((info.model || {}).slots || []).find((item) => (
          JSON.stringify(item.slot_path || []) === JSON.stringify(slotPath)
          && item.kind === btn.dataset.modelKind
          && item.path === btn.dataset.modelPartPath
        ));
        if (!group) return;
        modelRemovePending(b, group);
        renderModelCardInPlace(root, b, detail, info, cardId);
      });
    });
    card.querySelectorAll('[data-model-replace]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(S.session && S.session.edit_ready)) {
          AP.toast('请先在工程页打开工程并选择当前编辑层', 'error');
          return;
        }
        let slotPath = [];
        try { slotPath = JSON.parse(btn.dataset.modelSlot || '[]'); } catch (_) { slotPath = []; }
        const group = ((info.model || {}).slots || []).find((item) => (
          JSON.stringify(item.slot_path || []) === JSON.stringify(slotPath)
          && item.kind === btn.dataset.modelKind
          && item.path === btn.dataset.modelPartPath
        ));
        if (!group) {
          AP.toast('找不到当前部件信息，请刷新页面后重试', 'error');
          return;
        }
        await openModelReplaceModal(b, detail, info, group, root, cardId);
      });
    });
    card.querySelectorAll('[data-model-preview]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.modelPreview && AP.modelPreview.open) {
          AP.modelPreview.open(
            btn.dataset.modelPreviewPath,
            btn.dataset.modelPreviewKind,
            btn.dataset.modelPreviewTitle,
          );
        }
      });
    });
  }

  async function applyModelChanges(ctx, newName) {
    return AP.post('/api/model/slots/apply', {
      type: ctx.b.typeId,
      key: ctx.b.key,
      row_key: ctx.info.selected_row_key,
      changes: ctx.changes,
      apply_all: !!ctx.b.modelApplyAll,
      new_variant_name: newName || '',
    });
  }

  async function finishModelEdit(root, message) {
    try { await AP.refreshProjectSession(); } catch (_) {}
    AP.toast(message || '模型改动已写入当前工程', 'success', { ms: 7000 });
    await AP.renderView();
  }

  async function saveModelPreview(root, b, detail, info) {
    const pending = modelPendingList(b);
    if (!pending.length) return;
    if (!(S.session && S.session.edit_ready)) {
      AP.toast('请先在工程页打开工程并选择当前编辑层', 'error');
      return;
    }
    const changes = pending.map((item) => ({
      slot_path: item.slot_path,
      kind: item.kind,
      old_path: item.old_path,
      new_path: item.new_path,
    }));
    const plan = await AP.post('/api/model/slots/plan', {
      type: b.typeId,
      key: b.key,
      row_key: info.selected_row_key,
      changes,
      apply_all: !!b.modelApplyAll,
    });
    const ctx = { b, detail, info, root, changes };
    if (plan.needs_name) {
      openModelNewVariantModal(plan, ctx);
      return;
    }
    if (plan.matched && plan.matched.length) {
      const result = await applyModelChanges(ctx, '');
      modelClearPending(b);
      await finishModelEdit(root, `已保存预览并复用现有模型：${result.target_variant || plan.target_variant || ''}`);
      return;
    }
    throw new Error('无法判断新模型组合，请重试');
  }

  function openModelNewVariantModal(plan, ctx) {
    let modal;
    const applyHint = ctx.b.modelApplyAll
      ? '<div class="notice small" style="margin-top:8px">将同时应用到该兵种所有变体行。</div>'
      : '';
    modal = AP.showModal({
      title: '保存新 VMD 变体',
      subtitle: `${ctx.changes.length} 个部件预览合并成一个新模型`,
      html: `<div class="stack" style="gap:10px">
        <div class="field">
          <label class="field-label" for="model-new-variant-name">新变体名称 *</label>
          <input id="model-new-variant-name" class="input mono" value="${esc(plan.default_name || '')}" autocomplete="off">
          <div class="field-hint">默认 cj_vmd_*；保存会新建一个 VMD 文件，包含本次全部预览替换，并写入当前工程。</div>
        </div>
        <div class="small">预览替换：<span class="mono">${ctx.changes.length} 项</span></div>
        ${applyHint}
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '保存并创建',
          primary: true,
          onClick: async () => {
            const input = modal.body.querySelector('#model-new-variant-name');
            const value = input ? input.value.trim() : '';
            if (!value) throw new Error('请输入新变体名称');
            const result = await applyModelChanges(ctx, value);
            modelClearPending(ctx.b);
            await finishModelEdit(ctx.root, `已生成新 VMD：${result.target_variant || value}`);
            return true;
          },
        },
      ],
    });
    const input = modal.body.querySelector('#model-new-variant-name');
    if (input) {
      input.focus();
      input.select();
    }
  }

  async function openModelReplaceModal(b, detail, info, group, root, cardId = 'biz-model-card') {
    const optionsKind = group.kind === 'rigid' ? 'rigid' : 'vmd';
    const existingPending = modelPendingFor(b, group);
    const optionMap = new Map();
    let selectedPath = '';
    let selectedName = '';
    let selectedWeapon = null;
    let modal;

    async function loadOptions() {
      const search = modal.body.querySelector('#model-component-search');
      const allBox = modal.body.querySelector('#model-component-all');
      const holder = modal.body.querySelector('#model-component-list');
      if (!holder) return;
      selectedPath = '';
      selectedName = '';
      selectedWeapon = null;
      optionMap.clear();
      holder.innerHTML = '<div class="empty-state">加载部件…</div>';
      try {
        const data = await AP.get('/api/model/components' + AP.query({
          slot: group.slot || '',
          kind: optionsKind,
          current: group.path || '',
          q: search ? search.value.trim() : '',
          limit: 300,
          all: allBox && allBox.checked ? 1 : 0,
        }));
        const folderEl = modal.body.querySelector('#model-component-folder');
        const totalEl = modal.body.querySelector('#model-component-total');
        const items = data.items || [];
        const total = data.total || 0;
        for (const item of items) optionMap.set(item.path, item);
        if (folderEl) folderEl.textContent = data.show_all ? '全部文件夹' : (data.folder ? '文件夹：' + data.folder : '');
        if (totalEl) totalEl.textContent = total > items.length
          ? `显示前 ${AP.fmtCount(items.length)} / ${AP.fmtCount(total)} 项`
          : `${AP.fmtCount(total)} 项`;
        if (!items.length) {
          holder.innerHTML = '<div class="empty-state">没有匹配的部件。</div>';
          return;
        }
        holder.innerHTML = items.map((item) => {
          const weaponText = modelWeaponLabel(item.weapon || {});
          const isCurrent = item.path === group.path;
          const isPending = existingPending && item.path === existingPending.new_path;
          return `<label class="model-component-row${isCurrent ? ' current' : ''}">
            <input type="radio" name="model-component-choice" value="${esc(item.path)}" ${isCurrent ? 'disabled' : ''} ${isPending ? 'checked' : ''}>
            <span class="mono small">${esc(item.name || '')}</span>
            <span class="faint small mono model-component-path">${esc(item.path || '')}</span>
            ${weaponText ? `<span class="tag">${esc(weaponText)}</span>` : ''}
            ${isCurrent ? '<span class="tag">当前</span>' : ''}
            ${isPending ? '<span class="tag warning">预览中</span>' : ''}
          </label>`;
        }).join('');
        if (existingPending && optionMap.has(existingPending.new_path)) {
          const pendingItem = optionMap.get(existingPending.new_path);
          selectedPath = pendingItem.path;
          selectedName = pendingItem.name || '';
          selectedWeapon = pendingItem.weapon || null;
        }
      } catch (e) {
        holder.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      }
    }

    modal = AP.showModal({
      title: '预览替换模型部件',
      subtitle: `${group.slot_path ? group.slot_path.join(' / ') : ''} · ${group.name || ''}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">
          当前保存的部件：<span class="mono">${esc(group.path || '')}</span>
          ${existingPending ? `<div class="faint small" style="margin-top:4px">当前预览：<span class="mono">${esc(existingPending.new_name || existingPending.new_path)}</span>。重新选择会更新预览。</div>` : ''}
          <div class="faint small" style="margin-top:4px">这里只加入预览，不会立刻生成 VMD；回到模型部件列表后点击「保存预览」才会把预览写入当前工程。当前 variant：${esc((info.model || {}).variant || '')}，默认只改选中的变体行。</div>
        </div>
        <div class="toolbar">
          <input id="model-component-search" class="input" placeholder="搜索部件名称或路径…" autocomplete="off">
          <label class="checkbox-row"><input type="checkbox" id="model-component-all"> 显示全部文件夹</label>
          <span class="faint small" id="model-component-folder"></span>
          <span class="spacer"></span>
          <span class="faint small" id="model-component-total"></span>
        </div>
        <div id="model-component-list" class="model-component-list"><div class="empty-state">加载部件…</div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: existingPending ? '更新预览' : '加入预览',
          primary: true,
          onClick: async () => {
            if (!selectedPath) throw new Error('请选择一个新部件');
            const item = optionMap.get(selectedPath) || {
              path: selectedPath, name: selectedName, weapon: selectedWeapon,
            };
            modelSetPending(b, group, {
              path: item.path || selectedPath,
              name: item.name || selectedName || '',
              weapon: item.weapon || selectedWeapon || null,
            });
            renderModelCardInPlace(root, b, detail, info, cardId);
            return true;
          },
        },
      ],
    });
    const search = modal.body.querySelector('#model-component-search');
    const allBox = modal.body.querySelector('#model-component-all');
    const list = modal.body.querySelector('#model-component-list');
    if (search) search.addEventListener('input', AP.debounce(() => loadOptions(), 250));
    if (allBox) allBox.addEventListener('change', () => loadOptions());
    if (list) {
      list.addEventListener('change', (ev) => {
        const input = ev.target && ev.target.closest ? ev.target.closest('input[name="model-component-choice"]') : null;
        if (input) {
          selectedPath = input.value;
          const item = optionMap.get(selectedPath);
          selectedName = item ? (item.name || '') : '';
          selectedWeapon = item ? (item.weapon || null) : null;
        }
      });
    }
    await loadOptions();
  }

  async function openModelVariantModal(b, detail, info, root) {
    const currentVariant = (info.model && info.model.variant) || '';
    const variantCount = (info.variant_rows || []).length;
    const canApplyAll = !!(info.apply_all && variantCount > 1);
    const pendingCount = modelPendingList(b).length;
    let selectedVariant = '';
    let modal;

    async function loadOptions() {
      const search = modal.body.querySelector('#model-variant-search');
      const holder = modal.body.querySelector('#model-variant-list');
      const totalEl = modal.body.querySelector('#model-variant-total');
      if (!holder) return;
      selectedVariant = '';
      holder.innerHTML = '<div class="empty-state">加载模型 key…</div>';
      try {
        const data = await AP.get('/api/models' + AP.query({
          kind: 'variant',
          q: search ? search.value.trim() : '',
          limit: 300,
        }));
        const items = data.items || [];
        const total = data.total || 0;
        if (totalEl) totalEl.textContent = total > items.length
          ? `显示前 ${AP.fmtCount(items.length)} / ${AP.fmtCount(total)} 项，可搜索缩小范围`
          : `${AP.fmtCount(total)} 项`;
        const currentRow = currentVariant
          ? `<label class="model-component-row current">
              <input type="radio" name="model-variant-choice" value="${esc(currentVariant)}">
              <span class="mono small">${esc(currentVariant)}</span>
              <span class="tag">当前</span>
              <span class="faint small">当前选中行使用的模型 key</span>
            </label>`
          : '';
        const rows = items.filter((item) => item.name !== currentVariant).map((item) => (
          `<label class="model-component-row">
            <input type="radio" name="model-variant-choice" value="${esc(item.name || '')}">
            <span class="mono small">${esc(item.name || '')}</span>
            ${item.operation ? `<span class="tag modified">${esc(item.operation)}</span>` : ''}
            <span class="faint small mono model-component-path">${esc(item.path || '')}</span>
            ${item.size ? `<span class="faint small">${esc(AP.fmtBytes(item.size))}</span>` : ''}
            <span>${AP.renderSource(item.source)}</span>
          </label>`
        )).join('');
        holder.innerHTML = currentRow + rows || '<div class="empty-state">没有匹配的模型 key。</div>';
      } catch (e) {
        holder.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      }
    }

    modal = AP.showModal({
      title: '更换模型 key',
      subtitle: `当前 variant：${currentVariant}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">选择一个新的模型 key 会让当前变体行指向该 VMD；保存后模型部件列表会刷新为新 key 指向的模型。${pendingCount ? '更换模型 key 会丢弃尚未保存的部件预览。' : ''}</div>
        ${canApplyAll ? `<label class="checkbox-row"><input type="checkbox" id="model-variant-apply-all">
          同时应用到该兵种所有变体行（${AP.fmtCount(variantCount)} 行）</label>` : ''}
        <div class="toolbar">
          <input id="model-variant-search" class="input" placeholder="搜索模型 key 或路径…" autocomplete="off">
          <span class="spacer"></span>
          <span class="faint small" id="model-variant-total"></span>
        </div>
        <div id="model-variant-list" class="model-component-list"><div class="empty-state">加载模型 key…</div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '更换模型 key',
          primary: true,
          onClick: async () => {
            if (!selectedVariant) throw new Error('请选择目标模型 key');
            const allBox = modal.body.querySelector('#model-variant-apply-all');
            const applyAll = !!(allBox && allBox.checked);
            if (!applyAll && selectedVariant === currentVariant) {
              throw new Error('模型 key 没有变化');
            }
            const result = await AP.post('/api/model/variant/apply', {
              type: b.typeId,
              key: b.key,
              row_key: info.selected_row_key,
              new_variant: selectedVariant,
              apply_all: applyAll,
            });
            modelClearPending(b);
            await finishModelEdit(root, `已更换模型 key：${result.target_variant || selectedVariant}`);
            return true;
          },
        },
      ],
    });
    const search = modal.body.querySelector('#model-variant-search');
    const list = modal.body.querySelector('#model-variant-list');
    if (search) search.addEventListener('input', AP.debounce(() => loadOptions(), 250));
    if (list) {
      list.addEventListener('change', (ev) => {
        const input = ev.target && ev.target.closest ? ev.target.closest('input[name="model-variant-choice"]') : null;
        if (input) selectedVariant = input.value;
      });
    }
    await loadOptions();
  }

  async function openUnitCardPickerModal(b, detail, info, root) {
    const rows = info.variant_rows || [];
    const selectedRow = rows.find((row) => row.row_key === info.selected_row_key) || rows[0] || {};
    const currentCard = String(selectedRow.unit_card || '');
    let selectedCard = '';
    let modal;
    async function loadCards() {
      const search = modal.body.querySelector('#unit-card-search');
      const holder = modal.body.querySelector('#unit-card-list');
      const totalEl = modal.body.querySelector('#unit-card-total');
      if (!holder) return;
      selectedCard = '';
      holder.innerHTML = '<div class="empty-state">加载单位卡…</div>';
      try {
        const data = await AP.get('/api/model/cards' + AP.query({
          q: search ? search.value.trim() : '', limit: 500,
        }));
        const items = data.items || [];
        const total = data.total || 0;
        if (totalEl) totalEl.textContent = total > items.length
          ? `显示前 ${AP.fmtCount(items.length)} / ${AP.fmtCount(total)} 张，可搜索缩小范围`
          : `${AP.fmtCount(total)} 张`;
        holder.innerHTML = items.length
          ? items.map((card) => {
            const isCurrent = card.key === currentCard;
            const rawPath = encodeURIComponent(card.path || '');
            return `<label class="unit-card-choice${isCurrent ? ' current' : ''}">
              <input type="radio" name="unit-card-choice" value="${esc(card.key || '')}">
              <img loading="lazy" src="/api/resource/raw?path=${rawPath}" alt="${esc(card.key || '')}">
              <span class="mono small">${esc(card.key || '')}</span>
              ${isCurrent ? '<span class="tag">当前</span>' : ''}
            </label>`;
          }).join('')
          : '<div class="empty-state">没有匹配的单位卡。</div>';
      } catch (e) {
        holder.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      }
    }
    modal = AP.showModal({
      title: '更换单位卡',
      subtitle: `当前：${currentCard || '未设置'} · ${info.object_key || ''}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">只更换 <span class="mono">unit_variants.unit_card</span>；图片来自 <span class="mono">ui/units/icons/</span> 中的 64×152 PNG。要使用新图片，请先在资源页添加或替换 PNG。</div>
        <div class="toolbar">
          <input id="unit-card-search" class="input" placeholder="搜索单位卡 key 或路径…" autocomplete="off">
          <span class="spacer"></span>
          <span id="unit-card-total" class="faint small"></span>
        </div>
        <div id="unit-card-list" class="unit-card-picker"><div class="empty-state">加载单位卡…</div></div>
        ${rows.length > 1 ? `<label class="checkbox-row"><input type="checkbox" id="unit-card-apply-all">
          同时应用到该兵种所有 variant 行（${AP.fmtCount(rows.length)} 行）</label>` : ''}
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '更换单位卡',
          primary: true,
          onClick: async () => {
            if (!selectedCard) throw new Error('请选择一张单位卡');
            const allBox = modal.body.querySelector('#unit-card-apply-all');
            const result = await AP.post('/api/model/card/apply', {
              type: b.typeId, key: b.key, row_key: info.selected_row_key,
              new_card: selectedCard, apply_all: !!(allBox && allBox.checked),
            });
            await finishModelEdit(root, `已更换单位卡：${result.target_unit_card || selectedCard}`);
            return true;
          },
        },
      ],
    });
    const search = modal.body.querySelector('#unit-card-search');
    const list = modal.body.querySelector('#unit-card-list');
    if (search) search.addEventListener('input', AP.debounce(() => loadCards(), 250));
    if (list) {
      list.addEventListener('change', (ev) => {
        const input = ev.target && ev.target.closest ? ev.target.closest('input[name="unit-card-choice"]') : null;
        if (input) selectedCard = input.value;
      });
    }
    await loadCards();
  }

  function effectDefinitionHtml(detail) {
    const definition = detail.effect_definition;
    if (!definition) return '';
    const sessionReady = !!(S.session && S.session.edit_ready);
    const semantics = definition.semantics || [];
    const carriers = definition.carriers || [];
    const semanticRows = semantics.map((row) => {
      const targets = (row.targets || []).map((target) => target.display || target.value || '').filter(Boolean).join('；');
      return `<tr>
        <td>${esc(row.type_name_zh || row.table)} <span class="faint mono small">${esc(row.table)}</span></td>
        <td class="mono small">${esc(row.bonus_display || row.bonus_value_id || '')}</td>
        <td class="small" style="word-break:break-word">${esc(targets)}</td>
        <td>${AP.renderSource(row.source)}</td>
      </tr>`;
    }).join('');
    const carrierRows = carriers.map((row) => {
      const fields = (row.fields || []).map((field) => (
        `${field.label || field.column}：${field.display || field.value || ''}`
      )).join('；');
      return `<tr>
        <td>${esc(row.name_zh || row.table)} <span class="faint mono small">${esc(row.table)}</span></td>
        <td class="small" style="word-break:break-word">${esc(row.target_display || row.target_value || '')}</td>
        <td class="small" style="word-break:break-word">${esc(fields)}</td>
        <td>${AP.renderSource(row.source)}</td>
      </tr>`;
    }).join('');
    return `<div class="card panel" id="biz-effect-definition" style="margin-top:14px">
      <div class="section-head">
        <div><h3 class="section-title">实际效果 <span class="muted small">${AP.fmtCount(semantics.length)} 条语义 · ${AP.fmtCount(carriers.length)} 条数值</span></h3>
          <div class="section-sub">语义来自 effect_bonus_value_* 表；数值来自建筑、效果包、科技的使用行。这里显示的是实际游戏效果的组成。</div></div>
        <button class="btn btn-sm btn-primary" id="biz-edit-effect" ${sessionReady ? '' : 'disabled'} title="${sessionReady ? '新增、修改或删除效果语义和数值' : '请先在工程页开启工程并选择当前编辑层'}">编辑实际效果</button>
      </div>
      <div class="small muted" style="margin-bottom:6px">语义定义</div>
      ${semantics.length ? `<div class="table-wrap"><table class="sys-table">
        <thead><tr><th>语义类型</th><th>加成值 ID</th><th>作用对象</th><th>来源</th></tr></thead>
        <tbody>${semanticRows}</tbody>
      </table></div>` : '<div class="faint small">尚未配置语义定义。</div>'}
      <div class="small muted" style="margin-top:12px;margin-bottom:6px">数值载体</div>
      ${carriers.length ? `<div class="table-wrap"><table class="sys-table">
        <thead><tr><th>载体</th><th>目标</th><th>数值字段</th><th>来源</th></tr></thead>
        <tbody>${carrierRows}</tbody>
      </table></div>` : '<div class="faint small">尚未配置数值行。</div>'}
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

  function openBusinessExportModal(detail) {
    const type = detail.type || {};
    const sections = (detail.sections || []).filter((section) => (section.items || []).length);
    const sectionsHtml = sections.length
      ? `<div class="field">
          <label class="checkbox-row"><input type="checkbox" id="biz-export-sections" checked> 包含关联区（每个关联区单独一个 sheet）</label>
          <div class="field-hint">关联区会按当前详情页的分组导出为独立 sheet；不勾选则只导出上方业务字段。</div>
        </div>`
      : '<div class="field-hint">该对象当前没有可导出的关联区，将只导出业务字段。</div>';
    const modal = AP.showModal({
      title: `导出 Excel：${detail.display || detail.key}`,
      subtitle: `${typeLabel(type) || type.id || ''} · ${detail.key}`,
      html: `<div class="stack" style="gap:12px">
        <div class="field-hint">导出当前生效值（快照 + 当前打开工程），不导出字段来源。</div>
        ${sectionsHtml}
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '导出',
          primary: true,
          onClick: async () => {
            const checkbox = modal.body.querySelector('#biz-export-sections');
            await AP.download('/api/object/export', {
              type: detail.type.id, key: detail.key,
              include_sections: checkbox ? checkbox.checked : false,
              campaign: detail.campaign || undefined,
            }, `${detail.type.id}_${detail.key}.xlsx`);
            AP.toast('已导出 Excel', 'success');
          },
        },
      ],
    });
  }

  async function renderDetail(root, b) {
    root.innerHTML = '<div class="empty-state">加载业务对象…</div>';
    let detail;
    let modelInfo = null;
    try {
      const results = await Promise.all([
        AP.get('/api/object' + AP.query({
          type: b.typeId, key: b.key,
          campaign: b.campaign || undefined,
        })),
        AP.get('/api/model/info' + AP.query({
          type: b.typeId, key: b.key,
          row_key: b.modelRowKey || undefined,
        })).catch(() => null),
      ]);
      detail = results[0];
      modelInfo = results[1];
    } catch (e) {
      root.innerHTML = `<button class="back-link" id="biz-detail-back">${AP.backLabel('← 返回列表')}</button>
        <div class="toolbar"><span class="faint small">工程由工程页统一开启；本页显示当前打开工程的叠加结果。</span><span class="spacer"></span><button class="btn btn-sm" data-nav="projects">工程页</button></div>
        <div class="notice error">${esc(e.message)}</div>`;
      const back = root.querySelector('#biz-detail-back');
      if (back) back.addEventListener('click', async () => {
        if (!(await AP.goBack())) { b.key = null; b.detail = null; await AP.renderView(); }
      });
      return;
    }
    if (S.view !== 'business' || b.typeId === null || !b.key) return;
    b.detail = detail;
    if (detail.campaign) {
      b.campaign = detail.campaign;
      b.campaigns = detail.campaigns || b.campaigns;
    }
    const type = detail.type || {};
    const fieldSources = uniqueSources(detail.fields || []);
    const session = S.session || {};
    const mountInfo = modelMountInfo(modelInfo);
    const mountState = mountInfo ? modelMountState(b, mountInfo) : null;
    const layer = session.open_project_id && session.layers
      ? (session.layers.find((item) => item.id === session.current_layer_id) || null) : null;
    const viewLabel = viewLabelFor(session, layer);
    AP.setHeader('业务对象', detail.display || detail.key, `${typeLabel(type)} · ${detail.key} · ${viewLabel}`);
    root.innerHTML = `
      <button class="back-link" id="biz-detail-back">${AP.backLabel(uiText('← 返回') + (typeLabel(type) || uiText('列表')))}</button>
      <div class="toolbar">
        ${campaignSelectHtml(detail)}
        <span class="faint small">${session.open_project_id ? '显示当前打开工程的叠加结果和来源；未改动字段仍显示原 pack。' : '当前未打开工程，显示快照数据；开启工程后可在此直接编辑。'}</span>
        <span class="spacer"></span>
        ${type.id === 'factions' ? '<button class="btn btn-sm" id="biz-tech-tree">打开科技树</button>' : ''}
        ${type.id === 'factions' ? `<button class="btn btn-sm" id="biz-clone-faction" ${session && session.edit_ready ? '' : 'disabled'} title="${session && session.edit_ready ? '克隆派系数据（不包含 startpos）' : '请先在工程页打开工程并选择当前编辑层'}">克隆派系数据</button>` : ''}
        ${type.id === 'factions' ? `<button class="btn btn-sm" id="biz-create-playable-faction" ${session && session.edit_ready ? '' : 'disabled'} title="${session && session.edit_ready ? '克隆派系数据库数据并生成 startpos 源表包' : '请先在工程页打开工程并选择当前编辑层'}">克隆为可玩新派系</button>` : ''}
        ${type.id === 'building_chains' ? `<button class="btn btn-sm" id="biz-clone-building-chain" ${session && session.edit_ready ? '' : 'disabled'} title="${session && session.edit_ready ? '克隆当前建筑链的全部等级和关联数据' : '请先在工程页打开工程并选择当前编辑层'}">克隆为新链</button>` : ''}
        <button class="btn btn-sm" id="biz-export-detail">导出 Excel</button>
        <button class="btn btn-sm" data-nav="projects">工程页</button>
      </div>
      ${editBlockerNoticeHtml()}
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
          ${['factions','units','buildings','building_chains'].includes(type.id) ? `<div class="toolbar"><button class="btn btn-sm" id="biz-advanced-fields" ${session && session.edit_ready ? '' : 'disabled'} title="${session && session.edit_ready ? '编辑未显示在页面上的基础表字段' : '请先在工程页开启工程并选择当前编辑层'}">更多字段</button></div>` : ''}
        </div>
        ${sourceSummaryHtml(fieldSources, '字段来源汇总')}
        <div class="object-fields">${(detail.fields || []).map(fieldHtml).join('')}</div>
      </div>
      ${effectDefinitionHtml(detail)}
      ${modelCardHtml(detail, modelInfo, !!(session && session.edit_ready), b)}
      ${mountInfo && mountState ? modelCardHtml(detail, mountInfo, !!(session && session.edit_ready), mountState, 'biz-mount-model-card') : ''}
      ${unitActionCardHtml(modelInfo, !!(session && session.edit_ready), b)}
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
      if (!(await AP.goBack())) { b.key = null; b.detail = null; await AP.renderView(); }
    });
    const exportDetail = root.querySelector('#biz-export-detail');
    if (exportDetail) exportDetail.addEventListener('click', () => openBusinessExportModal(detail));
    const advancedFieldsBtn = root.querySelector('#biz-advanced-fields');
    if (advancedFieldsBtn) advancedFieldsBtn.addEventListener('click', () => openAdvancedFieldsModal(detail));
    const editEffect = root.querySelector('#biz-edit-effect');
    if (editEffect) editEffect.addEventListener('click', () => openEffectEditorModal('effects', detail.key, 'edit'));
    bindModelCard(root, b, detail, modelInfo);
    if (mountInfo && mountState) {
      bindModelCard(root, mountState, detail, mountInfo, 'biz-mount-model-card');
    }
    const cloneChainBtn = root.querySelector('#biz-clone-building-chain');
    if (cloneChainBtn) {
      cloneChainBtn.addEventListener('click', () => openBuildingChainCloneWholeModal(detail, b));
    }
    const cloneFactionBtn = root.querySelector('#biz-clone-faction');
    if (cloneFactionBtn) {
      cloneFactionBtn.addEventListener('click', () => openFactionCloneModal(detail, b));
    }
    const createPlayableFactionBtn = root.querySelector('#biz-create-playable-faction');
    if (createPlayableFactionBtn) {
      createPlayableFactionBtn.addEventListener('click', () => openFactionPlayableCreateModal(detail, b));
    }
    bindUnitActionCard(root, b, detail, modelInfo);
    bindCampaignSelect(root, b);
    const techTreeBtn = root.querySelector('#biz-tech-tree');
    if (techTreeBtn) {
      techTreeBtn.addEventListener('click', () => {
        if (!S.techTree) S.techTree = {};
        S.techTree.campaign = b.campaign || detail.campaign || null;
        S.techTree.faction = detail.key;
        S.techTree.data = null;
        S.techTree.category = null;
        S.techTree.nodeDetails = {};
        AP.go('techtree');
      });
    }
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
    AP.$$('[data-biz-field-link-object]', root).forEach((btn) => {
      btn.addEventListener('click', () => {
        openBusinessObject(btn.dataset.bizFieldLinkObject, btn.dataset.bizFieldLinkKey);
      });
    });
    AP.$$('[data-biz-section-add]', root).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const section = findSection(detail, btn.dataset.bizSectionAdd);
        if (section) await openSectionAddModal(detail, section);
      });
    });
    AP.$$('[data-biz-section-action]', root).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const action = btn.dataset.bizSectionAction;
        if (action === 'faction_add_building_chain') {
          await openFactionAddBuildingChainModal(detail, b);
        } else if (action === 'building_chain_add_building') {
          await openBuildingChainAddBuildingModal(detail, b);
        }
      });
    });
    AP.$$('[data-biz-section-update]', root).forEach((btn) => {
      btn.addEventListener('click', async () => {
        const section = findSection(detail, btn.dataset.bizSectionUpdate);
        const item = section && (section.items || []).find((row) => row.key === btn.dataset.bizSectionRow);
        if (section && item) await openSectionEditModal(detail, section, item);
      });
    });
    AP.$$('[data-biz-section-delete]', root).forEach((btn) => {
      btn.addEventListener('click', () => {
        const section = findSection(detail, btn.dataset.bizSectionDelete);
        const item = section && (section.items || []).find((row) => row.key === btn.dataset.bizSectionRow);
        if (section && item) deleteSectionRow(detail, section, item);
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

  function closeSearchSelect(wrapper, restore = true) {
    const input = wrapper.querySelector('[data-search-select-input]');
    const hidden = wrapper.querySelector('input[type="hidden"]');
    const menu = wrapper.querySelector('[data-search-select-menu]');
    if (!menu) return;
    menu.classList.add('hidden');
    if (!restore || !input || !hidden) return;
    if (hidden.value === '') {
      input.value = '';
      return;
    }
    const option = Array.from(menu.querySelectorAll('.search-select-option')).find((item) => item.dataset.value === hidden.value);
    input.value = option ? option.textContent.trim() : hidden.value;
  }

  function showAllSearchOptions(wrapper) {
    const menu = wrapper.querySelector('[data-search-select-menu]');
    const empty = wrapper.querySelector('[data-search-select-empty]');
    if (!menu) return;
    menu.querySelectorAll('.search-select-option').forEach((option) => option.classList.remove('hidden'));
    if (empty) empty.classList.add('hidden');
  }

  function filterSearchSelect(wrapper) {
    const input = wrapper.querySelector('[data-search-select-input]');
    const menu = wrapper.querySelector('[data-search-select-menu]');
    const empty = wrapper.querySelector('[data-search-select-empty]');
    if (!input || !menu) return;
    const query = input.value.trim().toLowerCase();
    let visible = 0;
    menu.querySelectorAll('.search-select-option').forEach((option) => {
      const text = (option.dataset.search || option.textContent || '').toLowerCase();
      const match = !query || text.includes(query);
      option.classList.toggle('hidden', !match);
      if (match) visible += 1;
    });
    if (empty) empty.classList.toggle('hidden', visible > 0);
  }

  function positionSearchMenu(wrapper) {
    const input = wrapper.querySelector('[data-search-select-input]');
    const menu = wrapper.querySelector('[data-search-select-menu]');
    if (!input || !menu || menu.classList.contains('hidden')) return;
    const rect = input.getBoundingClientRect();
    const gap = 4;
    const margin = 8;
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth || 0;
    const viewportHeight = window.innerHeight || document.documentElement.clientHeight || 0;
    const width = Math.max(120, Math.min(rect.width, viewportWidth - margin * 2));
    const left = Math.max(margin, Math.min(rect.left, viewportWidth - width - margin));
    const below = viewportHeight - rect.bottom - gap - margin;
    const above = rect.top - gap - margin;
    const openAbove = below < 160 && above > below;
    const space = openAbove ? above : below;
    menu.style.position = 'fixed';
    menu.style.left = `${left}px`;
    menu.style.width = `${width}px`;
    menu.style.right = 'auto';
    menu.style.maxHeight = `${Math.max(80, Math.min(260, space))}px`;
    if (openAbove) {
      menu.style.top = 'auto';
      menu.style.bottom = `${viewportHeight - rect.top + gap}px`;
    } else {
      menu.style.top = `${rect.bottom + gap}px`;
      menu.style.bottom = 'auto';
    }
  }

  function selectSearchOption(wrapper, option) {
    const input = wrapper.querySelector('[data-search-select-input]');
    const hidden = wrapper.querySelector('input[type="hidden"]');
    const menu = wrapper.querySelector('[data-search-select-menu]');
    if (!input || !hidden) return;
    hidden.value = option.dataset.value || '';
    input.value = hidden.value === '' ? '' : option.textContent.trim();
    if (menu) menu.classList.add('hidden');
    input.blur();
  }

  async function renderEditInput(input, currentValue, id, opts = {}) {
    const spec = input || { kind: 'text' };
    const current = currentValue === null || currentValue === undefined ? '' : currentValue;
    if (spec.kind === 'boolean') {
      const truthy = current === true || current === 1 || String(current).toLowerCase() === 'true';
      return `<select id="${esc(id)}" class="input">
        <option value="true" ${truthy ? 'selected' : ''}>是 (true)</option>
        <option value="false" ${!truthy ? 'selected' : ''}>否 (false)</option>
      </select>`;
    }
    if (spec.kind === 'reference' && spec.table && spec.column) {
      let values = [];
      try {
        const data = await AP.get('/api/table/column-values' + AP.query({
          name: spec.table, column: spec.column, limit: spec.limit || 1000,
        }));
        values = (data.values || []).map((item) => ({
          value: String(item.value),
          label: item.label != null && String(item.label).trim() ? String(item.label) : String(item.value),
        }));
      } catch (_) {
        values = [];
      }
      if (!values.length) {
        return `<input id="${esc(id)}" class="input" value="${esc(AP.fmtVal(current))}" autocomplete="off">`;
      }
      const currentStr = String(current);
      const optionMap = new Map();
      values.forEach((item) => optionMap.set(item.value, item.label));
      if (current !== '' && current !== null && current !== undefined && !optionMap.has(currentStr)) {
        optionMap.set(currentStr, currentStr);
      }
      const sorted = Array.from(optionMap.entries()).sort((a, b) => (
        a[1].localeCompare(b[1], 'zh-Hans-CN') || a[0].localeCompare(b[0])
      ));
      const allowEmpty = spec.optional || currentStr === '';
      const currentLabel = optionMap.get(currentStr) || currentStr;
      const display = currentStr === '' ? '' : (
        currentLabel && currentLabel !== currentStr ? `${currentLabel} · ${currentStr}` : currentStr
      );
      const optionHtml = [
        allowEmpty
          ? '<button type="button" tabindex="-1" class="search-select-option" data-value="" data-search="空 清空" data-label="">（清空 / 空）</button>'
          : '',
        ...sorted.map(([value, label]) => {
          const text = label && label !== value ? `${label} · ${value}` : value;
          return `<button type="button" tabindex="-1" class="search-select-option" data-value="${esc(value)}" data-search="${esc(`${label} ${value}`.toLowerCase())}" data-label="${esc(label)}">${esc(text)}</button>`;
        }),
      ].join('');
      return `<div class="search-select" data-search-select>
        <input type="hidden" id="${esc(id)}" value="${esc(currentStr)}">
        <input type="text" class="input search-select-input" id="${esc(id)}-search" value="${esc(display)}" placeholder="搜索中文名或 key…" autocomplete="off" data-search-select-input>
        <div class="search-select-menu hidden" data-search-select-menu>
          ${optionHtml}
          <div class="search-select-empty hidden" data-search-select-empty>没有匹配项</div>
        </div>
      </div>`;
    }
    if (spec.kind === 'reference_options' && Array.isArray(spec.options)) {
      const values = spec.options.map((item) => ({
        value: String(item.value),
        label: item.label != null && String(item.label).trim() ? String(item.label) : String(item.value),
      }));
      if (!values.length) {
        return `<input id="${esc(id)}" class="input" value="${esc(AP.fmtVal(current))}" autocomplete="off">`;
      }
      const currentStr = String(current);
      const optionMap = new Map();
      values.forEach((item) => optionMap.set(item.value, item.label));
      if (current !== '' && current !== null && current !== undefined && !optionMap.has(currentStr)) {
        optionMap.set(currentStr, currentStr);
      }
      const sorted = Array.from(optionMap.entries()).sort((a, b) => (
        a[1].localeCompare(b[1], 'zh-Hans-CN') || a[0].localeCompare(b[0])
      ));
      const allowEmpty = spec.optional || currentStr === '';
      const currentLabel = optionMap.get(currentStr) || currentStr;
      const display = currentStr === '' ? '' : (
        currentLabel && currentLabel !== currentStr ? `${currentLabel} · ${currentStr}` : currentStr
      );
      const optionHtml = [
        allowEmpty
          ? '<button type="button" tabindex="-1" class="search-select-option" data-value="" data-search="空 清空" data-label="">（清空 / 空）</button>'
          : '',
        ...sorted.map(([value, label]) => {
          const text = label && label !== value ? `${label} · ${value}` : value;
          return `<button type="button" tabindex="-1" class="search-select-option" data-value="${esc(value)}" data-search="${esc(`${label} ${value}`.toLowerCase())}" data-label="${esc(label)}">${esc(text)}</button>`;
        }),
      ].join('');
      return `<div class="search-select" data-search-select>
        <input type="hidden" id="${esc(id)}" value="${esc(currentStr)}">
        <input type="text" class="input search-select-input" id="${esc(id)}-search" value="${esc(display)}" placeholder="搜索中文名或 key…" autocomplete="off" data-search-select-input>
        <div class="search-select-menu hidden" data-search-select-menu>
          ${optionHtml}
          <div class="search-select-empty hidden" data-search-select-empty>没有匹配项</div>
        </div>
      </div>`;
    }
    if (spec.kind === 'number') {
      const step = spec.integer ? '1' : 'any';
      const value = current === '' ? '' : AP.fmtVal(current);
      return `<input id="${esc(id)}" class="input" type="number" step="${step}" value="${esc(value)}" autocomplete="off">`;
    }
    const text = current === '' ? '' : AP.fmtVal(current);
    if (opts.textarea || text.length > 80) {
      return `<textarea id="${esc(id)}" class="input">${esc(text)}</textarea>`;
    }
    return `<input id="${esc(id)}" class="input" value="${esc(text)}" autocomplete="off">`;
  }

  async function refreshAfterBusinessEdit() {
    try { await AP.refreshProjectSession(); } catch (_) { /* keep current session if refresh fails */ }
    try { await AP.refreshOverview(); } catch (_) { /* overview refreshes on next view */ }
    S.business.detail = null;
    S.business.types = null;
    await AP.renderView();
  }

  async function openFactionAddBuildingChainModal(detail, b) {
    const campaign = detail.campaign || b.campaign || 'main_attila';
    const chainSection = findSection(detail, 'available_building_chains');
    const existing = new Set(((chainSection && chainSection.items) || []).map((item) => item.key));
    let selectedChain = '';
    let selectedDisplay = '';
    let loadSeq = 0;
    const modal = AP.showModal({
      title: `添加建筑链：${detail.display || detail.key}`,
      subtitle: `只影响当前派系 · 当前战役：${campaign}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">
          只会在当前战役范围内让这个派系获得该建筑链，并保留它现有的可用建筑链；不会修改其他派系或共享可用性集合。
        </div>
        <div class="field">
          <label class="field-label" for="faction-chain-search">搜索建筑链</label>
          <input id="faction-chain-search" class="input" placeholder="按名称或 key 搜索…" autocomplete="off">
        </div>
        <div id="faction-chain-results" class="stack" style="max-height:360px;overflow:auto"></div>
        <div id="faction-chain-selected" class="faint small">尚未选择</div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '添加建筑链', primary: true,
          onClick: async (close) => {
            if (!selectedChain) throw new Error('请先选择要添加的建筑链');
            const result = await AP.post('/api/business/faction/add-building-chain', {
              faction: detail.key, chain: selectedChain, campaign,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast(`已添加建筑链：${result.chain || selectedChain}`, 'success', { ms: 5000 });
            return true;
          },
        },
      ],
    });
    const search = modal.body.querySelector('#faction-chain-search');
    const results = modal.body.querySelector('#faction-chain-results');
    const selected = modal.body.querySelector('#faction-chain-selected');
    async function loadChains(q) {
      if (!results) return;
      const seq = ++loadSeq;
      results.innerHTML = '<div class="faint small">加载建筑链…</div>';
      try {
        const data = await AP.get('/api/objects' + AP.query({
          type: 'building_chains', q: q || '', limit: 100,
        }));
        if (seq !== loadSeq) return;
        const items = (data.items || []).filter((item) => !existing.has(item.key));
        results.innerHTML = items.length
          ? items.map((item) => (
            `<button class="btn btn-sm btn-ghost" data-pick-chain="${esc(item.key)}" title="${esc(item.key)}" style="text-align:left">${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span></button>`
          )).join('')
          : '<div class="faint small">没有可添加的匹配建筑链。</div>';
      } catch (e) {
        if (seq === loadSeq) results.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      }
    }
    if (search) {
      search.addEventListener('input', AP.debounce(() => loadChains(search.value.trim()), 250));
    }
    if (results) {
      results.addEventListener('click', (ev) => {
        const btn = ev.target.closest('[data-pick-chain]');
        if (!btn) return;
        selectedChain = btn.dataset.pickChain || '';
        selectedDisplay = btn.textContent.trim();
        if (selected) selected.textContent = '已选择：' + selectedDisplay;
      });
    }
    await loadChains('');
  }

  async function openFactionCloneModal(detail, b) {
    const modal = AP.showModal({
      title: `克隆派系数据：${detail.display || detail.key}`,
      subtitle: `源派系：${detail.key}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice warn small">
          此操作只复制派系数据：<span class="mono">factions</span> 主行、派系组/政党关联、旗帜、颜色、CAI 个性覆盖和 loc。它<strong>不会修改 startpos</strong>，所以新派系不会自动出现在新战役里；要作为战役派系使用，还需要生成/写入 startpos、胜利条件、章节任务和派系脚本。
        </div>
        <div class="form-grid">
          <div class="field"><label class="field-label" for="fac-clone-key">新派系 key *</label>
            <input id="fac-clone-key" class="input mono" placeholder="cj_..." autocomplete="off"></div>
          <div class="field"><label class="field-label" for="fac-clone-name">新派系显示名 *</label>
            <input id="fac-clone-name" class="input" autocomplete="off"></div>
          <div class="field"><label class="field-label" for="fac-clone-adj">屏幕形容词</label>
            <input id="fac-clone-adj" class="input" placeholder="留空沿用模板" autocomplete="off"></div>
        </div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '克隆派系数据', primary: true,
          onClick: async (close) => {
            const newKey = modal.body.querySelector('#fac-clone-key').value.trim();
            const name = modal.body.querySelector('#fac-clone-name').value.trim();
            const adjective = modal.body.querySelector('#fac-clone-adj').value.trim();
            if (!newKey) throw new Error('请填写新派系 key');
            if (!name) throw new Error('请填写新派系显示名');
            const result = await AP.post('/api/business/faction/clone', {
              source_faction: detail.key, faction: newKey, display_name: name,
              screen_adjective: adjective,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast(`已克隆派系数据：${result.faction || newKey}（startpos 未修改）`, 'success', { ms: 9000 });
            return true;
          },
        },
      ],
    });
  }

  async function openFactionPlayableCreateModal(detail, b) {
    let sourceInfo = null;
    let sourcePackPath = '';
    let unownedRegions = [];
    let modal = null;
    const sourceAction = async (message, withExtract) => {
      modal.body.innerHTML = `<div class="stack" style="gap:10px">
        <div class="notice warn">${esc(message)}</div>
        ${withExtract ? '<div><button class="btn" id="fac-create-extract-source">抽取 startpos 源表包</button></div>' : ''}
        <div class="faint small">抽取来源是游戏当前 startpos；如果当前游戏没有加载包含工程自定义派系的 startpos，抽取结果中不会包含它们。</div>
      </div>`;
      const extract = modal.body.querySelector('#fac-create-extract-source');
      if (extract) {
        extract.addEventListener('click', async () => {
          extract.disabled = true;
          try {
            await AP.post('/api/startpos/extract-source', { campaign: 'main_attila' });
            await loadSource();
          } catch (e) {
            extract.disabled = false;
            AP.toast(e.message || String(e), 'error');
          }
        });
      }
    };
    const loadSource = async () => {
      const status = await AP.get('/api/startpos' + AP.query({ campaign: 'main_attila' }));
      const source = status.source_template;
      if (!source || !source.path) {
        sourceInfo = null;
        await sourceAction('还没有 startpos 源表包。先抽取一次，才能选择模板派系和目标无主地区。', true);
        return;
      }
      sourcePackPath = source.path;
      const inspect = await AP.post('/api/startpos/inspect-source', {
        pack_path: sourcePackPath, campaign: 'main_attila',
      });
      sourceInfo = (inspect.factions || []).find((item) => item.key === detail.key) || null;
      unownedRegions = inspect.unowned_regions || [];
      if (!sourceInfo) {
        await sourceAction(`当前 startpos 源表包里没有派系 ${detail.key}。请使用包含该派系的 startpos 源表包，或重新抽取当前游戏 startpos。`, true);
        return;
      }
      if (!unownedRegions.length) {
        await sourceAction('当前 startpos 源表包里没有无主地区，无法为这个新派系选择开局首都。', false);
        return;
      }
      const preferredRegion = unownedRegions.some((item) => item.region === 'att_reg_dacia_apulum')
        ? 'att_reg_dacia_apulum' : (unownedRegions[0] || {}).region || '';
      const regionOptions = unownedRegions.map((item) => (
        `<option value="${esc(item.region || '')}" ${item.region === preferredRegion ? 'selected' : ''}>${esc(item.region || '')} · 定居点 ${esc(item.settlement_id || '')}</option>`
      )).join('');
      modal.body.innerHTML = `<div class="stack" style="gap:12px">
        <div class="notice warn small">
          这个操作会先在当前工程克隆派系数据库数据（派系、政党/派系组关联、旗帜/颜色、CAI、科技节点、loc），再生成包含新派系 startpos 源表和必要 DB 文件的新源表包；同时把源派系的<strong>章节任务定义、派系 Lua 和开场脚本</strong>克隆并写入当前工程。它<strong>不会自动启动游戏</strong>。
        </div>
        <div class="notice warn small">
          <strong>startpos 需要进一次游戏生成：</strong>生成源表包后，请手动复制到游戏 data 目录，在 Startpos 页开始生成并启动一次 Attila；等生成结束并完全退出游戏后，再回到 Startpos 页收集结果并加入工程。
        </div>
        <div class="form-grid">
          <div class="field wide"><label class="field-label">源派系</label><div class="small">${esc(detail.display || detail.key)} <span class="mono faint">${esc(detail.key)}</span></div></div>
          <div class="field"><label class="field-label" for="fac-play-key">新派系 key *</label>
            <input id="fac-play-key" class="input mono" placeholder="cj_fact_..." autocomplete="off"></div>
          <div class="field"><label class="field-label" for="fac-play-name">显示名 *</label>
            <input id="fac-play-name" class="input" autocomplete="off"></div>
          <div class="field"><label class="field-label" for="fac-play-id">新派系数字 ID</label>
            <input id="fac-play-id" class="input mono" placeholder="留空自动生成" autocomplete="off"></div>
          <div class="field"><label class="field-label" for="fac-play-region">目标无主地区 *</label>
            <select id="fac-play-region" class="input">${regionOptions}</select></div>
          <div class="field wide"><label class="field-label">startpos 源表包</label>
            <div class="mono small" style="word-break:break-all">${esc(sourcePackPath)}</div></div>
        </div>
        <div class="field-hint">新派系数据会使用当前派系的子文化、军事组、政党和模板数据；模板的科技节点会克隆到新派系。</div>
      </div>`;
      const localSave = modal.overlay.querySelector('.modal-actions .btn-primary');
      if (localSave) localSave.disabled = false;
    };
    modal = AP.showModal({
      title: `新建可玩派系：${detail.display || detail.key}`,
      subtitle: `源派系：${detail.key} · 数据库 + startpos 源表`,
      wide: true,
      html: '<div class="empty-state">加载 startpos 源表包…</div>',
      actions: [
        { label: '取消' },
        {
          label: '克隆数据并生成 startpos', primary: true,
          onClick: async (close) => {
            if (!sourceInfo || !sourcePackPath) throw new Error('startpos 源表包尚未就绪');
            const newKey = (modal.body.querySelector('#fac-play-key') || {}).value || '';
            const name = (modal.body.querySelector('#fac-play-name') || {}).value || '';
            const factionId = (modal.body.querySelector('#fac-play-id') || {}).value || '';
            const targetRegion = (modal.body.querySelector('#fac-play-region') || {}).value || '';
            if (!newKey.trim()) throw new Error('请填写新派系 key');
            if (!name.trim()) throw new Error('请填写显示名');
            if (!targetRegion) throw new Error('请选择目标无主地区');
            await AP.post('/api/business/faction/clone', {
              source_faction: detail.key, faction: newKey.trim(),
              display_name: name.trim(),
            });
            const startpos = await AP.post('/api/startpos/clone-faction', {
              pack_path: sourcePackPath, campaign: 'main_attila',
              source_faction: detail.key, faction: newKey.trim(),
              target_region: targetRegion, faction_id: factionId.trim(),
            });
            close();
            await refreshAfterBusinessEdit();
            const issues = startpos.validation_issues || [];
            AP.showModal({
              title: `已创建可玩新派系：${startpos.faction}`,
              subtitle: `新派系 ID ${startpos.faction_id} · 目标地区 ${startpos.target_region}`,
              wide: true,
              html: `<div class="stack" style="gap:10px">
                <div class="notice success">新派系数据库数据已写入当前工程，startpos 源表包已生成。</div>
                <div class="startpos-state-line">startpos 源表包：<span class="mono" style="word-break:break-all">${esc(startpos.pack_path || '')}</span></div>
                <div class="startpos-state-line">角色 ${esc(startpos.characters || 0)} 个 · 陆军单位 ${esc(startpos.land_units || 0)} 个 · 科技 ${esc(startpos.technologies || 0)} 个</div>
                <div class="startpos-state-line">章节任务 ${esc((startpos.chapter_missions || []).length)} 个 · 战役脚本/任务文件 ${esc((startpos.campaign_files || []).length)} 个</div>
                <div class="startpos-state-line">startpos 校验问题：${esc(issues.length)} 个</div>
                ${(startpos.warnings || []).map((item) => `<div class="notice warn small">${esc(item)}</div>`).join('')}
                <div class="notice small">
                  <div><b>下一步：</b>把上面的源表包手动复制到游戏 data 目录，在 Startpos 页选择它，依次校验 → 开始生成 → <b>启动一次游戏</b> → 游戏结束并完全退出 → 收集结果 → 加入工程。</div>
                  <div style="margin-top:4px">章节任务、派系 Lua 和开场脚本已写入当前工程；导出工程 pack 时一起生效。startpos 生成不能只靠工作台，必须进一次游戏。</div>
                </div>
              </div>`,
              actions: [{ label: '关闭' }],
            });
            return false;
          },
        },
      ],
    });
    const saveButton = modal.overlay.querySelector('.modal-actions .btn-primary');
    if (saveButton) saveButton.disabled = true;
    try {
      await loadSource();
      if (saveButton && sourceInfo) saveButton.disabled = false;
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
    }
  }

  async function openBuildingChainAddBuildingModal(detail, b) {
    const modal = AP.showModal({
      title: `新增建筑：${detail.display || detail.key}`,
      subtitle: `当前建筑链：${detail.key}`,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">选择新增方式。克隆会保持源等级并复制全部关联数据；手填可一次填写建筑等级和全部关联；加入已有建筑只改 chain。</div>
        <button class="btn" data-bld-add-mode="clone" style="text-align:left;display:block">
          <strong>克隆当前链内的现有建筑等级</strong>
          <div class="faint small">选择当前链里的一个等级作为模板，生成新等级；等级不变，升级双向连接和全部关联数据一并复制。</div>
        </button>
        <button class="btn" data-bld-add-mode="manual" style="text-align:left;display:block">
          <strong>完整手填新建筑</strong>
          <div class="faint small">填写 building_levels 全部字段、文化变体、效果、可招募兵种、科技、升级/降级、驻军、建筑集、地图显示和 loc。</div>
        </button>
        <button class="btn" data-bld-add-mode="existing" style="text-align:left;display:block">
          <strong>加入已有建筑等级</strong>
          <div class="faint small">选择一个已有等级，只把 building_levels.chain 改为当前链；原链会失去该等级。</div>
        </button>
      </div>`,
      actions: [{ label: '取消' }],
    });
    modal.body.querySelectorAll('[data-bld-add-mode]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const mode = btn.dataset.bldAddMode;
        modal.close();
        if (mode === 'clone') await openBuildingChainCloneModal(detail, b);
        else if (mode === 'manual') await openBuildingChainManualModal(detail, b);
        else if (mode === 'existing') await openBuildingChainExistingModal(detail, b);
      });
    });
  }

  async function openBuildingChainCloneModal(detail, b) {
    const section = findSection(detail, 'levels');
    const items = (section && section.items) || [];
    if (!items.length) {
      AP.toast('当前建筑链没有可用于克隆的建筑等级', 'error');
      return;
    }
    const options = items.map((item) => {
      const level = (item.data || {}).level;
      return `<option value="${esc(item.key)}">${esc(item.display || item.key)} · ${esc(item.key)} · level ${esc(level === undefined || level === null ? '' : level)}</option>`;
    }).join('');
    const modal = AP.showModal({
      title: `克隆建筑等级：${detail.display || detail.key}`,
      subtitle: '源建筑必须位于当前建筑链内',
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">克隆会保持源等级（level 不变），并复制文化变体、效果、可招募兵种、所需科技、升级/降级、驻军、需求组、建筑集、地图显示和 loc。升级连接双向复制；降级表只有 from 主键，只复制新等级自己的降级边。</div>
        <div class="form-grid">
          <div class="field wide"><label class="field-label" for="bld-clone-source">源建筑等级 *</label>
            <select id="bld-clone-source" class="input">${options}</select></div>
          <div class="field"><label class="field-label" for="bld-clone-key">新建筑等级 key *</label>
            <input id="bld-clone-key" class="input mono" placeholder="cj_..." autocomplete="off"></div>
          <div class="field"><label class="field-label" for="bld-clone-name">显示名 *</label>
            <input id="bld-clone-name" class="input" autocomplete="off"></div>
        </div>
        <div class="faint small">新 key 不能与现有建筑等级重复；克隆后可在建筑详情继续修改。</div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '克隆并新增', primary: true,
          onClick: async (close) => {
            const source = modal.body.querySelector('#bld-clone-source').value;
            const newKey = modal.body.querySelector('#bld-clone-key').value.trim();
            const name = modal.body.querySelector('#bld-clone-name').value.trim();
            if (!source) throw new Error('请选择源建筑等级');
            if (!newKey) throw new Error('请填写新建筑等级 key');
            if (!name) throw new Error('请填写显示名');
            const result = await AP.post('/api/business/building-chain/add-building', {
              chain: detail.key, mode: 'clone', source_level: source,
              new_key: newKey, display_name: name,
            });
            close();
            await refreshAfterBusinessEdit();
            const warning = (result.warnings || []).join('；');
            AP.toast(`已克隆并新增：${result.level_key || newKey}${warning ? '（' + warning + '）' : ''}`, 'success', { ms: 8000 });
            return true;
          },
        },
      ],
    });
  }

  async function openBuildingChainExistingModal(detail, b) {
    let selectedKey = '';
    let selectedDisplay = '';
    let loadSeq = 0;
    const modal = AP.showModal({
      title: `加入已有建筑：${detail.display || detail.key}`,
      subtitle: `目标建筑链：${detail.key}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice warn small">只修改 building_levels.chain。该建筑会从原建筑链移走，原有的文化变体、效果、升级关系、地图显示等保持不变；如果原链只有一个 0 级建筑，会导致原链缺 0 级。</div>
        <div class="field">
          <label class="field-label" for="bld-existing-search">搜索建筑等级</label>
          <input id="bld-existing-search" class="input" placeholder="按名称或 key 搜索…" autocomplete="off">
        </div>
        <div id="bld-existing-results" class="stack" style="max-height:360px;overflow:auto"></div>
        <div id="bld-existing-selected" class="faint small">尚未选择</div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '加入当前建筑链', primary: true,
          onClick: async (close) => {
            if (!selectedKey) throw new Error('请先选择一个已有建筑等级');
            const result = await AP.post('/api/business/building-chain/add-building', {
              chain: detail.key, mode: 'existing', level_key: selectedKey,
            });
            close();
            await refreshAfterBusinessEdit();
            const warning = (result.warnings || []).join('；');
            AP.toast(`已加入建筑链：${result.level_key || selectedKey}${warning ? '（' + warning + '）' : ''}`, 'success', { ms: 7000 });
            return true;
          },
        },
      ],
    });
    const search = modal.body.querySelector('#bld-existing-search');
    const results = modal.body.querySelector('#bld-existing-results');
    const selected = modal.body.querySelector('#bld-existing-selected');
    async function loadOptions(q) {
      if (!results) return;
      const seq = ++loadSeq;
      results.innerHTML = '<div class="faint small">加载建筑等级…</div>';
      try {
        const data = await AP.get('/api/business/building-levels' + AP.query({
          chain: '', exclude_chain: detail.key, q: q || '', limit: 200,
        }));
        if (seq !== loadSeq) return;
        const items = data.items || [];
        results.innerHTML = items.length
          ? items.map((item) => (
            `<button class="btn btn-sm btn-ghost" data-pick-building="${esc(item.key)}" title="${esc(item.key)}" style="text-align:left;display:block">${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span><span class="faint small"> · 链 ${esc(item.chain || '')} · level ${esc(item.level)}</span></button>`
          )).join('')
          : '<div class="faint small">没有匹配的建筑等级。</div>';
      } catch (e) {
        if (seq === loadSeq) results.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      }
    }
    if (search) search.addEventListener('input', AP.debounce(() => loadOptions(search.value.trim()), 250));
    if (results) {
      results.addEventListener('click', (ev) => {
        const btn = ev.target.closest('[data-pick-building]');
        if (!btn) return;
        selectedKey = btn.dataset.pickBuilding || '';
        selectedDisplay = btn.textContent.trim();
        if (selected) selected.textContent = '已选择：' + selectedDisplay;
      });
    }
    await loadOptions('');
  }

  async function openBuildingChainCloneWholeModal(detail, b) {
    const levels = ((findSection(detail, 'levels') || {}).items || []).length;
    const modal = AP.showModal({
      title: `克隆建筑链：${detail.display || detail.key}`,
      subtitle: `源建筑链：${detail.key}`,
      wide: true,
      html: `<div class="stack" style="gap:10px">
        <div class="notice small">
          复制当前链的完整等级、等级关联数据、链槽位、链效果、可用性集合和 loc；新等级 key = 前缀 + 源等级 key。新链沿用同一超级建筑链；源链的可用性集合成员会复制给新链。
        </div>
        <div class="form-grid">
          <div class="field wide"><label class="field-label">源建筑链</label><div class="mono small">${esc(detail.key)} · ${esc(levels)} 个等级</div></div>
          <div class="field"><label class="field-label" for="bld-chain-clone-key">新建筑链 key *</label>
            <input id="bld-chain-clone-key" class="input mono" placeholder="cj_..." autocomplete="off"></div>
          <div class="field"><label class="field-label" for="bld-chain-clone-name">新建筑链显示名 *</label>
            <input id="bld-chain-clone-name" class="input" value="${esc(detail.display || '')}" autocomplete="off"></div>
          <div class="field"><label class="field-label" for="bld-chain-clone-prefix">等级 key 前缀 *</label>
            <input id="bld-chain-clone-prefix" class="input mono" value="cj_" autocomplete="off">
            <div class="field-hint">新等级 key = 前缀 + 源等级 key；发生冲突会拒绝保存。</div></div>
        </div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '克隆整条链', primary: true,
          onClick: async (close) => {
            const newKey = modal.body.querySelector('#bld-chain-clone-key').value.trim();
            const name = modal.body.querySelector('#bld-chain-clone-name').value.trim();
            const prefix = modal.body.querySelector('#bld-chain-clone-prefix').value.trim();
            if (!newKey) throw new Error('请填写新建筑链 key');
            if (!name) throw new Error('请填写新建筑链显示名');
            if (!prefix) throw new Error('请填写等级 key 前缀');
            const result = await AP.post('/api/business/building-chain/clone', {
              source_chain: detail.key, chain: newKey, display_name: name, level_prefix: prefix,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast(`已克隆建筑链：${result.chain || newKey}（${AP.fmtCount(result.levels)} 个等级）`, 'success', { ms: 7000 });
            return true;
          },
        },
      ],
    });
  }

  async function openUnitCreateModal() {
    let spec = null;
    let modal = null;
    let templateKey = '';
    const uidBase = `uc${Date.now().toString(36)}`;
    let uidSeq = 0;
    let specById = new Map();
    let templateResults = null;
    let templateSelected = null;
    const fieldHtml = async (field, id, value) => {
      const input = await renderEditInput(field.input || { kind: 'text' }, value === undefined || value === null ? '' : value, id);
      const hint = field.auto ? '<div class="field-hint">留空由后端自动生成</div>' : '';
      return `<div class="field"><label class="field-label" for="${esc(id)}">${esc(field.label || field.name)}${field.required ? ' *' : ''}</label>${input}${hint}</div>`;
    };
    const associationRowHtml = async (assocSpec, uid, rowData) => {
      const fields = [];
      for (const field of assocSpec.fields) {
        if (field.hidden) continue;
        const id = `uc-${assocSpec.id}-${uid}-${field.name}`;
        const value = rowData && Object.prototype.hasOwnProperty.call(rowData, field.name)
          ? rowData[field.name] : field.default;
        fields.push(await fieldHtml(field, id, value));
      }
      return `<div class="card panel" data-uc-row="${esc(assocSpec.id)}" data-uid="${esc(uid)}" style="padding:10px;margin:8px 0">
        <div class="section-head" style="margin-bottom:6px">
          <div><span class="section-title" style="font-size:13px">${esc(assocSpec.name_zh)}</span></div>
          <button class="btn btn-sm btn-danger" data-uc-assoc-remove>删除此行</button>
        </div>
        <div class="form-grid">${fields.join('')}</div>
      </div>`;
    };
    const addAssociationRow = async (assocSpec, rowData = {}) => {
      const holder = modal && modal.body.querySelector(`#uc-rows-${assocSpec.id}`);
      if (!holder) return;
      const uid = `${uidBase}${++uidSeq}`;
      holder.insertAdjacentHTML('beforeend', await associationRowHtml(assocSpec, uid, rowData));
    };
    const collectBase = (base) => {
      const data = {};
      for (const field of base.fields) {
        if (field.hidden) continue;
        const el = modal.body.querySelector(`#uc-${base.table}-${field.name}`);
        if (!el) continue;
        if (field.auto && el.value === '') continue;
        data[field.name] = el.value;
      }
      return data;
    };
    const collectAssoc = (assocSpec) => {
      const rows = [];
      modal.body.querySelectorAll(`[data-uc-row="${assocSpec.id}"]`).forEach((rowEl) => {
        const uid = rowEl.dataset.uid;
        const item = {};
        for (const field of assocSpec.fields) {
          if (field.hidden) continue;
          const el = modal.body.querySelector(`#uc-${assocSpec.id}-${uid}-${field.name}`);
          if (!el) continue;
          if (field.auto && el.value === '') continue;
          item[field.name] = el.value;
        }
        rows.push(item);
      });
      return rows;
    };
    modal = AP.showModal({
      title: '新建兵种',
      subtitle: '完整填写 main_units / land_units 数据，模型和单位卡从模板兵种复用',
      wide: true,
      html: '<div class="empty-state">加载兵种字段…</div>',
      actions: [
        { label: '取消' },
        {
          label: '保存新兵种', primary: true,
          onClick: async (close) => {
            if (!spec) throw new Error('表单尚未加载完成');
            const unit = (modal.body.querySelector('#uc-unit-key') || {}).value || '';
            const landUnit = (modal.body.querySelector('#uc-land-key') || {}).value || '';
            const display = (modal.body.querySelector('#uc-display-name') || {}).value || '';
            if (!unit.trim()) throw new Error('请填写新兵种 key');
            if (!display.trim()) throw new Error('请填写兵种显示名');
            if (!templateKey) throw new Error('请选择模型/单位卡模板兵种');
            const payload = {
              unit: unit.trim(), land_unit: landUnit.trim(), display_name: display.trim(),
              model_template_unit: templateKey,
            };
            for (const base of spec.bases) payload[base.table] = collectBase(base);
            for (const assocSpec of spec.associations) payload[assocSpec.id] = collectAssoc(assocSpec);
            const result = await AP.post('/api/business/unit/create', payload);
            close();
            await refreshAfterBusinessEdit();
            const warning = (result.warnings || []).join('；');
            AP.toast(`已新建兵种：${result.unit}${warning ? '（' + warning + '）' : ''}`, 'success', { ms: 9000 });
            return true;
          },
        },
      ],
    });
    try {
      spec = await AP.get('/api/business/unit/form-spec');
      specById = new Map(spec.associations.map((item) => [item.id, item]));
      let baseHtml = '';
      for (const base of spec.bases) {
        const fields = [];
        for (const field of base.fields) {
          if (field.hidden) continue;
          fields.push(await fieldHtml(field, `uc-${base.table}-${field.name}`, field.default));
        }
        baseHtml += `<details class="card panel" style="margin-top:10px" open>
          <summary class="small" style="cursor:pointer">${esc(base.name_zh)}</summary>
          <div class="form-grid" style="margin-top:8px">${fields.join('')}</div>
        </details>`;
      }
      const assocHtml = spec.associations.map((assocSpec) => {
        const requiredNote = assocSpec.required_any && assocSpec.required_any.length
          ? `（至少填写一个限定：${assocSpec.required_any.join(' / ')}）` : '';
        return `<details class="card panel" style="margin-top:10px">
          <summary class="small" style="cursor:pointer">${esc(assocSpec.name_zh)}${esc(requiredNote)}</summary>
          <div class="stack" style="gap:6px;margin-top:8px">
            <div><button class="btn btn-sm" data-uc-assoc-add="${esc(assocSpec.id)}">添加${esc(assocSpec.name_zh)}行</button></div>
            <div id="uc-rows-${esc(assocSpec.id)}"></div>
          </div>
        </details>`;
      }).join('');
      modal.body.innerHTML = `<div class="stack" style="gap:12px;max-height:72vh;overflow:auto">
        <div class="notice small">
          带 * 为必填。模型/单位卡模板只复制 <span class="mono">unit_variants</span>（以及其中的 variant / unit_card 绑定），不会复制模板的兵种数值、技能、军事组、建筑解锁或权限。新兵种至少需要一组军事组许可和一条可招募建筑行才会在战役招募/自定义战斗中出现。
        </div>
        <div class="form-grid">
          <div class="field"><label class="field-label" for="uc-unit-key">新兵种 key *</label>
            <input id="uc-unit-key" class="input mono" placeholder="cj_..." autocomplete="off"></div>
          <div class="field"><label class="field-label" for="uc-land-key">新陆地单位 key</label>
            <input id="uc-land-key" class="input mono" placeholder="留空则与新兵种 key 相同" autocomplete="off"></div>
          <div class="field"><label class="field-label" for="uc-display-name">兵种显示名 *</label>
            <input id="uc-display-name" class="input" autocomplete="off"></div>
          <div class="field wide"><label class="field-label" for="uc-template-search">模型/单位卡模板兵种 *</label>
            <input id="uc-template-search" class="input" placeholder="搜索兵种名称或 key…" autocomplete="off">
            <div id="uc-template-results" class="stack" style="max-height:180px;overflow:auto;margin-top:6px"></div>
            <div id="uc-template-selected" class="faint small">尚未选择</div></div>
        </div>
        ${baseHtml}
        ${assocHtml}
      </div>`;
      templateResults = modal.body.querySelector('#uc-template-results');
      templateSelected = modal.body.querySelector('#uc-template-selected');
      const templateSearch = modal.body.querySelector('#uc-template-search');
      const loadTemplateOptions = async (q) => {
        if (!templateResults) return;
        if (templateSelected && !templateKey) templateSelected.textContent = '正在搜索模板兵种…';
        try {
          const data = await AP.get('/api/objects' + AP.query({ type: 'units', q: q || '', limit: 30 }));
          const items = data.items || [];
          templateResults.innerHTML = items.map((item) => (
            `<button class="btn btn-sm btn-ghost" data-pick-unit-template="${esc(item.key)}" title="${esc(item.key)}" style="text-align:left;display:block">${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span></button>`
          )).join('') || '<div class="faint small">没有匹配的兵种。</div>';
          if (templateSelected && !templateKey) templateSelected.textContent = items.length
            ? `找到 ${items.length} 个模板兵种，点击选择` : '没有匹配的模板兵种';
        } catch (e) {
          templateResults.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
        }
      };
      if (templateSearch) {
        templateSearch.addEventListener('input', AP.debounce(() => loadTemplateOptions(templateSearch.value.trim()), 250));
      }
      if (templateResults) {
        templateResults.addEventListener('click', (ev) => {
          const btn = ev.target.closest('[data-pick-unit-template]');
          if (!btn) return;
          templateKey = btn.dataset.pickUnitTemplate || '';
          if (templateSelected) templateSelected.textContent = '已选择：' + btn.textContent.trim();
        });
      }
      await loadTemplateOptions('');
      modal.body.addEventListener('click', async (ev) => {
        const add = ev.target.closest('[data-uc-assoc-add]');
        if (add) {
          const assocSpec = specById.get(add.dataset.ucAssocAdd);
          if (assocSpec) await addAssociationRow(assocSpec, {});
          return;
        }
        const remove = ev.target.closest('[data-uc-assoc-remove]');
        if (remove) {
          const rowEl = remove.closest('[data-uc-row]');
          if (rowEl) rowEl.remove();
        }
      });
      for (const assocSpec of spec.associations) {
        for (let i = 0; i < (assocSpec.min_rows || 0); i++) await addAssociationRow(assocSpec, {});
      }
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
    }
  }

  async function openBuildingChainManualModal(detail, b) {
    let spec = null;
    const uidBase = `bldm${Date.now().toString(36)}`;
    let uidSeq = 0;
    let specById = new Map();
    let modal = null;
    const fieldId = (prefix, field) => `${prefix}-${field.name}`;
    const fieldHtml = async (field, id, value) => {
      const input = await renderEditInput(field.input || { kind: 'text' }, value === undefined || value === null ? '' : value, id);
      const hint = field.auto ? '<div class="field-hint">留空由后端自动生成</div>' : '';
      return `<div class="field"><label class="field-label" for="${esc(id)}">${esc(field.label || field.name)}${field.required ? ' *' : ''}</label>${input}${hint}</div>`;
    };
    const associationRowHtml = async (assocSpec, uid, rowData) => {
      const fields = [];
      for (const field of assocSpec.fields) {
        if (field.hidden) continue;
        const id = `bld-${assocSpec.id}-${uid}-${field.name}`;
        const value = rowData && Object.prototype.hasOwnProperty.call(rowData, field.name)
          ? rowData[field.name] : field.default;
        fields.push(await fieldHtml(field, id, value));
      }
      return `<div class="card panel" data-bld-row="${esc(assocSpec.id)}" data-uid="${esc(uid)}" style="padding:10px;margin:8px 0">
        <div class="section-head" style="margin-bottom:6px">
          <div><span class="section-title" style="font-size:13px">${esc(assocSpec.name_zh)}</span></div>
          <button class="btn btn-sm btn-danger" data-bld-assoc-remove>删除此行</button>
        </div>
        <div class="form-grid">${fields.join('')}</div>
      </div>`;
    };
    const addAssociationRow = async (assocSpec, rowData = {}) => {
      const holder = modal && modal.body.querySelector(`#bld-rows-${assocSpec.id}`);
      if (!holder) return;
      const uid = `${uidBase}${++uidSeq}`;
      holder.insertAdjacentHTML('beforeend', await associationRowHtml(assocSpec, uid, rowData));
    };
    const collectPayload = () => {
      if (!spec) throw new Error('表单尚未加载完成');
      const building = {};
      for (const field of spec.base.fields) {
        if (field.hidden) continue;
        const el = modal.body.querySelector('#bld-base-' + field.name);
        if (!el) continue;
        if (field.auto && el.value === '') continue;
        building[field.name] = el.value;
      }
      const newKey = (modal.body.querySelector('#bld-manual-key') || {}).value || '';
      const displayName = (modal.body.querySelector('#bld-text-display_name') || {}).value || '';
      building.level_name = newKey.trim();
      building.chain = detail.key;
      const payload = {
        chain: detail.key, mode: 'manual', building,
        display_name: displayName.trim(),
        short_description: ((modal.body.querySelector('#bld-text-short_description') || {}).value || '').trim(),
        flavour: ((modal.body.querySelector('#bld-text-flavour') || {}).value || '').trim(),
        description: ((modal.body.querySelector('#bld-text-description') || {}).value || '').trim(),
      };
      for (const assocSpec of spec.associations) {
        const rows = [];
        modal.body.querySelectorAll(`[data-bld-row="${assocSpec.id}"]`).forEach((rowEl) => {
          const uid = rowEl.dataset.uid;
          const item = {};
          for (const field of assocSpec.fields) {
            if (field.hidden) continue;
            const el = modal.body.querySelector(`#bld-${assocSpec.id}-${uid}-${field.name}`);
            if (!el) continue;
            if (field.auto && el.value === '') continue;
            item[field.name] = el.value;
          }
          rows.push(item);
        });
        payload[assocSpec.id] = rows;
      }
      return payload;
    };
    modal = AP.showModal({
      title: `完整手填建筑：${detail.display || detail.key}`,
      subtitle: `目标建筑链：${detail.key}`,
      wide: true,
      html: '<div class="empty-state">加载建筑字段…</div>',
      actions: [
        { label: '取消' },
        {
          label: '保存新增', primary: true,
          onClick: async (close) => {
            const payload = collectPayload();
            const result = await AP.post('/api/business/building-chain/add-building', payload);
            close();
            await refreshAfterBusinessEdit();
            const warning = (result.warnings || []).join('；');
            AP.toast(`已新增建筑等级：${result.level_key || payload.building.level_name}${warning ? '（' + warning + '）' : ''}`, 'success', { ms: 8000 });
            return true;
          },
        },
      ],
    });
    try {
      spec = await AP.get('/api/business/building-level/form-spec');
      specById = new Map(spec.associations.map((item) => [item.id, item]));
      const baseHtml = [];
      for (const field of spec.base.fields) {
        if (field.hidden) continue;
        baseHtml.push(await fieldHtml(field, 'bld-base-' + field.name, field.default));
      }
      const topHtml = `
        <div class="form-grid">
          <div class="field wide"><label class="field-label" for="bld-manual-key">新建筑等级 key *</label>
            <input id="bld-manual-key" class="input mono" placeholder="cj_..." autocomplete="off"></div>
          <div class="field wide"><label class="field-label">建筑链（固定）</label>
            <div class="mono small">${esc(detail.key)}</div></div>
        </div>`;
      const textHtml = [];
      for (const field of spec.text_fields || []) {
        const id = 'bld-text-' + field.name;
        textHtml.push(`<div class="field"><label class="field-label" for="${esc(id)}">${esc(field.label || field.name)}${field.required ? ' *' : ''}</label>
          <input id="${esc(id)}" class="input" autocomplete="off"></div>`);
      }
      const assocHtml = spec.associations.map((assocSpec) => {
        const minNote = assocSpec.min_rows ? `（至少 ${assocSpec.min_rows} 行）` : '';
        return `<details class="card panel" style="margin-top:10px" ${assocSpec.id === 'culture_variants' ? 'open' : ''}>
          <summary class="small" style="cursor:pointer">${esc(assocSpec.name_zh)}${esc(minNote)}</summary>
          <div class="stack" style="gap:6px;margin-top:8px">
            <div><button class="btn btn-sm" data-bld-assoc-add="${esc(assocSpec.id)}">添加${esc(assocSpec.name_zh)}行</button></div>
            <div id="bld-rows-${esc(assocSpec.id)}"></div>
          </div>
        </details>`;
      }).join('');
      const bodyHtml = `<div class="stack" style="gap:12px;max-height:70vh;overflow:auto">
        <div class="notice small">这里会一次填写建筑等级和全部关联。显示名会写入文化变体的标准名称 loc；短简介、风味文本、长描述会写入标准 loc key。文化变体至少一条；关联行按必填项校验，其余留空使用默认值。</div>
        ${topHtml}
        <div class="card panel"><div class="section-head"><div><h3 class="section-title" style="font-size:14px">显示文本</h3></div></div><div class="form-grid">${textHtml.join('')}</div></div>
        <div class="card panel"><div class="section-head"><div><h3 class="section-title" style="font-size:14px">building_levels 字段</h3></div></div><div class="form-grid">${baseHtml.join('')}</div></div>
        ${assocHtml}
      </div>`;
      modal.body.innerHTML = bodyHtml;
      const saveButton = modal.overlay.querySelector('.modal-actions .btn-primary');
      if (saveButton) saveButton.disabled = false;
      modal.body.addEventListener('click', async (ev) => {
        const add = ev.target.closest('[data-bld-assoc-add]');
        if (add) {
          const assocSpec = specById.get(add.dataset.bldAssocAdd);
          if (assocSpec) await addAssociationRow(assocSpec, {});
          return;
        }
        const remove = ev.target.closest('[data-bld-assoc-remove]');
        if (remove) {
          const rowEl = remove.closest('[data-bld-row]');
          const assocSpec = rowEl ? specById.get(rowEl.dataset.bldRow) : null;
          if (!assocSpec) return;
          const holder = rowEl.parentElement;
          if (assocSpec.min_rows && holder.querySelectorAll(`[data-bld-row="${assocSpec.id}"]`).length <= assocSpec.min_rows) {
            AP.toast(`${assocSpec.name_zh}至少保留 ${assocSpec.min_rows} 行`, 'error');
            return;
          }
          rowEl.remove();
        }
      });
      for (const assocSpec of spec.associations) {
        if (assocSpec.min_rows) {
          for (let i = 0; i < assocSpec.min_rows; i++) await addAssociationRow(assocSpec, {});
        }
      }
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
    }
  }

  function findSection(detail, sectionId) {
    return (detail.sections || []).find((item) => item.id === sectionId) || null;
  }

  function businessEditBlocker() {
    const session = S.session || {};
    if (session.edit_ready) return '';
    const reasons = session.blocking_reasons || [];
    return reasons.length ? reasons.join('；') : '请先在工程页开启工程并选择当前编辑层';
  }

  function editBlockerNoticeHtml() {
    const session = S.session || {};
    if (!session.open_project_id) {
      return '<div class="notice" style="margin-bottom:10px;display:flex;gap:10px;align-items:center;justify-content:space-between"><span>当前未打开工程；编辑/新增/删除按钮不可用。请在工程页开启工程并选择当前编辑层。</span><button class="btn btn-sm" data-nav="projects">去工程页</button></div>';
    }
    if (!session.edit_ready) {
      return `<div class="notice warn" style="margin-bottom:10px;display:flex;gap:10px;align-items:center;justify-content:space-between"><span>${esc(businessEditBlocker())}</span><button class="btn btn-sm" data-nav="projects">去工程页</button></div>`;
    }
    return '';
  }

  async function openEffectEditorModal(typeId, sourceKey, mode) {
    const blocker = businessEditBlocker();
    if (blocker) {
      AP.toast(blocker, 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    let editor;
    try {
      editor = await AP.get('/api/object/effect-editor' + AP.query({
        type: typeId, source_key: sourceKey || '',
      }));
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    const form = editor.form || {};
    const definition = editor.definition || {};
    const semanticTypes = definition.semantic_types || [];
    const carrierTypes = definition.carrier_types || [];
    const semanticMap = new Map(semanticTypes.map((item) => [item.table, item]));
    const carrierMap = new Map(carrierTypes.map((item) => [item.table, item]));
    const isEdit = mode === 'edit';
    const isClone = mode === 'clone';
    let uidSeq = 0;
    let stateSemantics = (definition.semantics || []).map((row) => ({
      uid: 's' + (++uidSeq), table: row.table,
      row_key: isEdit ? row.row_key : '', data: Object.assign({}, row.data || {}),
    }));
    let stateCarriers = (definition.carriers || []).map((row) => ({
      uid: 'c' + (++uidSeq), table: row.table,
      row_key: isEdit ? row.row_key : '', data: Object.assign({}, row.data || {}),
    }));

    async function baseFieldHtml(col) {
      const current = col.value === null || col.value === undefined ? '' : col.value;
      const input = await renderEditInput(col.input || { kind: 'text' }, current, `biz-row-${col.column}`);
      const tags = [];
      if (col.is_key) tags.push('<span class="tag">主键</span>');
      if (col.optional) tags.push('<span class="tag">可选</span>');
      return `<div class="field">
        <label class="field-label">${esc(col.label || col.column)} ${tags.join(' ')}</label>
        ${input}
        ${col.description ? `<div class="field-hint">${esc(col.description)}</div>` : ''}
      </div>`;
    }
    const keyFields = isEdit ? [] : (form.columns || []).filter((col) => col.is_key);
    const otherFields = isEdit ? [] : (form.columns || []).filter((col) => !col.is_key);
    const keyHtml = (await Promise.all(keyFields.map(baseFieldHtml))).join('');
    const otherHtml = (await Promise.all(otherFields.map(baseFieldHtml))).join('');
    const title = isEdit ? '编辑实际效果：效果' : (isClone ? '克隆：效果' : '新增：效果');
    const subtitle = isEdit
      ? `effects · ${sourceKey}`
      : (isClone
        ? `源：${form.source_display || form.source_key} · ${form.source_key} → ${form.table || 'effects'}`
        : (form.table || 'effects'));
    const note = isEdit
      ? '这里只修改实际效果（语义和数值）；名称、图标、优先级等主表字段仍用详情页的字段编辑。'
      : (isClone
        ? '克隆会复制源效果的语义和数值，可删除或调整；提交后写入当前工程当前编辑层。'
        : '可同时配置效果语义和数值；也可先只建效果，之后再补。');
    const semanticOptions = semanticTypes.map((item) => (
      `<option value="${esc(item.table)}">${esc(item.name_zh || item.table)} · ${esc(item.table)}</option>`
    )).join('');
    const carrierOptions = carrierTypes.map((item) => (
      `<option value="${esc(item.table)}">${esc(item.name_zh || item.table)} · ${esc(item.table)}</option>`
    )).join('');

    const modal = AP.showModal({
      title, subtitle, wide: true,
      html: `
        <div class="notice" style="margin-bottom:12px">${esc(note)}</div>
        ${keyFields.length ? `<div class="card panel" style="margin-bottom:12px">
          <div class="section-head"><div><h3 class="section-title">主键</h3><div class="section-sub">必须填写；克隆会预填并建议新 key。</div></div></div>
          <div class="form-grid">${keyHtml}</div>
        </div>` : ''}
        ${otherFields.length ? `<div class="card panel" style="margin-bottom:12px">
          <div class="section-head"><div><h3 class="section-title">主表字段</h3><div class="section-sub">${AP.fmtCount(otherFields.length)} 个字段；未修改的字段按当前值/默认值写入 effects 表。</div></div></div>
          <div class="form-grid">${otherHtml}</div>
        </div>` : ''}
        <div class="card panel" style="margin-bottom:12px">
          <div class="section-head">
            <div><h3 class="section-title">效果语义 <span class="muted small" id="effect-semantic-count"></span></h3>
              <div class="section-sub">决定效果属于哪种加成值及作用对象，例如 conversion + 宗教。支持全部已加载的 effect_bonus_value_* 表。</div></div>
          </div>
          <div id="effect-semantic-list" class="stack"></div>
          <div class="card panel" style="margin-top:10px">
            <div class="section-head"><div><h4 class="section-title" style="font-size:14px">添加语义行</h4></div></div>
            <div class="field">
              <label class="field-label">语义类型</label>
              <select id="effect-semantic-add-type" class="input">${semanticOptions}</select>
            </div>
            <div id="effect-semantic-add-fields" class="form-grid" style="margin-top:8px"></div>
            <div style="margin-top:8px"><button class="btn btn-sm" id="effect-semantic-add-btn" type="button">加入语义</button></div>
          </div>
        </div>
        <div class="card panel">
          <div class="section-head">
            <div><h3 class="section-title">数值载体 <span class="muted small" id="effect-carrier-count"></span></h3>
              <div class="section-sub">决定效果用在哪里、数值多少。当前支持建筑、效果包、科技。</div></div>
          </div>
          <div id="effect-carrier-list" class="stack"></div>
          <div class="card panel" style="margin-top:10px">
            <div class="section-head"><div><h4 class="section-title" style="font-size:14px">添加数值行</h4></div></div>
            <div class="field">
              <label class="field-label">载体类型</label>
              <select id="effect-carrier-add-type" class="input">${carrierOptions}</select>
            </div>
            <div id="effect-carrier-add-fields" class="form-grid" style="margin-top:8px"></div>
            <div style="margin-top:8px"><button class="btn btn-sm" id="effect-carrier-add-btn" type="button">加入数值行</button></div>
          </div>
        </div>`,
      actions: [
        { label: '取消' },
        {
          label: isEdit ? '保存实际效果' : (isClone ? '保存克隆' : '保存新增'), primary: true,
          onClick: async (close) => {
            captureSemanticRows();
            captureCarrierRows();
            const values = {};
            if (!isEdit) {
              let missingKey = null;
              for (const col of form.columns || []) {
                const el = modal.body.querySelector(`#biz-row-${col.column}`);
                if (!el) continue;
                const value = el.value;
                values[col.column] = value;
                if (col.is_key && String(value).trim() === '' && !col.optional && !missingKey) missingKey = col;
              }
              if (missingKey) throw new Error(`请填写主键：${missingKey.label || missingKey.column}`);
            }
            const data = {
              type: 'effects', mode,
              source_key: sourceKey || '',
              values,
              semantics: stateSemantics.map((row) => ({ table: row.table, data: row.data })),
              carriers: stateCarriers.map((row) => ({ table: row.table, data: row.data })),
            };
            const result = await AP.post('/api/object/effect/save', data);
            close();
            try { await AP.refreshProjectSession(); } catch (_) { /* optional */ }
            try { await AP.refreshOverview(); } catch (_) { /* optional */ }
            AP.toast(isEdit ? '已保存实际效果' : (isClone ? `已克隆：${result.row_key}` : `已新增：${result.row_key}`), 'success', { ms: 7000 });
            if (isEdit) {
              await refreshAfterBusinessEdit();
            } else {
              await openBusinessObject('effects', result.row_key);
            }
          },
        },
      ],
    });

    function semanticFields(type) {
      return (type && type.fields) || [];
    }

    async function renderSemanticRows() {
      const holder = modal.body.querySelector('#effect-semantic-list');
      const count = modal.body.querySelector('#effect-semantic-count');
      if (count) count.textContent = stateSemantics.length ? `· ${AP.fmtCount(stateSemantics.length)} 条` : '';
      if (!holder) return;
      if (!stateSemantics.length) {
        holder.innerHTML = '<div class="faint small">未配置语义行。</div>';
        return;
      }
      const cards = [];
      for (const row of stateSemantics) {
        const type = semanticMap.get(row.table);
        if (!type) continue;
        const fields = [];
        for (const field of semanticFields(type)) {
          const id = `effect-sem-${row.uid}-${field.column}`;
          const input = await renderEditInput(field.input || { kind: 'text' }, row.data[field.column], id);
          fields.push(`<div class="field"><label class="field-label">${esc(field.label || field.column)}${field.required ? ' *' : ''}</label>${input}</div>`);
        }
        cards.push(`<div class="card panel" data-effect-semantic-row="1" data-row-uid="${esc(row.uid)}" data-row-table="${esc(row.table)}" data-row-key="${esc(row.row_key || '')}">
          <div class="section-head">
            <div><h4 class="section-title" style="font-size:14px">${esc(type.name_zh || row.table)} <span class="faint mono small">${esc(row.table)}</span></h4></div>
            <button class="btn btn-sm btn-danger" type="button" data-effect-remove-semantic="${esc(row.uid)}">删除</button>
          </div>
          <div class="form-grid">${fields.join('')}</div>
        </div>`);
      }
      holder.innerHTML = cards.join('');
    }

    async function renderCarrierRows() {
      const holder = modal.body.querySelector('#effect-carrier-list');
      const count = modal.body.querySelector('#effect-carrier-count');
      if (count) count.textContent = stateCarriers.length ? `· ${AP.fmtCount(stateCarriers.length)} 条` : '';
      if (!holder) return;
      if (!stateCarriers.length) {
        holder.innerHTML = '<div class="faint small">未配置数值行。</div>';
        return;
      }
      const cards = [];
      for (const row of stateCarriers) {
        const type = carrierMap.get(row.table);
        if (!type) continue;
        const specs = [
          { column: type.target_column, label: type.target_label, input: type.target_input, required: true },
          ...(type.fields || []),
        ];
        const fields = [];
        for (const field of specs) {
          const id = `effect-car-${row.uid}-${field.column}`;
          const input = await renderEditInput(field.input || { kind: 'text' }, row.data[field.column], id);
          fields.push(`<div class="field"><label class="field-label">${esc(field.label || field.column)}${field.required ? ' *' : ''}</label>${input}</div>`);
        }
        cards.push(`<div class="card panel" data-effect-carrier-row="1" data-row-uid="${esc(row.uid)}" data-row-table="${esc(row.table)}" data-row-key="${esc(row.row_key || '')}">
          <div class="section-head">
            <div><h4 class="section-title" style="font-size:14px">${esc(type.name_zh || row.table)} <span class="faint mono small">${esc(row.table)}</span></h4></div>
            <button class="btn btn-sm btn-danger" type="button" data-effect-remove-carrier="${esc(row.uid)}">删除</button>
          </div>
          <div class="form-grid">${fields.join('')}</div>
        </div>`);
      }
      holder.innerHTML = cards.join('');
    }

    function captureSemanticRows() {
      const byUid = new Map(stateSemantics.map((row) => [row.uid, row]));
      const rows = [];
      modal.body.querySelectorAll('[data-effect-semantic-row]').forEach((card) => {
        const uid = card.dataset.rowUid;
        const table = card.dataset.rowTable;
        const type = semanticMap.get(table);
        const old = byUid.get(uid) || { uid, table, row_key: card.dataset.rowKey || '', data: {} };
        const data = Object.assign({}, old.data || {});
        for (const field of semanticFields(type)) {
          const el = card.querySelector(`#effect-sem-${uid}-${field.column}`);
          if (el) data[field.column] = el.value;
        }
        rows.push({ uid, table, row_key: card.dataset.rowKey || '', data });
      });
      stateSemantics = rows;
    }

    function captureCarrierRows() {
      const byUid = new Map(stateCarriers.map((row) => [row.uid, row]));
      const rows = [];
      modal.body.querySelectorAll('[data-effect-carrier-row]').forEach((card) => {
        const uid = card.dataset.rowUid;
        const table = card.dataset.rowTable;
        const type = carrierMap.get(table);
        const old = byUid.get(uid) || { uid, table, row_key: card.dataset.rowKey || '', data: {} };
        const data = Object.assign({}, old.data || {});
        const specs = [];
        if (type) specs.push({ column: type.target_column }, ...(type.fields || []));
        for (const field of specs) {
          const el = card.querySelector(`#effect-car-${uid}-${field.column}`);
          if (el) data[field.column] = el.value;
        }
        rows.push({ uid, table, row_key: card.dataset.rowKey || '', data });
      });
      stateCarriers = rows;
    }

    async function renderSemanticAddFields() {
      const holder = modal.body.querySelector('#effect-semantic-add-fields');
      const select = modal.body.querySelector('#effect-semantic-add-type');
      if (!holder || !select) return;
      const type = semanticMap.get(select.value);
      if (!type) {
        holder.innerHTML = '';
        return;
      }
      const fields = [];
      for (const field of semanticFields(type)) {
        const id = `effect-sem-add-${field.column}`;
        const input = await renderEditInput(field.input || { kind: 'text' }, '', id);
        fields.push(`<div class="field"><label class="field-label">${esc(field.label || field.column)}${field.required ? ' *' : ''}</label>${input}</div>`);
      }
      holder.innerHTML = fields.join('');
    }

    async function renderCarrierAddFields() {
      const holder = modal.body.querySelector('#effect-carrier-add-fields');
      const select = modal.body.querySelector('#effect-carrier-add-type');
      if (!holder || !select) return;
      const type = carrierMap.get(select.value);
      if (!type) {
        holder.innerHTML = '';
        return;
      }
      const specs = [
        { column: type.target_column, label: type.target_label, input: type.target_input, required: true },
        ...(type.fields || []),
      ];
      const fields = [];
      for (const field of specs) {
        const id = `effect-car-add-${field.column}`;
        const input = await renderEditInput(field.input || { kind: 'text' }, '', id);
        fields.push(`<div class="field"><label class="field-label">${esc(field.label || field.column)}${field.required ? ' *' : ''}</label>${input}</div>`);
      }
      holder.innerHTML = fields.join('');
    }

    async function addSemanticRow() {
      try {
        captureSemanticRows();
        const select = modal.body.querySelector('#effect-semantic-add-type');
        const type = select ? semanticMap.get(select.value) : null;
        if (!type) throw new Error('请选择语义类型');
        const data = {};
        for (const field of semanticFields(type)) {
          const el = modal.body.querySelector(`#effect-sem-add-${field.column}`);
          const value = el ? el.value : '';
          if (field.required && String(value).trim() === '') throw new Error(`请填写：${field.label || field.column}`);
          data[field.column] = value;
        }
        stateSemantics.push({ uid: 's' + (++uidSeq), table: type.table, row_key: '', data });
        await renderSemanticRows();
        await renderSemanticAddFields();
      } catch (e) {
        AP.toast(e.message, 'error');
      }
    }

    async function addCarrierRow() {
      try {
        captureCarrierRows();
        const select = modal.body.querySelector('#effect-carrier-add-type');
        const type = select ? carrierMap.get(select.value) : null;
        if (!type) throw new Error('请选择数值载体类型');
        const data = {};
        const specs = [
          { column: type.target_column, label: type.target_label, required: true },
          ...(type.fields || []),
        ];
        for (const field of specs) {
          const el = modal.body.querySelector(`#effect-car-add-${field.column}`);
          const value = el ? el.value : '';
          if (field.required && String(value).trim() === '') throw new Error(`请填写：${field.label || field.column}`);
          data[field.column] = value;
        }
        stateCarriers.push({ uid: 'c' + (++uidSeq), table: type.table, row_key: '', data });
        await renderCarrierRows();
        await renderCarrierAddFields();
      } catch (e) {
        AP.toast(e.message, 'error');
      }
    }

    const semanticList = modal.body.querySelector('#effect-semantic-list');
    if (semanticList) {
      semanticList.addEventListener('click', (ev) => {
        const remove = ev.target.closest && ev.target.closest('[data-effect-remove-semantic]');
        if (!remove) return;
        captureSemanticRows();
        stateSemantics = stateSemantics.filter((row) => row.uid !== remove.dataset.effectRemoveSemantic);
        renderSemanticRows();
      });
    }
    const carrierList = modal.body.querySelector('#effect-carrier-list');
    if (carrierList) {
      carrierList.addEventListener('click', (ev) => {
        const remove = ev.target.closest && ev.target.closest('[data-effect-remove-carrier]');
        if (!remove) return;
        captureCarrierRows();
        stateCarriers = stateCarriers.filter((row) => row.uid !== remove.dataset.effectRemoveCarrier);
        renderCarrierRows();
      });
    }
    const semanticTypeSelect = modal.body.querySelector('#effect-semantic-add-type');
    if (semanticTypeSelect) semanticTypeSelect.addEventListener('change', () => { renderSemanticAddFields(); });
    const semanticAddBtn = modal.body.querySelector('#effect-semantic-add-btn');
    if (semanticAddBtn) semanticAddBtn.addEventListener('click', () => { addSemanticRow(); });
    const carrierTypeSelect = modal.body.querySelector('#effect-carrier-add-type');
    if (carrierTypeSelect) carrierTypeSelect.addEventListener('change', () => { renderCarrierAddFields(); });
    const carrierAddBtn = modal.body.querySelector('#effect-carrier-add-btn');
    if (carrierAddBtn) carrierAddBtn.addEventListener('click', () => { addCarrierRow(); });
    await renderSemanticRows();
    await renderCarrierRows();
    await renderSemanticAddFields();
    await renderCarrierAddFields();
  }

  async function openRowFormModal(typeId, sourceKey, mode) {
    if (typeId === 'effects') {
      await openEffectEditorModal(typeId, sourceKey, mode);
      return;
    }
    const blocker = businessEditBlocker();
    if (blocker) {
      AP.toast(blocker, 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    let spec;
    try {
      spec = await AP.get('/api/object/row-form' + AP.query({
        type: typeId, source_key: sourceKey || '',
      }));
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    const isClone = mode === 'clone' || !!sourceKey;
    const typeName = (spec.type && (spec.type.name_zh || spec.type.id)) || typeId;
    const keyFields = (spec.columns || []).filter((col) => col.is_key);
    const otherFields = (spec.columns || []).filter((col) => !col.is_key);
    async function fieldHtml(col) {
      const current = col.value === null || col.value === undefined ? '' : col.value;
      const input = await renderEditInput(col.input || { kind: 'text' }, current, `biz-row-${col.column}`);
      const tags = [];
      if (col.is_key) tags.push('<span class="tag">主键</span>');
      if (col.optional) tags.push('<span class="tag">可选</span>');
      return `<div class="field">
        <label class="field-label">${esc(col.label || col.column)} ${tags.join(' ')}</label>
        ${input}
        ${col.description ? `<div class="field-hint">${esc(col.description)}</div>` : ''}
      </div>`;
    }
    const keyHtml = (await Promise.all(keyFields.map(fieldHtml))).join('');
    const otherHtml = (await Promise.all(otherFields.map(fieldHtml))).join('');
    const subtitle = isClone
      ? `源：${spec.source_display || spec.source_key} · ${spec.source_key} → ${spec.table}`
      : spec.table;
    const modal = AP.showModal({
      title: `${isClone ? '克隆' : '新增'}：${typeName}`,
      subtitle,
      wide: true,
      html: `
        <div class="notice" style="margin-bottom:12px">${esc(spec.note || '')}</div>
        ${keyFields.length ? `<div class="card panel" style="margin-bottom:12px">
          <div class="section-head">
            <div><h3 class="section-title">主键</h3><div class="section-sub">必须填写；克隆会预填并建议新主键，提交前检查重复。</div></div>
          </div>
          <div class="form-grid">${keyHtml}</div>
        </div>` : ''}
        ${otherFields.length ? `<div class="card panel">
          <div class="section-head">
            <div><h3 class="section-title">主表字段</h3><div class="section-sub">${AP.fmtCount(otherFields.length)} 个字段；未修改的字段按当前值/默认值写入主表。</div></div>
          </div>
          <div class="form-grid">${otherHtml}</div>
        </div>` : ''}`,
      actions: [
        { label: '取消' },
        {
          label: isClone ? '保存克隆' : '保存新增', primary: true,
          onClick: async (close) => {
            const values = {};
            let missingKey = null;
            for (const col of spec.columns || []) {
              const el = modal.body.querySelector(`#biz-row-${col.column}`);
              if (!el) continue;
              const value = el.value;
              values[col.column] = value;
              if (col.is_key && String(value).trim() === '' && !col.optional && !missingKey) {
                missingKey = col;
              }
            }
            if (missingKey) throw new Error(`请填写主键：${missingKey.label || missingKey.column}`);
            const data = isClone
              ? await AP.post('/api/object/row/clone', {
                type: typeId, source_key: sourceKey, values,
              })
              : await AP.post('/api/object/row/add', { type: typeId, values });
            close();
            try { await AP.refreshProjectSession(); } catch (_) { /* optional */ }
            try { await AP.refreshOverview(); } catch (_) { /* optional */ }
            AP.toast(isClone ? `已克隆：${data.row_key}` : `已新增：${data.row_key}`, 'success', {
              ms: 7000,
            });
            await openBusinessObject(typeId, data.row_key);
          },
        },
      ],
    });
  }

  async function openSectionAddModal(detail, section) {
    const add = section.edit && section.edit.add;
    if (!add) return;
    const effectPicker = add.target_picker === 'effect_bundle_effect';
    const abilityPicker = add.target_picker === 'unit_ability_similar';
    const bundleTargetField = (detail.fields || []).find((field) => field.id === 'bundle_target');
    const currentBundleTarget = bundleTargetField
      ? String(bundleTargetField.raw !== undefined && bundleTargetField.raw !== null
        ? bundleTargetField.raw : (bundleTargetField.value ?? ''))
      : '';
    const bundleTargetNames = { faction: '派系', province: '行省', character: '人物', force: '军事力量', region: '地区' };
    const currentBundleTargetName = bundleTargetNames[currentBundleTarget] || currentBundleTarget || '未知';
    const defaultEffectMode = currentBundleTarget ? 'same' : 'used';
    let scopeFieldIndex = -1;
    let scopeFieldSpec = null;
    const blocker = businessEditBlocker();
    if (blocker) {
      AP.toast(blocker, 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    const fields = add.fields || [];
    const fieldHtml = [];
    for (let i = 0; i < fields.length; i++) {
      const field = fields[i];
      if (effectPicker && field.column === 'effect_scope') {
        scopeFieldIndex = i;
        scopeFieldSpec = field.input || { kind: 'reference' };
        fieldHtml.push(`<div class="field wide" data-effect-scope-field>
          <label class="field-label">${esc(field.label || field.column)}${field.required ? ' *' : ''}</label>
          <div class="form-grid" style="margin-bottom:6px">
            <div class="field"><label class="field-label">范围候选</label>
              <select id="sec-scope-mode" class="input">
                <option value="auto">同类效果已使用（默认）</option>
                <option value="effect">当前效果已使用</option>
                <option value="target">同类效果包已使用</option>
                <option value="used">所有效果已使用</option>
                <option value="all">全部范围</option>
              </select>
            </div>
            <div class="field"><label class="field-label">范围分类（effect_scope）</label>
              <select id="sec-scope-category" class="input"><option value="">全部分类</option></select>
            </div>
          </div>
          <div data-effect-scope-input><div class="faint small">读取中…</div></div>
          <div id="sec-scope-note" class="faint small" style="margin-top:4px"></div>
        </div>`);
        continue;
      }
      const input = await renderEditInput(field.input || { kind: 'text' }, '', `sec-add-${i}`);
      fieldHtml.push(`<div class="field"><label class="field-label">${esc(field.label || field.column)}${field.required ? ' *' : ''}</label>${input}</div>`);
    }
    const targetObject = add.target_object || '';
    const effectFilterHtml = effectPicker ? `
          <div class="faint small" style="margin-bottom:6px">当前效果包目标：${esc(currentBundleTargetName)}。effects 表没有分类字段；官方分类在 effect_scope（8 类）。默认只列同类效果包已用过的效果，找不到时可切换“全部效果”。</div>
          <div class="form-grid" style="margin-bottom:6px">
            <div class="field"><label class="field-label">候选范围</label>
              <select id="sec-effect-mode" class="input">
                <option value="same">同类效果包已使用</option>
                <option value="used">所有效果包已使用</option>
                <option value="all">全部效果（含未使用）</option>
              </select>
            </div>
            <div class="field"><label class="field-label">效果用过的范围分类</label>
              <select id="sec-effect-category" class="input"><option value="">全部分类</option></select>
            </div>
          </div>
          <div id="sec-effect-note" class="faint small" style="margin-bottom:6px"></div>` : '';
    const abilityFilterHtml = abilityPicker ? `
          <div class="faint small" style="margin-bottom:6px">默认按「兵种类型 + 兵种分类」找同类兵种，可勾选其他条件；已自动排除当前兵种已有技能。技能数量显示为「同类兵种 / 全部兵种」使用数。</div>
          <div class="form-grid" style="margin-bottom:6px">
            <div class="field"><label class="field-label">技能候选</label>
              <select id="sec-ability-mode" class="input">
                <option value="similar">同类兵种已使用</option>
                <option value="used">所有兵种已使用</option>
                <option value="all">全部技能</option>
              </select>
            </div>
            <div class="field"><label class="field-label">同类条件（可多选）</label>
              <div style="display:flex;flex-wrap:wrap;gap:8px;font-size:12px">
                <label><input type="checkbox" data-ability-condition="category" checked> 兵种类型</label>
                <label><input type="checkbox" data-ability-condition="class" checked> 兵种分类</label>
                <label><input type="checkbox" data-ability-condition="caste"> 兵种类别</label>
                <label><input type="checkbox" data-ability-condition="weight"> 重量等级</label>
                <label><input type="checkbox" data-ability-condition="primary_melee_weapon"> 主近战武器</label>
                <label><input type="checkbox" data-ability-condition="primary_missile_weapon"> 主远程武器</label>
              </div>
            </div>
          </div>
          <div id="sec-ability-note" class="faint small" style="margin-bottom:6px"></div>` : '';
    const modal = AP.showModal({
      title: `新增：${section.name_zh || section.id}`,
      subtitle: `${detail.type.name_zh || detail.type.id} · ${detail.key}`,
      wide: true,
      html: `
        <div class="notice" style="margin-bottom:12px">新增会写入当前工程的当前编辑层；保存后页面立即按「快照 + 工程」重新计算。</div>
        ${targetObject ? `<div class="field wide">
          <label class="field-label">选择目标：${esc(add.target_name_zh || targetObject)}</label>
          ${effectFilterHtml}
          ${abilityFilterHtml}
          <input id="sec-target-search" class="input" placeholder="按名称或 key 搜索…" autocomplete="off">
          <div id="sec-target-results" class="stack" style="max-height:220px;overflow:auto;margin-top:6px"></div>
          <div id="sec-target-selected" class="faint small" style="margin-top:4px">尚未选择</div>
        </div>` : ''}
        ${fieldHtml.length ? `<div class="form-grid" style="margin-top:10px">${fieldHtml.join('')}</div>` : ''}`,
      actions: [
        { label: '取消' },
        {
          label: '保存新增', primary: true,
          onClick: async (close) => {
            let selectedKey = modal.body.dataset.selectedTarget || '';
            if (targetObject && !selectedKey) throw new Error('请先选择要添加的目标对象');
            const values = {};
            for (let i = 0; i < fields.length; i++) {
              const el = modal.body.querySelector(`#sec-add-${i}`);
              if (!el) continue;
              if (el.value !== '') values[fields[i].column] = el.value;
            }
            await AP.post('/api/object/section/change', {
              type: detail.type.id, key: detail.key, section_id: section.id,
              action: 'add', target_key: selectedKey, values,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast('已新增并写入当前工程', 'success');
          },
        },
      ],
    });
    if (!targetObject) return;
    const search = modal.body.querySelector('#sec-target-search');
    const results = modal.body.querySelector('#sec-target-results');
    const selected = modal.body.querySelector('#sec-target-selected');
    const effectMode = modal.body.querySelector('#sec-effect-mode');
    const effectCategory = modal.body.querySelector('#sec-effect-category');
    const effectNote = modal.body.querySelector('#sec-effect-note');
    const abilityMode = modal.body.querySelector('#sec-ability-mode');
    const abilityNote = modal.body.querySelector('#sec-ability-note');
    const abilityConditionBoxes = Array.from(modal.body.querySelectorAll('[data-ability-condition]'));
    const scopeInputBox = modal.body.querySelector('[data-effect-scope-input]');
    const scopeMode = modal.body.querySelector('#sec-scope-mode');
    const scopeCategory = modal.body.querySelector('#sec-scope-category');
    const scopeNote = modal.body.querySelector('#sec-scope-note');
    if (effectMode) effectMode.value = defaultEffectMode;
    let loadSeq = 0;
    async function loadTargets(q) {
      if (!results) return;
      const seq = ++loadSeq;
      results.innerHTML = '<div class="faint small">读取中…</div>';
      try {
        if (abilityPicker) {
          const conditions = abilityConditionBoxes
            .filter((box) => box.checked)
            .map((box) => box.dataset.abilityCondition)
            .join(',');
          const data = await AP.get('/api/business/unit-ability-options' + AP.query({
            unit_key: detail.key, q,
            mode: abilityMode ? abilityMode.value : 'similar',
            conditions,
            limit: 500,
          }));
          if (seq !== loadSeq) return;
          if (abilityNote) abilityNote.textContent = data.note || '';
          const items = data.items || [];
          const total = data.total || items.length;
          const hint = `<div class="faint small" style="margin-bottom:4px">共 ${AP.fmtCount(total)} 个候选${total > items.length ? `，显示前 ${AP.fmtCount(items.length)} 个；继续输入可缩小范围` : ''}</div>`;
          results.innerHTML = hint + (items.length
            ? items.map((item) => {
              const tags = [`同类 ${AP.fmtCount(item.similar_count || 0)} 个`, `全部 ${AP.fmtCount(item.total_count || 0)} 个`];
              if (!item.total_count) tags.push('未在兵种中使用');
              return `<button class="btn btn-sm btn-ghost" data-pick-target="${esc(item.key)}" title="${esc(item.key)}" style="text-align:left"><span>${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span></span><span class="faint small" style="display:block">${esc(tags.join(' · '))}</span></button>`;
            }).join('')
            : '<div class="faint small">没有匹配项。</div>');
          return;
        }
        if (effectPicker) {
          const data = await AP.get('/api/business/effect-options' + AP.query({
            q, mode: effectMode ? effectMode.value : defaultEffectMode,
            category: effectCategory ? effectCategory.value : '',
            bundle_target: currentBundleTarget,
            exclude_bundle_key: detail.key,
            limit: 500,
          }));
          if (seq !== loadSeq) return;
          if (effectMode && data.counts) {
            const counts = data.counts;
            const targetLabel = data.bundle_target_name ? `（${data.bundle_target_name}）` : '';
            const labels = {
              same: `同类效果包已使用${targetLabel}（${AP.fmtCount(counts.same)}）`,
              used: `所有效果包已使用（${AP.fmtCount(counts.used)}）`,
              all: `全部效果（含未使用）（${AP.fmtCount(counts.all)}）`,
            };
            Array.from(effectMode.options).forEach((option) => {
              if (labels[option.value]) option.textContent = labels[option.value];
            });
          }
          if (effectCategory) {
            const current = effectCategory.value;
            const options = ['<option value="">全部分类</option>'];
            for (const item of data.categories || []) {
              const count = data.category_counts ? data.category_counts[item.key] : undefined;
              if (!count) continue;
              options.push(`<option value="${esc(item.key)}">${esc(item.name_zh || item.key)}（${AP.fmtCount(count)}）</option>`);
            }
            effectCategory.innerHTML = options.join('');
            effectCategory.value = current;
            if (effectCategory.value !== current) effectCategory.value = '';
            if (current && effectCategory.value !== current) {
              await loadTargets(q);
              return;
            }
          }
          if (effectNote) effectNote.textContent = data.note || '';
          const items = data.items || [];
          const total = data.total || items.length;
          const hint = `<div class="faint small" style="margin-bottom:4px">共 ${AP.fmtCount(total)} 个候选${total > items.length ? `，显示前 ${AP.fmtCount(items.length)} 个；继续输入可缩小范围` : ''}</div>`;
          results.innerHTML = hint + (items.length
            ? items.map((item) => {
              const tags = [];
              if (item.target_names && item.target_names.length) tags.push('效果包目标: ' + item.target_names.join(' / '));
              if (item.category_names && item.category_names.length) tags.push('范围分类: ' + item.category_names.join(' / '));
              if (!item.used) tags.push('未在效果包中使用');
              return `<button class="btn btn-sm btn-ghost" data-pick-target="${esc(item.key)}" title="${esc(item.key)}" style="text-align:left"><span>${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span></span>${tags.length ? `<span class="faint small" style="display:block">${esc(tags.join(' · '))}</span>` : ''}</button>`;
            }).join('')
            : '<div class="faint small">没有匹配项。</div>');
          return;
        }
        const data = await AP.get('/api/objects' + AP.query({ type: targetObject, q, limit: 50 }));
        if (seq !== loadSeq) return;
        const items = data.items || [];
        results.innerHTML = items.length
          ? items.map((item) => `<button class="btn btn-sm btn-ghost" data-pick-target="${esc(item.key)}" title="${esc(item.key)}">${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span></button>`).join('')
          : '<div class="faint small">没有匹配项。</div>';
      } catch (e) {
        if (seq !== loadSeq) return;
        results.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      }
    }
    let scopeSeq = 0;
    async function refreshEffectScope() {
      if (!scopeInputBox || scopeFieldIndex < 0) return;
      const seq = ++scopeSeq;
      const currentEl = modal.body.querySelector(`#sec-add-${scopeFieldIndex}`);
      const currentValue = currentEl ? currentEl.value : '';
      try {
        const data = await AP.get('/api/business/effect-scope-options' + AP.query({
          effect_key: modal.body.dataset.selectedTarget || '',
          bundle_target: currentBundleTarget,
          mode: scopeMode ? scopeMode.value : 'auto',
          category: scopeCategory ? scopeCategory.value : '',
          limit: 500,
        }));
        if (seq !== scopeSeq) return;
        if (scopeMode && data.mode_counts) {
          const labels = {
            auto: '同类效果已使用（默认）',
            effect: `当前效果已使用（${AP.fmtCount(data.mode_counts.effect)}）`,
            target: `同类效果包已使用（${AP.fmtCount(data.mode_counts.target)}）`,
            used: `所有效果已使用（${AP.fmtCount(data.mode_counts.used)}）`,
            all: `全部范围（${AP.fmtCount(data.mode_counts.all)}）`,
          };
          Array.from(scopeMode.options).forEach((option) => {
            if (labels[option.value]) option.textContent = labels[option.value];
          });
        }
        if (scopeCategory) {
          const currentCat = scopeCategory.value;
          const options = ['<option value="">全部分类</option>'];
          for (const item of data.categories || []) {
            const count = data.category_counts ? data.category_counts[item.key] : undefined;
            if (!count) continue;
            options.push(`<option value="${esc(item.key)}">${esc(item.name_zh || item.key)}（${AP.fmtCount(count)}）</option>`);
          }
          scopeCategory.innerHTML = options.join('');
          scopeCategory.value = currentCat;
          if (scopeCategory.value !== currentCat) scopeCategory.value = '';
          if (currentCat && scopeCategory.value !== currentCat) {
            await refreshEffectScope();
            return;
          }
        }
        if (scopeNote) {
          scopeNote.textContent = (data.resolved_label ? `当前显示：${data.resolved_label}。` : '') + (data.note || '');
        }
        const items = data.items || [];
        let nextValue = currentValue;
        if (nextValue && !items.some((item) => item.key === nextValue)) nextValue = '';
        if (!items.length) {
          scopeInputBox.innerHTML = '<div class="faint small">当前筛选没有可选范围，请切换「范围候选」。</div><input type="hidden" id="sec-add-' + scopeFieldIndex + '" value="">';
          return;
        }
        const spec = Object.assign({}, scopeFieldSpec || { kind: 'reference' }, {
          kind: 'reference_options',
          options: items.map((item) => ({ value: item.key, label: item.label || item.key })),
        });
        const html = await renderEditInput(spec, nextValue, `sec-add-${scopeFieldIndex}`);
        if (seq !== scopeSeq) return;
        scopeInputBox.innerHTML = html;
      } catch (e) {
        if (seq !== scopeSeq) return;
        scopeInputBox.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      }
    }
    if (search) search.addEventListener('input', AP.debounce(() => loadTargets(search.value.trim()), 250));
    if (effectMode) effectMode.addEventListener('change', () => loadTargets(search ? search.value.trim() : ''));
    if (effectCategory) effectCategory.addEventListener('change', () => loadTargets(search ? search.value.trim() : ''));
    if (abilityMode) abilityMode.addEventListener('change', () => loadTargets(search ? search.value.trim() : ''));
    abilityConditionBoxes.forEach((box) => box.addEventListener('change', () => loadTargets(search ? search.value.trim() : '')));
    if (scopeMode) scopeMode.addEventListener('change', () => { refreshEffectScope(); });
    if (scopeCategory) scopeCategory.addEventListener('change', () => { refreshEffectScope(); });
    if (results) results.addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-pick-target]');
      if (!btn) return;
      modal.body.dataset.selectedTarget = btn.dataset.pickTarget;
      if (selected) selected.textContent = '已选择：' + btn.dataset.pickTarget;
      if (effectPicker) await refreshEffectScope();
    });
    await loadTargets('');
    if (effectPicker) await refreshEffectScope();
  }

  async function openSectionEditModal(detail, section, item) {
    const fields = section.edit && section.edit.update;
    if (!fields || !fields.length) return;
    const blocker = businessEditBlocker();
    if (blocker) {
      AP.toast(blocker, 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    const fieldHtml = [];
    for (let i = 0; i < fields.length; i++) {
      const field = fields[i];
      const current = item.data ? item.data[field.column] : '';
      const input = await renderEditInput(field.input || { kind: 'text' }, current, `sec-edit-${i}`);
      fieldHtml.push(`<div class="field"><label class="field-label">${esc(field.label || field.column)}</label>${input}</div>`);
    }
    const modal = AP.showModal({
      title: `编辑：${section.name_zh || section.id}`,
      subtitle: `${detail.type.name_zh || detail.type.id} · ${detail.key} · ${item.display || item.key}`,
      wide: true,
      html: `<div class="notice" style="margin-bottom:12px">保存会写入当前工程的当前编辑层；只提交发生变化的字段。</div>
        <div class="form-grid">${fieldHtml.join('')}</div>`,
      actions: [
        { label: '取消' },
        {
          label: '保存编辑', primary: true,
          onClick: async (close) => {
            const values = {};
            for (let i = 0; i < fields.length; i++) {
              const el = modal.body.querySelector(`#sec-edit-${i}`);
              if (el) values[fields[i].column] = el.value;
            }
            await AP.post('/api/object/section/change', {
              type: detail.type.id, key: detail.key, section_id: section.id,
              action: 'update', row_key: item.key, values,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast('已保存并写入当前工程', 'success');
          },
        },
      ],
    });
  }

  function deleteSectionRow(detail, section, item) {
    const blocker = businessEditBlocker();
    if (blocker) {
      AP.toast(blocker, 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    AP.showModal({
      title: `删除：${section.name_zh || section.id}`,
      subtitle: `${detail.type.name_zh || detail.type.id} · ${detail.key}`,
      html: `<div class="notice warn">将删除 <span class="mono">${esc(section.table)}</span> 行 <span class="mono">${esc(item.key)}</span>；改动会写入当前工程的当前编辑层，可撤回但不会立即修改游戏文件。</div>`,
      actions: [
        { label: '取消' },
        {
          label: '删除', danger: true,
          onClick: async (close) => {
            await AP.post('/api/object/section/change', {
              type: detail.type.id, key: detail.key, section_id: section.id,
              action: 'delete', row_key: item.key,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast('已删除并写入当前工程', 'success');
          },
        },
      ],
    });
  }

  async function openBusinessEditModal(detail, field) {
    const edit = field.edit || {};
    if (!edit.editable) {
      AP.toast('该字段当前不可编辑：' + (edit.reason || '没有可编辑映射'), 'error');
      return;
    }
    const session = S.session || {};
    if (!session.edit_ready) {
      const reasons = session.blocking_reasons || [];
      AP.toast(reasons.length ? reasons.join('；') : '请先在工程页开启工程并选择当前编辑层', 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    const layer = (session.layers || []).find((item) => item.id === session.current_layer_id);
    const initialValue = edit.initial_value !== undefined ? edit.initial_value : field.value;
    const valueInput = await renderEditInput(
      edit.input || { kind: 'text' }, initialValue, 'biz-edit-value',
      { textarea: edit.kind === 'loc' },
    );
    const mapping = mappingText(edit);
    const editHint = mapping + (edit.note ? '。' + edit.note : '');
    const modal = AP.showModal({
      title: '编辑业务字段到工程',
      subtitle: `${detail.type.name_zh || detail.type.id} · ${detail.key} · ${field.name_zh || field.id}`,
      wide: true,
      html: `<div class="notice" style="margin-bottom:12px">当前工程：${esc(session.project ? session.project.name : '')} · 当前编辑层：${esc(layer ? layer.name : '未选择')}。保存后只写入工程，页面立即按「快照 + 工程」重新计算。</div>
        <div class="form-grid">
          <div class="field wide"><label class="field-label">新值</label>${valueInput}
            <div class="field-hint">${esc(editHint)}</div>
          </div>
        </div>`,
      actions: [
        { label: '取消' },
        {
          label: '加入工程', primary: true,
          onClick: async (close) => {
            const newValue = modal.body.querySelector('#biz-edit-value').value;
            const res = await AP.post('/api/object/change', {
              type: S.business.typeId,
              key: S.business.key, field_id: field.id, new_value: newValue,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast('已写入当前工程', 'success', {
              ms: 7000,
              action: { label: '打开工程', onClick: () => { AP.openProject(res.project_id); } },
            });
          },
        },
      ],
    });
  }

  async function openAdvancedFieldsModal(detail) {
    const session = S.session || {};
    if (!session.edit_ready) {
      const reasons = session.blocking_reasons || [];
      AP.toast(reasons.length ? reasons.join('；') : '请先在工程页开启工程并选择当前编辑层', 'error', {
        ms: 8000,
        action: { label: '去工程页', onClick: () => { AP.go('projects'); } },
      });
      return;
    }
    let spec = null;
    let modal = null;
    modal = AP.showModal({
      title: `更多字段：${(detail.type && detail.type.name_zh) || '业务对象'}`,
      subtitle: `${detail.key} · 主键、自动索引和已显示字段不在此表单`,
      wide: true,
      html: '<div class="empty-state">加载基础表字段…</div>',
      actions: [
        { label: '取消' },
        {
          label: '保存更多字段', primary: true,
          onClick: async (close) => {
            if (!spec) throw new Error('字段尚未加载完成');
            const values = {};
            for (const group of spec.groups) {
              const tableValues = {};
              for (const field of group.fields) {
                const el = modal.body.querySelector(`#adv-${group.table}-${field.name}`);
                if (el) tableValues[field.name] = el.value;
              }
              values[group.table] = tableValues;
            }
            const res = await AP.post('/api/object/advanced-fields', {
              type: detail.type.id, key: detail.key, values,
            });
            close();
            await refreshAfterBusinessEdit();
            AP.toast(`已写入更多字段（${AP.fmtCount((res.changes || []).length)} 项变化）`, 'success', { ms: 7000 });
            return true;
          },
        },
      ],
    });
    const saveButton = modal.overlay.querySelector('.modal-actions .btn-primary');
    if (saveButton) saveButton.disabled = true;
    try {
      spec = await AP.get('/api/object/advanced-fields' + AP.query({
        type: detail.type.id, key: detail.key,
      }));
      if (!spec.groups || !spec.groups.length) {
        modal.body.innerHTML = '<div class="notice">没有可编辑的更多字段。</div>';
        return;
      }
      const groups = [];
      for (const group of spec.groups) {
        const fieldHtml = [];
        for (const field of group.fields) {
          const id = `adv-${group.table}-${field.name}`;
          const input = await renderEditInput(
            field.input || { kind: 'text' }, field.value, id,
          );
          fieldHtml.push(`<div class="field"><label class="field-label" for="${esc(id)}">${esc(field.label || field.name)}${field.required ? ' *' : ''}</label>${input}</div>`);
        }
        groups.push(`<details class="card panel" open>
          <summary class="small" style="cursor:pointer">${esc(group.name_zh || group.table)} · ${AP.fmtCount(group.fields.length)} 个字段</summary>
          <div class="form-grid" style="margin-top:8px">${fieldHtml.join('')}</div>
        </details>`);
      }
      modal.body.innerHTML = `<div class="stack" style="gap:10px;max-height:72vh;overflow:auto">
        <div class="notice small">
          这里是未在上方业务字段卡片里展示的主表/关联表列；保存只提交发生变化的字段。主键、自动索引、计算/聚合字段和已展示字段不在本表单。
        </div>
        ${groups.join('')}
      </div>`;
      if (saveButton) saveButton.disabled = false;
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
    }
  }

  document.addEventListener('focusin', (ev) => {
    const input = ev.target.closest && ev.target.closest('[data-search-select-input]');
    if (!input) return;
    const wrapper = input.closest('[data-search-select]');
    if (!wrapper) return;
    document.querySelectorAll('[data-search-select]').forEach((other) => {
      if (other !== wrapper) closeSearchSelect(other, true);
    });
    const menu = wrapper.querySelector('[data-search-select-menu]');
    if (menu) menu.classList.remove('hidden');
    showAllSearchOptions(wrapper);
    positionSearchMenu(wrapper);
    setTimeout(() => { if (document.activeElement === input) input.select(); }, 0);
  });

  document.addEventListener('input', (ev) => {
    const input = ev.target.closest && ev.target.closest('[data-search-select-input]');
    if (!input) return;
    const wrapper = input.closest('[data-search-select]');
    if (!wrapper) return;
    const menu = wrapper.querySelector('[data-search-select-menu]');
    if (menu) menu.classList.remove('hidden');
    filterSearchSelect(wrapper);
    positionSearchMenu(wrapper);
  });

  document.addEventListener('mousedown', (ev) => {
    if (ev.target.closest && ev.target.closest('.search-select-option')) ev.preventDefault();
  });

  document.addEventListener('click', (ev) => {
    const option = ev.target.closest && ev.target.closest('.search-select-option');
    if (option) {
      const wrapper = option.closest('[data-search-select]');
      if (wrapper) selectSearchOption(wrapper, option);
      ev.preventDefault();
      return;
    }
    const activeInput = ev.target.closest && ev.target.closest('[data-search-select-input]');
    if (activeInput) {
      const wrapper = activeInput.closest('[data-search-select]');
      const menu = wrapper && wrapper.querySelector('[data-search-select-menu]');
      if (menu && menu.classList.contains('hidden')) {
        menu.classList.remove('hidden');
        if (wrapper) {
          showAllSearchOptions(wrapper);
          positionSearchMenu(wrapper);
        }
      }
      return;
    }
    if (ev.target.closest && ev.target.closest('[data-search-select]')) return;
    document.querySelectorAll('[data-search-select]').forEach((wrapper) => closeSearchSelect(wrapper, true));
  });

  document.addEventListener('focusout', (ev) => {
    const input = ev.target.closest && ev.target.closest('[data-search-select-input]');
    if (!input) return;
    const wrapper = input.closest('[data-search-select]');
    if (!wrapper) return;
    if (ev.relatedTarget && wrapper.contains(ev.relatedTarget)) return;
    setTimeout(() => {
      if (!wrapper.contains(document.activeElement)) closeSearchSelect(wrapper, true);
    }, 0);
  });

  function repositionOpenSearchMenus() {
    document.querySelectorAll('[data-search-select]').forEach((wrapper) => {
      const menu = wrapper.querySelector('[data-search-select-menu]');
      if (menu && !menu.classList.contains('hidden')) positionSearchMenu(wrapper);
    });
  }
  window.addEventListener('scroll', repositionOpenSearchMenus, true);
  window.addEventListener('resize', repositionOpenSearchMenus);

  document.addEventListener('keydown', (ev) => {
    const input = ev.target.closest && ev.target.closest('[data-search-select-input]');
    if (!input) return;
    const wrapper = input.closest('[data-search-select]');
    const menu = wrapper && wrapper.querySelector('[data-search-select-menu]');
    if (!menu || menu.classList.contains('hidden')) return;
    if (ev.key === 'Escape') {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      closeSearchSelect(wrapper, true);
      return;
    }
    if (ev.key === 'Enter') {
      const options = Array.from(menu.querySelectorAll('.search-select-option'));
      if (!options.some((option) => option.classList.contains('hidden'))) return;
      const first = options.find((option) => !option.classList.contains('hidden'));
      if (first) {
        ev.preventDefault();
        ev.stopImmediatePropagation();
        selectSearchOption(wrapper, first);
      }
    }
  });

  AP.openBusinessObject = async (typeId, key, campaign = null) => {
    if (!typeId || !key) return;
    AP.pushReturnState();
    await AP.go('business', { keepReturnStack: true });
    if (S.view !== 'business') {
      AP.discardReturnState();
      return;
    }
    const b = businessState();
    b.typeId = typeId;
    b.key = key || null;
    b.campaign = campaign || null;
    b.detail = null;
    b.modelRowKey = null;
    b.modelPending = [];
    b.modelApplyAll = false;
    b.mountModelState = null;
    b.items = [];
    b.total = 0;
    b.offset = 0;
    await AP.renderView();
  };
})();
