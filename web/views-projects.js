(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  const EVENT_LABEL = {
    created: '创建工程',
    layer_added: '新增变更层',
    layer_toggled: '开关变更层',
    layer_reverted: '撤回变更层',
    changes_added: '新增改动',
    change_removed: '移除改动',
    operation_removed: '移除操作',
    files_changed: '新增文件改动',
    import_pack_added: '导入 pack',
    business_operation: '业务操作',
    baseline_rebased: '重新对齐基线',
    project_copied: '复制工程',
  };
  const OP_LABEL = {
    update: '修改',
    insert: '新增',
    delete: '删除',
  };

  function state() {
    if (!S.projects) S.projects = { items: null, currentId: null, detail: null, loading: false };
    return S.projects;
  }

  async function refreshAfterSessionChange() {
    await AP.refreshProjectSession();
    try { await AP.refreshOverview(); } catch (_) { /* overview refreshes on next view */ }
    if (S.business) {
      S.business.types = null;
      S.business.detail = null;
      S.business.items = [];
      S.business.total = 0;
      S.business.offset = 0;
    }
  }

  AP.openProject = async (projectId) => {
    const s = state();
    AP.pushReturnState();
    s.currentId = projectId;
    s.detail = null;
    S.view = 'projects';
    await AP.renderView();
  };

  function parseJson(text, fallback = null) {
    if (text === null || text === undefined) return fallback;
    if (typeof text !== 'string') return text;
    try { return JSON.parse(text); } catch (_) { return fallback; }
  }

  function shortText(value, max = 110) {
    let text;
    if (value === null || value === undefined) text = '—';
    else if (value === '') text = '""';
    else if (typeof value === 'object') text = JSON.stringify(value);
    else text = AP.fmtVal(value);
    if (text.length > max) text = text.slice(0, max) + '…';
    return text;
  }

  function srcHtml(src, sourceTypes) {
    if (!src) return '<span class="faint">未知来源</span>';
    if (src.kind === 'project') {
      const st = (sourceTypes || {})[src.source_type] || src.source_type || '';
      const bits = [`<span class="tag">层 ${esc(src.layer_name || src.layer_id)}</span>`];
      if (st) bits.push(`<span class="faint small">${esc(st)}</span>`);
      if (src.change_id) bits.push(`<span class="faint small">#${esc(src.change_id)}</span>`);
      if (src.source_detail) bits.push(`<span class="faint small">${esc(src.source_detail)}</span>`);
      return `<span class="source-line">${bits.join('')}</span>`;
    }
    const synthetic = {
      pack: src.pack, kind: src.pack_kind || src.kind, file: src.file,
      is_datacore: src.is_datacore, layer_id: src.layer_id,
    };
    const bits = [AP.renderSource(synthetic, { layer: true })];
    if (src.loc_key) bits.push(`<span class="faint small mono">loc key: ${esc(src.loc_key)}</span>`);
    return bits.join(' ');
  }

  function updateNavCount() {
    const el = AP.$('#nav-projects');
    if (el && state().items) el.textContent = String(state().items.length);
  }

  V.projects = async (root) => {
    const s = state();
    if (s.currentId) await renderProject(root, s);
    else await renderProjectList(root, s);
  };

  async function renderProjectList(root, s) {
    AP.setHeader('工程文件', '工程文件', '每个工程文件对应一个输出 pack；改动通过变更层叠加，导出只写工作区。');
    root.innerHTML = '<div class="empty-state">读取工程文件…</div>';
    try {
      const data = await AP.get('/api/projects');
      s.items = data.items || [];
      if (data.session) S.session = data.session;
      AP.updateShell();
      updateNavCount();
      const cards = s.items.map((p) => {
        if (p.error) {
          return `<div class="card panel project-card"><div class="object-card-kicker mono">${esc(p.id)}</div>
            <div class="project-card-title">${esc(p.name || p.id)}</div>
            <div class="notice error">${esc(p.error)}</div></div>`;
        }
        const openLayer = p.is_open && S.session && S.session.layers
          ? (S.session.layers.find((layer) => layer.id === S.session.current_layer_id) || null)
          : null;
        return `<div class="card panel project-card" data-project-id="${esc(p.id)}">
          <div class="object-card-kicker mono">${esc(p.id)}</div>
          <div class="project-card-title">${esc(p.name)} ${p.is_open ? '<span class="tag schema">当前工程</span>' : ''}</div>
          <div class="project-pack"><span class="faint">输出 pack</span><span class="code">${esc(p.output_pack_name)}</span></div>
          <div class="project-meta">
            <span>修订 <b>${esc(p.revision)}</b></span>
            <span>${p.active_layer_count || 0}/${p.layer_count || 0} 个启用层</span>
            <span>${AP.fmtCount(p.change_count)} 条改动</span>
          </div>
          <div class="project-meta"><span>基线快照</span><span class="mono small">${esc(p.baseline_snapshot_id || '—')}</span></div>
          ${p.is_open ? `<div class="project-meta"><span>当前编辑层</span><span class="small">${esc(openLayer ? openLayer.name : '未选择')}</span></div>` : ''}
          <div class="project-meta"><span>更新于 ${esc(AP.fmtDate(p.updated_at))}</span><span>${AP.fmtCount(p.export_count)} 次导出</span></div>
          ${p.snapshot_id_differs ? '<div class="tag modified" style="align-self:flex-start">当前生效快照与基线 ID 不同，打开查看漂移</div>' : ''}
          <div class="project-card-actions">
            <button class="btn btn-primary btn-sm" data-project-open="${esc(p.id)}">进入</button>
            <button class="btn ${p.is_open ? '' : 'btn-primary'} btn-sm" data-project-session="${esc(p.id)}" data-session-enable="${p.is_open ? '0' : '1'}">${p.is_open ? '关闭工程' : '开启当前工程'}</button>
            <button class="btn btn-sm" data-project-duplicate="${esc(p.id)}" data-project-name="${esc(p.name)}" data-project-output="${esc(p.output_pack_name)}">复制</button>
            <button class="btn btn-danger btn-sm" data-project-delete="${esc(p.id)}">删除</button>
          </div>
        </div>`;
      }).join('');
      root.innerHTML = `
        <div class="toolbar">
          <button class="btn btn-primary" id="proj-new">新建工程</button>
          <span class="muted small">工程文件保存在 <span class="code">workbench/projects/</span>；导出包默认保存在 <span class="code">workbench/data/exports/</span>。</span>
        </div>
        ${s.items.length ? `<div class="grid-cards project-grid">${cards}</div>` : `<div class="empty-state">还没有工程文件。点「新建工程」创建一个。</div>`}`;
      root.querySelector('#proj-new').addEventListener('click', () => openCreateProjectModal(s));
      AP.$$('[data-project-open]', root).forEach((btn) => btn.addEventListener('click', async () => {
        AP.pushReturnState();
        s.currentId = btn.dataset.projectOpen;
        s.detail = null;
        await AP.renderView();
      }));
      AP.$$('[data-project-session]', root).forEach((btn) => btn.addEventListener('click', async () => {
        const projectId = btn.dataset.projectSession;
        const enable = btn.dataset.sessionEnable === '1';
        try {
          if (enable) await AP.post('/api/project/session/open', { project_id: projectId });
          else await AP.post('/api/project/session/close', { project_id: projectId });
          await refreshAfterSessionChange();
          await AP.renderView();
        } catch (e) {
          AP.toast(e.message, 'error');
        }
      }));
      AP.$$('[data-project-delete]', root).forEach((btn) => btn.addEventListener('click', () => {
        const item = s.items.find((x) => x.id === btn.dataset.projectDelete) || { id: btn.dataset.projectDelete, name: btn.dataset.projectDelete };
        confirmDeleteProject(item, s);
      }));
      AP.$$('[data-project-duplicate]', root).forEach((btn) => btn.addEventListener('click', () => {
        openDuplicateProjectModal(s, {
          id: btn.dataset.projectDuplicate,
          name: btn.dataset.projectName,
          output_pack_name: btn.dataset.projectOutput,
        });
      }));
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  function suggestCopyPackName(outputName) {
    const base = (outputName || 'project.pack').replace(/\.pack$/i, '');
    const short = base.length > 90 ? base.slice(0, 90) : base;
    return `${short}_copy.pack`;
  }

  function openDuplicateProjectModal(s, source) {
    const defaultName = `${source.name || '工程'} 副本`;
    const modal = AP.showModal({
      title: '另存 / 复制工程',
      subtitle: `源工程：${source.name || source.id}（${source.id}）`,
      wide: true,
      html: `<div class="form-grid">
        <div class="field wide"><label class="field-label">新工程名称</label><input id="dup-name" class="input" value="${esc(defaultName)}" autocomplete="off"></div>
        <div class="field wide"><label class="field-label">新工程输出 pack 名</label><input id="dup-output-pack" class="input mono" value="${esc(suggestCopyPackName(source.output_pack_name))}" autocomplete="off">
          <div class="field-hint">必须是字母数字、下划线、点或连字符组成的 .pack 文件名，不能使用官方包名。</div>
        </div>
        <div class="field wide"><div class="field-hint">
          新工程沿用源工程的基线快照、全部变更层和改动（包括关闭/撤回层），不复制导出记录和历史修订，新工程从一条「复制工程」修订开始。工程改动是即时保存的；此操作只创建新工程，不修改源工程。
        </div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '复制并打开', primary: true,
          onClick: async (close) => {
            const name = modal.body.querySelector('#dup-name').value.trim();
            const outputPack = modal.body.querySelector('#dup-output-pack').value.trim();
            if (!name) throw new Error('新工程名称不能为空');
            const result = await AP.post('/api/project/duplicate', {
              source_id: source.id, name, output_pack_name: outputPack,
            });
            close();
            AP.toast(`已复制工程：${result.name}`, 'success', { ms: 5000 });
            await AP.openProject(result.id);
          },
        },
      ],
    });
  }

  async function openCreateProjectModal(s) {
    let snapshots = [];
    try {
      const data = await AP.get('/api/snapshots');
      snapshots = data.items || [];
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    if (!snapshots.length) {
      AP.toast('还没有数据快照，请先在总览页导入', 'error');
      return;
    }
    const active = (S.overview && S.overview.snapshot && S.overview.snapshot.id) || '';
    const opts = snapshots.map((sn) => `<option value="${esc(sn.id)}" ${sn.id === active ? 'selected' : ''}>${esc(sn.id)}${sn.created_at ? ' · ' + esc(AP.fmtDate(sn.created_at)) : ''}</option>`).join('');
    const modal = AP.showModal({
      title: '新建工程',
      subtitle: '基线只引用快照，不复制整包数据',
      html: `<div class="form-grid">
        <div class="field"><label class="field-label">工程名称</label><input id="new-project-name" class="input" placeholder="例如：异乡人扩展" autocomplete="off"></div>
        <div class="field"><label class="field-label">输出 pack 名（必须 .pack）</label><input id="new-project-pack" class="input mono" value="my_mod.pack" autocomplete="off"></div>
        <div class="field wide"><label class="field-label">基线快照</label><select id="new-project-snapshot" class="input">${opts}</select></div>
      </div>
      <div class="notice" style="margin-top:14px">工程中的改动按变更层记录，不改动基线和硬盘上的 pack。输出 pack 名不能使用官方包名。</div>`,
      actions: [
        { label: '取消' },
        {
          label: '创建', primary: true,
          onClick: async (close) => {
            const name = modal.body.querySelector('#new-project-name').value.trim();
            const pack = modal.body.querySelector('#new-project-pack').value.trim();
            const snapshotId = modal.body.querySelector('#new-project-snapshot').value;
            if (!name) throw new Error('请填写工程名称');
            if (!pack) throw new Error('请填写输出 pack 名');
            const detail = await AP.post('/api/projects', { name, output_pack_name: pack, snapshot_id: snapshotId });
            close();
            AP.pushReturnState();
            s.currentId = detail.id;
            s.detail = detail;
            s.items = null;
            AP.toast('工程已创建', 'success');
            await AP.renderView();
          },
        },
      ],
    });
  }

  function confirmDeleteProject(item, s) {
    AP.showModal({
      title: '删除工程文件？',
      subtitle: item.name || item.id,
      html: `<div class="notice warn">只会删除 <span class="code">${esc(item.id)}.atilaproj</span> 这个工程文件；已经导出的 pack 不会被删除，基线快照也不会被删除。</div>`,
      actions: [
        { label: '取消' },
        {
          label: '删除', danger: true,
          onClick: async (close) => {
            await AP.del('/api/projects/' + AP.enc(item.id));
            close();
            s.currentId = null;
            s.detail = null;
            s.items = null;
            AP.toast('工程文件已删除', 'success');
            await refreshAfterSessionChange();
            await AP.renderView();
          },
        },
      ],
    });
  }

  function confirmRebase(detail, s) {
    const drift = detail.drift || {};
    const target = drift.active_snapshot_id || '';
    const affected = drift.affected || { total: 0, note: '' };
    AP.showModal({
      title: '重新对齐基线？',
      subtitle: `目标快照 ${target || '—'}`,
      html: `<div class="notice warn">
        工程基线将从 <span class="mono">${esc(drift.baseline_snapshot_id || '—')}</span> 改为当前生效快照 <span class="mono">${esc(target || '—')}</span>。
        变更层和原子改动不会被删除，旧基线快照也保留；预览和导出会按新基线重新计算，变更是否仍有效请检查预览与导出前清单。
        ${affected.total ? `<br>当前检测到 <b>${AP.fmtCount(affected.total)}</b> 个受影响改动目标（行/loc）；对齐前建议先查看漂移区里的差异。` : ''}
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '重新对齐', primary: true,
          onClick: async (close) => {
            await AP.post('/api/project/rebase', { project_id: s.currentId, snapshot_id: target });
            close();
            AP.toast('工程基线已重新对齐', 'success');
            await refreshAfterSessionChange();
            await AP.renderView();
          },
        },
      ],
    });
  }

  function eventSummary(ev) {
    const d = parseJson(ev.detail_json, {}) || {};
    const note = d.note ? ` · 说明：${d.note}` : '';
    switch (ev.event) {
      case 'created':
        return `基线快照 ${d.baseline_snapshot_id || '—'}`;
      case 'layer_added':
        return `层 #${d.layer_id || '—'} · ${d.name || ''} · ${d.source_type || ''}`;
      case 'changes_added':
        return `层 #${d.layer_id || '—'} · ${(d.change_ids || []).length} 条改动${(d.file_change_ids || d.paths || []).length ? ' · ' + AP.fmtCount((d.file_change_ids || d.paths || []).length) + ' 个文件' : ''}${note}`;
      case 'import_pack_added': {
        const files = (d.file_change_ids || d.paths || []).length;
        return `层 #${d.layer_id || '—'} · ${(d.change_ids || []).length} 条改动${files ? ' · ' + AP.fmtCount(files) + ' 个文件' : ''}${note}`;
      }
      case 'files_changed':
        return `层 #${d.layer_id || '—'} · ${AP.fmtCount((d.paths || []).length)} 个文件${note}`;
      case 'change_removed':
        return `层 #${d.layer_id || '—'} · 移除改动 #${d.change_id || '—'}${d.removed_operation ? ' · 空操作已移除' : ''}`;
      case 'operation_removed':
        return `层 #${d.layer_id || '—'} · 移除操作 #${d.operation_id || '—'} · ${d.name || ''} · 字段 ${AP.fmtCount(d.change_count || 0)} / 文件 ${AP.fmtCount(d.file_count || 0)}`;
      case 'layer_toggled':
        return `层 #${d.layer_id || '—'} · ${d.enabled ? '启用' : '停用'}`;
      case 'layer_reverted':
        return `层 #${d.layer_id || '—'}`;
      case 'business_operation':
        if (d.operation === 'clone_unit') {
          const p = d.params || {};
          return `层 #${d.layer_id || '—'} · 克隆 ${p.source_unit || '?'} → ${p.new_unit || '?'} · 插入 ${AP.fmtCount(d.inserted || 0)}${note}`;
        }
        if (d.operation === 'batch_unit_abilities') {
          const p = d.params || {};
          return `层 #${d.layer_id || '—'} · 兵种技能${p.mode === 'remove' ? '移除' : '添加'} · 插入 ${AP.fmtCount(d.inserted || 0)} / 删除 ${AP.fmtCount(d.deleted || 0)} / 跳过 ${AP.fmtCount(d.skipped || 0)}${note}`;
        }
        return `层 #${d.layer_id || '—'} · ${d.operation || ''} · 插入 ${AP.fmtCount(d.inserted || 0)} / 跳过 ${AP.fmtCount(d.skipped_existing || 0)}${note}`;
      case 'baseline_rebased':
        return `基线 ${d.from_snapshot_id || '—'} → ${d.to_snapshot_id || '—'}`;
      case 'project_copied':
        return `复制自 ${d.source_project_id || '—'} · 层 ${AP.fmtCount(d.layers || 0)} · 改动 ${AP.fmtCount(d.changes || 0)}`;
      default:
        return '';
    }
  }

  function changeTarget(c) {
    if (c.kind === 'loc') return `<span class="mono">${esc(c.row_key)}</span> <span class="faint small">loc</span>`;
    const col = c.column_name && c.column_name !== '*' ? ` · ${c.column_name}` : '';
    return `<span class="mono">${esc(c.table_name || '')}</span><div class="faint small">${esc(c.row_key || '')}${esc(col)}</div>`;
  }

  function changeValue(v) {
    return `<span class="mono">${esc(shortText(v, 70))}</span>`;
  }

  function layerChangesHtml(changes, detail) {
    if (!changes || !changes.length) return '<div class="muted small" style="padding:10px 0">这个层还没有改动。</div>';
    const rows = changes.map((c) => {
      const oldVal = parseJson(c.old_value_json, null);
      const newVal = parseJson(c.new_value_json, null);
      const oldSrc = parseJson(c.old_source_json, null);
      return `<tr>
        <td class="num faint">${esc(c.id)}</td>
        <td><span class="tag modified">${esc(OP_LABEL[c.operation] || c.operation)}</span></td>
        <td>${changeTarget(c)}</td>
        <td>${changeValue(oldVal)}</td>
        <td>${changeValue(newVal)}</td>
        <td>${srcHtml(oldSrc, detail.source_types)}</td>
      </tr>`;
    }).join('');
    return `<details class="layer-changes" open>
      <summary class="small muted">改动记录（${AP.fmtCount(changes.length)}）</summary>
      <div class="table-wrap"><table class="sys-table">
        <thead><tr><th>#</th><th>操作</th><th>对象</th><th>原值</th><th>新值</th><th>原值来源</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
    </details>`;
  }

  function operationHtml(op, detail) {
    const sourceLabel = (detail.source_types || {})[op.source_type] || op.source_type_label || op.source_type || '';
    const fileRows = (op.files || []).map((file) => {
      const action = file.operation === 'add' ? '新增文件' : file.operation === 'delete' ? '移除文件' : '替换文件';
      return `<div class="diff-line"><span class="tag modified">${esc(action)}</span> <span class="mono">${esc(file.path || '')}</span> <span class="faint small">${esc(AP.fmtBytes(file.size || 0))}</span></div>`;
    }).join('');
    const rows = (op.rows || []).map((row) => {
      const action = OP_LABEL[row.action] || row.action || '修改';
      const target = row.kind === 'loc'
        ? `<span class="mono">${esc(row.row_key || '')}</span> <span class="faint small">loc</span>`
        : `<span class="mono">${esc(row.table || '')}</span><div class="faint small">${esc(row.row_key || '')}</div>`;
      const changes = (row.changes || []).map((c) => {
        const oldVal = parseJson(c.old_value_json, null);
        const newVal = parseJson(c.new_value_json, null);
        const column = c.column_name && c.column_name !== '*' ? c.column_name : '整行';
        return `<div class="diff-line"><span class="mono">${esc(column)}</span>: ${esc(shortText(oldVal, 80))} → ${esc(shortText(newVal, 80))} <button class="btn btn-sm btn-ghost" data-proj-remove-change="${esc(c.id)}" title="只移除这条字段改动">移除</button></div>`;
      }).join('');
      return `<details class="relation-card" style="margin-top:6px">
        <summary class="small" style="cursor:pointer"><span class="tag modified">${esc(action)}</span> ${target} <span class="faint">${AP.fmtCount(row.change_count || 0)} 个字段</span></summary>
        <div class="small" style="margin-top:6px">${changes || '<span class="faint">没有字段明细</span>'}</div>
      </details>`;
    }).join('');
    return `<div class="card relation-card operation-card" style="margin-bottom:8px">
      <div class="relation-head">
        <div><span class="tag">${esc(sourceLabel)}</span> <b>${esc(op.name || op.kind || '操作')}</b></div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <div class="faint small">${AP.fmtCount(op.row_count || 0)} 行 · ${AP.fmtCount(op.change_count || 0)} 个字段${op.file_count ? ' · ' + AP.fmtCount(op.file_count) + ' 个文件' : ''} · ${esc(AP.fmtDate(op.created_at))}</div>
          <button class="btn btn-sm btn-danger" data-proj-remove-operation="${esc(op.id)}" title="移除整个操作，包括其中所有字段和文件改动">移除操作</button>
        </div>
      </div>
      ${op.source_detail ? `<div class="faint small" style="margin-top:4px" title="${esc(op.source_detail)}">${esc(shortText(op.source_detail, 180))}</div>` : ''}
      ${op.note ? `<div class="small" style="margin-top:6px;white-space:pre-wrap"><span class="faint">说明：</span>${esc(op.note)}</div>` : ''}
      <details class="small" style="margin-top:6px"><summary class="muted" style="cursor:pointer">展开 ${AP.fmtCount(op.row_count || 0)} 条行改动${op.file_count ? ' / ' + AP.fmtCount(op.file_count) + ' 个文件' : ''}</summary>${rows}${fileRows ? `<div style="margin-top:6px">${fileRows}</div>` : ''}</details>
    </div>`;
  }

  function layerOperationsHtml(operations, detail) {
    if (!operations || !operations.length) return '<div class="muted small" style="padding:10px 0">这个层还没有操作。</div>';
    return `<div class="layer-operations">${operations.map((op) => operationHtml(op, detail)).join('')}</div>`;
  }

  function layerHtml(layer, changes, detail) {
    const sourceLabel = (detail.source_types || {})[layer.source_type] || layer.source_type;
    const isReverted = !!layer.reverted_at;
    const enabled = !!layer.enabled && !isReverted;
    const status = isReverted ? '<span class="tag">已撤回</span>' : (enabled ? '<span class="tag schema">启用中</span>' : '<span class="tag">已停用</span>');
    const buttons = [];
    if (!isReverted) {
      buttons.push(`<button class="btn btn-sm" data-proj-action="toggle-layer" data-layer-id="${layer.id}" data-enable="${enabled ? '0' : '1'}">${enabled ? '停用' : '启用'}</button>`);
      if (enabled) {
        buttons.push(`<button class="btn btn-sm" data-proj-action="open-change" data-layer-id="${layer.id}">添加改动</button>`);
      }
      buttons.push(`<button class="btn btn-sm btn-danger" data-proj-action="revert-layer" data-layer-id="${layer.id}">撤回层</button>`);
    }
    const operations = (detail.operations || []).filter((op) => op.layer_id === layer.id);
    return `<div class="card panel layer-card" data-layer-id="${layer.id}">
      <div class="layer-head">
        <div>
          <h3 class="section-title">层 ${layer.id} · ${esc(layer.name)} ${status}</h3>
          <div class="section-sub">${esc(sourceLabel)}${layer.source_detail ? ' · ' + esc(layer.source_detail) : ''}${layer.author ? ' · ' + esc(layer.author) : ''} · ${esc(AP.fmtDate(layer.created_at))} · ${AP.fmtCount(layer.operation_count || 0)} 个操作 / ${AP.fmtCount(layer.change_count || 0)} 个字段改动${layer.file_change_count ? ' / ' + AP.fmtCount(layer.file_change_count) + ' 个文件改动' : ''}</div>
          ${layer.description ? `<div class="faint small" style="margin-top:4px">${esc(layer.description)}</div>` : ''}
        </div>
        <div class="layer-actions">${buttons.join('')}</div>
      </div>
      ${operations.length ? layerOperationsHtml(operations, detail) : layerChangesHtml(changes, detail)}
    </div>`;
  }

  function previewHtml(detail) {
    const p = detail.preview;
    if (!p) {
      return `<div class="notice error">预览不可用：${esc(detail.preview_error || '基线快照或工程数据无法读取')}</div>`;
    }
    const db = p.db || [];
    const loc = p.loc || [];
    if (!db.length && !loc.length && !(p.warnings || []).length) {
      return '<div class="empty-state">启用的变更层暂时没有有效改动。</div>';
    }
    const dbRows = db.map((d) => {
      const status = d.status === 'insert' ? '新增行' : (d.status === 'delete' ? '删除行' : '修改');
      let body = '';
      if (d.status === 'update' && d.changed_fields && d.changed_fields.length) {
        body = d.changed_fields.map((f) => `<div class="diff-line"><span class="mono">${esc(f)}</span>: ${esc(shortText(d.base_data && d.base_data[f], 70))} → ${esc(shortText(d.final_data && d.final_data[f], 70))}</div>`).join('');
      } else {
        body = `<div class="diff-line">${d.status === 'insert' ? '整行新增' : '整行删除'}</div>`;
      }
      const conflicts = (d.conflicts || []).map((c) => {
        const chain = (c.changes || []).map((ch) => `层 ${esc(ch.layer_name || ch.layer_id)} (#${esc(ch.change_id)})`).join(' → ');
        return `<div class="conflict-line"><span class="faint small">覆盖链</span> <span class="mono">${esc(c.column)}</span>: ${chain}</div>`;
      }).join('');
      return `<div class="preview-item">
        <div class="preview-head"><span class="mono">${esc(d.table)} / ${esc(d.row_key)}</span><span class="tag modified">${status}</span></div>
        ${body}
        ${conflicts}
        <div class="source-line" style="margin-top:6px">${srcHtml(d.source, detail.source_types)}</div>
      </div>`;
    }).join('');
    const locRows = loc.map((d) => {
      const conflicts = (d.conflicts || []).map((c) => {
        const chain = (c.changes || []).map((ch) => `层 ${esc(ch.layer_name || ch.layer_id)} (#${esc(ch.change_id)})`).join(' → ');
        return `<div class="conflict-line"><span class="faint small">覆盖链</span>: ${chain}</div>`;
      }).join('');
      return `<div class="preview-item">
        <div class="preview-head"><span class="mono">${esc(d.key)}</span><span class="tag modified">${d.status === 'insert' ? '新增' : (d.status === 'delete' ? '删除' : '修改')}</span></div>
        <div class="diff-line">${esc(shortText(d.base_text, 90))} → ${esc(shortText(d.final_text, 90))}</div>
        ${conflicts}
        <div class="source-line" style="margin-top:6px">${srcHtml(d.source, detail.source_types)}</div>
      </div>`;
    }).join('');
    const warnings = (p.warnings || []).length ? `<div class="notice warn" style="margin-top:10px"><b>应用时的提示</b><ul style="margin:6px 0 0 18px;padding:0">${p.warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : '';
    return `<div class="card panel preview-card">
      <div class="section-head"><div><h3 class="section-title">数据表有效改动 <span class="muted small">${AP.fmtCount(db.length)} 处</span></h3><div class="section-sub">关闭某层后这里会按启用层重新计算；最上层后覆盖前层，最终来源显示在每项下方。</div></div></div>
      ${db.length ? `<div class="preview-list">${dbRows}</div>` : '<div class="muted small">没有数据表改动。</div>'}
    </div>
    <div class="card panel preview-card" style="margin-top:12px">
      <div class="section-head"><div><h3 class="section-title">本地化有效改动 <span class="muted small">${AP.fmtCount(loc.length)} 个 key</span></h3><div class="section-sub">导出时只写这些 key。</div></div></div>
      ${loc.length ? `<div class="preview-list">${locRows}</div>` : '<div class="muted small">没有本地化改动。</div>'}
      ${warnings}
    </div>`;
  }

  function validationItemHtml(item) {
    const level = item.level || 'info';
    const label = level === 'error' ? '错误' : (level === 'warning' ? '警告' : '提示');
    const loc = [];
    if (item.table) loc.push(item.table);
    if (item.row_key) loc.push(item.row_key);
    if (item.column) loc.push(item.column);
    if (item.to_table) loc.push('→ ' + item.to_table + (item.to_column ? '.' + item.to_column : ''));
    if (Array.isArray(item.loc_keys) && item.loc_keys.length) loc.push(item.loc_keys.join(' / '));
    if (Array.isArray(item.rows) && item.rows.length) loc.push(item.rows.slice(0, 5).join(' / '));
    return `<div class="preview-item">
      <div><span class="tag ${esc(level)}">${label}</span> <span>${esc(item.message || item.code || '')}</span></div>
      ${loc.length ? `<div class="faint small mono" style="margin-top:4px;word-break:break-word">${esc(loc.join(' · '))}</div>` : ''}
    </div>`;
  }

  function validationHtml(validation) {
    if (!validation) return '<div class="muted small">校验尚未计算。</div>';
    const c = validation.counts || {};
    const blocks = [
      ['errors', '错误', 'error', true],
      ['warnings', '警告', 'warning', true],
      ['infos', '提示', 'info', false],
    ].map(([key, label, level, open]) => {
      const items = validation[key] || [];
      if (!items.length) return '';
      return `<details class="layer-changes" ${open ? 'open' : ''}>
        <summary class="small muted">${label}（${AP.fmtCount(c[key] || items.length)}）</summary>
        <div class="preview-list">${items.map(validationItemHtml).join('')}</div>
        ${(c[key] || items.length) > items.length ? '<div class="faint small" style="margin-top:6px">只显示前 ' + items.length + ' 条，共 ' + AP.fmtCount(c[key]) + ' 条。</div>' : ''}
      </details>`;
    }).join('');
    const head = `<div class="section-head"><div><h3 class="section-title">工程校验</h3>
      <div class="section-sub">错误 ${AP.fmtCount(c.errors || 0)} · 警告 ${AP.fmtCount(c.warnings || 0)} · 提示 ${AP.fmtCount(c.infos || 0)}。错误默认阻止导出，可在确认后忽略并记录。</div></div></div>`;
    const sentinels = (validation.reference_sentinels || []).map((item) => {
      const values = (item.values || []).map((v) => `<span class="code">${esc(v)}</span>`).join(' / ');
      return `<div class="notice small" style="margin-bottom:8px">已知引用白名单：<span class="code">${esc(item.table)}.${esc(item.column)}</span> = ${values}；${esc(item.note || '')}</div>`;
    }).join('');
    return `<div class="card panel">${head}${sentinels}${blocks || '<div class="notice success">校验未发现错误、警告或提示。</div>'}</div>`;
  }

  function manifestSummary(record) {
    const manifest = parseJson(record.manifest_json, {}) || {};
    const tables = manifest.tables || [];
    const parts = [];
    tables.forEach((t) => parts.push(`${t.table} (${t.mode === 'datacore' ? 'datacore' : 'fragment'} · ${AP.fmtCount(t.row_count)} 行)`));
    if (manifest.loc) parts.push(`${AP.fmtCount(manifest.loc.key_count)} 个 loc key`);
    const rb = manifest.readback || {};
    const layers = (manifest.layers || []).map((l) => `#${l.id} ${l.name}`).join('、');
    return `<div class="small muted">${esc(parts.join(' · '))}</div>
      <div class="faint small">回读：${AP.fmtCount(rb.rows || 0)} 行 · ${AP.fmtCount(rb.loc_keys || 0)} loc key${manifest.pack_size ? ' · ' + AP.fmtBytes(manifest.pack_size) : ''}${layers ? ' · 层：' + esc(layers) : ''}</div>`;
  }

  function verificationReportHtml(report) {
    const sourceLine = AP.renderSource({ pack: report.pack_name, kind: 'local', file: report.pack_path });
    const tableRows = (report.tables || []).map((t) => {
      const details = [];
      if (t.error) details.push(`<div class="small danger">${esc(t.error)}</div>`);
      if (t.file_errors && t.file_errors.length) details.push(`<div class="small danger">文件读取错误：${t.file_errors.map((x) => esc(x.path + ' (' + x.error + ')')).join('；')}</div>`);
      if (t.missing && t.missing.length) details.push(`<div class="small">验证结果缺少：<span class="mono">${t.missing.map(esc).join(', ')}</span>${t.missing_truncated ? ' …' : ''}</div>`);
      if (t.extra && t.extra.length) details.push(`<div class="small">验证结果多出：<span class="mono">${t.extra.map(esc).join(', ')}</span>${t.extra_truncated ? ' …' : ''}</div>`);
      if (t.different && t.different.length) details.push(`<div class="small">字段不同：${t.different.map((x) => `<span class="mono">${esc(x.row_key)}</span>（${esc((x.fields || []).join(', '))}）`).join('；')}${t.different_truncated ? ' …' : ''}</div>`);
      return `<tr>
        <td class="mono">${esc(t.table)}</td>
        <td><span class="tag ${t.mode === 'datacore' ? 'datacore' : 'modified'}">${esc(t.mode || '?')}</span></td>
        <td class="num">${AP.fmtCount(t.pack_rows || 0)}</td>
        <td class="num">${AP.fmtCount(t.verified_effective_rows || 0)}</td>
        <td class="num">${AP.fmtCount(t.expected_effective_rows == null ? '—' : t.expected_effective_rows)}</td>
        <td><span class="tag ${t.match ? 'schema' : 'error'}">${t.match ? '通过' : '不一致'}</span></td>
      </tr>${details.length ? `<tr><td colspan="6" style="background:rgba(0,0,0,.12)">${details.join('')}</td></tr>` : ''}`;
    }).join('');
    const loc = report.loc || {};
    const locDetails = [];
    if (loc.missing && loc.missing.length) locDetails.push(`<div class="small">缺少 key：<span class="mono">${loc.missing.map(esc).join(', ')}</span></div>`);
    if (loc.extra && loc.extra.length) locDetails.push(`<div class="small">多出 key：<span class="mono">${loc.extra.map(esc).join(', ')}</span></div>`);
    if (loc.different && loc.different.length) locDetails.push(`<div class="small">文本不同：${loc.different.map((x) => `<span class="mono">${esc(x.key)}</span>（验证：${esc(shortText(x.pack_text, 50))} / 预期：${esc(shortText(x.expected_text, 50))}）`).join('；')}</div>`);
    if (loc.file_errors && loc.file_errors.length) locDetails.push(`<div class="small danger">loc 文件读取错误：${loc.file_errors.map((x) => esc(x.path + ' (' + x.error + ')')).join('；')}</div>`);
    const notices = [];
    if (!report.sha256_ok) notices.push('<div class="notice error" style="margin-bottom:10px">导出记录中的 SHA-256 与磁盘上的 pack 不一致。</div>');
    if (!report.same_revision) notices.push(`<div class="notice warn" style="margin-bottom:10px">工程在导出后已有新修订（导出时修订 ${esc(report.export_revision)}，当前修订 ${esc(report.project_revision)}）；本次对比按当前工程预览进行。</div>`);
    return `<div class="notice ${report.ok ? 'success' : 'error'}" style="margin-bottom:12px">
        <b>${report.ok ? '验证通过' : '验证未通过'}</b>：导出 pack 已按加载层规则重新读入并与工程当前预览比对。${report.ok ? '数据与来源检查通过。' : '存在差异或读取问题，详见下表。'}
      </div>
      ${report.ok ? `<div class="toolbar" style="margin-bottom:10px">
        <button class="btn btn-sm" id="verify-save-snapshot">保存为验证快照</button>
        <span class="faint small">复制基线快照并追加导出 pack 为加载层；会增加一份较大的快照文件，不切换当前快照。</span>
        <span id="verify-save-result" class="faint small"></span>
      </div>` : ''}
      ${notices.join('')}
      <div class="card panel" style="margin-bottom:12px">
        <div class="kv-grid">
          <div class="kv"><div class="kv-key">来源层（导出 pack 本身）</div><div class="kv-val">${sourceLine}</div></div>
          <div class="kv"><div class="kv-key">缓存/读取文件</div><div class="kv-val small">DB 文件 ${AP.fmtCount((report.source && report.source.db_files) ? report.source.db_files.length : 0)} · loc 文件 ${AP.fmtCount((report.source && report.source.loc_files) ? report.source.loc_files.length : 0)}</div></div>
          <div class="kv"><div class="kv-key">导出记录修订 / 当前修订</div><div class="kv-val small">${esc(report.export_revision)} / ${esc(report.project_revision)}</div></div>
          <div class="kv"><div class="kv-key">SHA-256</div><div class="kv-val small">${report.sha256_ok ? '与导出记录一致' : '不一致'}</div></div>
        </div>
      </div>
      <div class="card panel" style="margin-bottom:12px">
        <div class="section-head"><div><h3 class="section-title">表加载结果</h3><div class="section-sub">按加载层规则把导出文件应用到工程基线后，与当前工程有效数据逐表比对。</div></div></div>
        ${tableRows ? `<div class="table-wrap"><table class="sys-table">
          <thead><tr><th>表</th><th>形态</th><th>导出文件行数</th><th>验证生效行数</th><th>预览生效行数</th><th>结果</th></tr></thead>
          <tbody>${tableRows}</tbody>
        </table></div>` : '<div class="muted small">导出 pack 没有 DB 表文件。</div>'}
        ${(report.table_files_missing || []).length ? `<div class="notice error" style="margin-top:10px">以下工程改动表没有进入导出 pack：${esc(report.table_files_missing.join(', '))}</div>` : ''}
      </div>
      <div class="card panel">
        <div class="section-head"><div><h3 class="section-title">本地化结果</h3><div class="section-sub">只比对相对基线变更的 loc key；导出包内必须正好包含这些 key。</div></div></div>
        <div class="small" style="margin-bottom:8px">预期 key ${AP.fmtCount(loc.expected_keys || 0)} · 导出 pack key ${AP.fmtCount(loc.packed_keys || 0)} · <span class="${loc.match ? 'muted' : 'danger'}">${loc.match ? '一致' : '不一致'}</span></div>
        ${locDetails.length ? `<div class="notice warn">${locDetails.join('')}</div>` : ''}
      </div>`;
  }

  async function verifyExportRecord(s, exportId, btn) {
    if (btn) { btn.disabled = true; btn.textContent = '验证中…'; }
    try {
      const report = await AP.post('/api/project/verify-export', { project_id: s.currentId, export_id: exportId });
      const modal = AP.showModal({
        title: '导出包加载层验证', subtitle: `${report.pack_name} · 导出 #${report.export_id}`,
        wide: true, html: verificationReportHtml(report),
      });
      const saveBtn = modal.body.querySelector('#verify-save-snapshot');
      if (saveBtn) {
        saveBtn.addEventListener('click', async () => {
          saveBtn.disabled = true;
          const resultEl = modal.body.querySelector('#verify-save-result');
          if (resultEl) resultEl.textContent = '正在保存快照…';
          try {
            const saved = await AP.post('/api/project/verify-export', {
              project_id: s.currentId, export_id: exportId, save_snapshot: true,
            });
            const snap = saved.snapshot || {};
            saveBtn.textContent = '已保存验证快照';
            if (resultEl) resultEl.textContent = '快照：' + (snap.id || '已保存');
            AP.toast('验证快照已保存：' + (snap.id || ''), 'success', {
              ms: 7000,
              action: { label: '打开快照页', onClick: () => { AP.go('snapshots'); } },
            });
          } catch (e) {
            if (resultEl) resultEl.textContent = '';
            saveBtn.disabled = false;
            AP.toast(e.message, 'error');
          }
        });
      }
    } catch (e) {
      AP.toast(e.message, 'error');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '作为加载层验证'; }
    }
  }

  function exportPlanHtml(plan) {
    if (!plan || !plan.has_changes) {
      return '<div class="notice warn">当前没有有效改动可导出。启用变更层或添加改动后，这里会列出将写入的表、行和 loc key。</div>';
    }
    const tables = plan.tables || [];
    const rows = tables.map((t) => `<tr>
      <td class="mono">${esc(t.table)}</td>
      <td><span class="tag ${t.mode === 'datacore' ? 'datacore' : 'modified'}">${t.mode}</span></td>
      <td class="num">${AP.fmtCount(t.row_count)}</td>
      <td class="small muted">${AP.fmtCount(t.baseline_rows)} 基线 · +${AP.fmtCount(t.inserts)} / ~${AP.fmtCount(t.updates)} / -${AP.fmtCount(t.deletes)}</td>
    </tr>`).join('');
    const datacore = tables.filter((t) => t.mode === 'datacore');
    return `<div class="card panel" style="margin-bottom:10px;background:rgba(0,0,0,.12)">
      <div class="section-head" style="margin-bottom:8px"><div><h3 class="section-title">导出前清单</h3><div class="section-sub">只写入相对基线有净改动的行；loc 只写变更 key。</div></div></div>
      ${tables.length ? `<div class="table-wrap"><table class="sys-table">
        <thead><tr><th>表</th><th>形态</th><th>将写入行数</th><th>构成</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>` : ''}
      <div class="small" style="margin-top:8px">loc：${AP.fmtCount(plan.loc ? plan.loc.key_count : 0)} 个 key${plan.loc && plan.loc.key_count ? ' · <span class="mono">' + esc(plan.loc.keys.slice(0, 12).join(', ')) + (plan.loc.keys.length > 12 ? '…' : '') + '</span>' : ''}</div>
      ${datacore.length ? `<div class="notice warn" style="margin-top:10px">有删除行的表使用 datacore 整表替换：${datacore.map((t) => `${esc(t.table)}（整表 ${AP.fmtCount(t.row_count)} 行）`).join('、')}。这比 fragment 体积大、影响面广，游戏内可行性仍需按项目流程验证。</div>` : '<div class="notice" style="margin-top:10px">没有删行，全部表使用 fragment，只写入变更行。</div>'}
      ${(plan.warnings || []).length ? `<div class="notice warn" style="margin-top:10px"><b>提示</b><ul style="margin:6px 0 0 18px;padding:0">${plan.warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : ''}
    </div>`;
  }

  function exportsHtml(detail) {
    const items = detail.exports || [];
    if (!items.length) return '<div class="muted small">还没有导出记录。</div>';
    return `<div class="stack">${items.map((e) => `<div class="card panel export-card">
      <div class="preview-head"><span class="mono">${esc(e.pack_name)}</span><span class="faint small">修订 ${esc(e.revision)} · ${esc(AP.fmtDate(e.created_at))}</span></div>
      <div class="small mono file" style="margin-top:6px;word-break:break-word">${esc(e.pack_path)}</div>
      <div class="faint small mono" style="margin-top:4px">sha256: ${esc(e.pack_sha256 || '')}</div>
      <div style="margin-top:8px">${manifestSummary(e)}</div>
      <div style="margin-top:8px"><button class="btn btn-sm" data-verify-export="${e.id}">作为加载层验证</button></div>
    </div>`).join('')}</div>`;
  }

  function revisionsHtml(detail) {
    const items = detail.revisions || [];
    if (!items.length) return '<div class="muted small">没有修订记录。</div>';
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>修订</th><th>时间</th><th>事件</th><th>摘要</th></tr></thead>
      <tbody>${items.map((r) => `<tr>
        <td class="num">${esc(r.id)}</td>
        <td class="small">${esc(AP.fmtDate(r.created_at))}</td>
        <td>${esc(EVENT_LABEL[r.event] || r.event)}</td>
        <td class="small muted">${esc(eventSummary(r))}</td>
      </tr>`).join('')}</tbody>
    </table></div>`;
  }

  function affectedItemHtml(item) {
    const label = item.kind === 'loc' ? item.key : `${item.table} / ${item.row_key}`;
    const labelText = item.difference === 'added' ? '当前快照新增' : (item.difference === 'removed' ? '当前快照删除' : '当前快照修改');
    let body = '';
    if (item.kind === 'loc') {
      body = `<div class="diff-line">${esc(shortText(item.baseline_text, 80))} → ${esc(shortText(item.active_text, 80))}</div>`;
    } else if (item.difference === 'changed') {
      body = (item.changed_fields || []).slice(0, 20).map((f) => `<div class="diff-line"><span class="mono">${esc(f)}</span>: ${esc(shortText((item.baseline_data || {})[f], 60))} → ${esc(shortText((item.active_data || {})[f], 60))}</div>`).join('');
      if ((item.changed_fields || []).length > 20) body += '<div class="faint small">… 仅显示前 20 个字段</div>';
    } else {
      body = `<div class="diff-line">${item.difference === 'added' ? '当前快照中新增了这行' : '当前快照中删除了这行'}</div>`;
    }
    return `<div class="preview-item">
      <div class="preview-head"><span class="mono">${esc(label)}</span><span class="tag modified">${labelText}</span></div>
      ${body}
      <div class="faint small" style="margin-top:6px">工程改动 ID: ${esc((item.change_ids || []).join(', '))}</div>
    </div>`;
  }

  function driftHtml(detail) {
    const drift = detail.drift || {};
    const affected = drift.affected || { items: [], total: 0, truncated: false, note: '' };
    const affectedHtml = affected.total > 0
      ? `<details class="layer-changes">
          <summary class="small muted">受影响改动（${AP.fmtCount(affected.total)}）</summary>
          <div class="faint small" style="margin:6px 0">${esc(affected.note || '')}</div>
          <div class="preview-list">${(affected.items || []).map(affectedItemHtml).join('')}</div>
          ${affected.truncated ? '<div class="faint small" style="margin-top:6px">只显示前 500 个，受影响目标未全部列出。</div>' : ''}
        </details>`
      : `<div class="faint small" style="margin-top:6px">${esc(affected.note || '在当前生效快照中未发现受影响改动')}</div>`;
    const canRebase = !!(drift.active_snapshot_id && (drift.baseline_missing || drift.active_snapshot_id !== drift.baseline_snapshot_id));
    const rebaseHtml = canRebase
      ? `<div style="margin-top:8px"><button class="btn btn-sm" id="proj-rebase">重新对齐基线到当前快照</button></div>`
      : '';
    if (drift.baseline_missing) {
      return `<div class="notice error" style="margin-bottom:12px"><b>基线快照不可用</b>：${esc((drift.details || []).map((d) => d.message).join('；'))}${rebaseHtml}</div>`;
    }
    if (drift.drifted) {
      return `<div class="notice warn" style="margin-bottom:12px">
        <b>基线漂移</b>：当前生效快照 <span class="mono">${esc(drift.active_snapshot_id || '—')}</span> 与工程基线 <span class="mono">${esc(drift.baseline_snapshot_id || '—')}</span> 不一致。工程仍按创建时记录的基线预览/导出；不会静默切换。
        <ul style="margin:6px 0 0 18px;padding:0">${(drift.details || []).map((d) => `<li>${esc(d.message)}</li>`).join('')}</ul>
        ${affectedHtml}
        ${rebaseHtml}
      </div>`;
    }
    return `<div class="notice success" style="margin-bottom:12px">未检测到基线漂移。当前生效快照 <span class="mono">${esc(drift.active_snapshot_id || '—')}</span> 与工程基线一致。</div>`;
  }

  async function renderProject(root, s) {
    AP.setHeader('工程文件', '工程文件', '');
    root.innerHTML = '<div class="empty-state">读取工程…</div>';
    let detail;
    try {
      detail = await AP.get('/api/project' + AP.query({ id: s.currentId }));
    } catch (e) {
      root.innerHTML = `<button class="back-link" id="proj-back">${AP.backLabel('← 返回工程列表')}</button><div class="notice error">${esc(e.message)}</div>`;
      const back = root.querySelector('#proj-back');
      if (back) back.addEventListener('click', async () => {
        if (!(await AP.goBack())) { s.currentId = null; s.detail = null; await AP.renderView(); }
      });
      return;
    }
    s.detail = detail;
    AP.setHeader('工程文件', detail.name, `${detail.output_pack_name} · ${detail.id}`);
    const activeLayers = (detail.layers || []).filter((l) => l.enabled && !l.reverted_at);
    const session = detail.session || {};
    const currentLayerOptions = [
      '<option value="">未选择当前编辑层</option>',
      ...activeLayers.map((l) => `<option value="${l.id}" ${session.current_layer_id === l.id ? 'selected' : ''}>层 ${l.id} · ${esc(l.name)}</option>`),
    ].join('');
    const changesByLayer = {};
    (detail.changes || []).forEach((c) => { (changesByLayer[c.layer_id] = changesByLayer[c.layer_id] || []).push(c); });
    const previewCount = detail.preview
      ? (detail.preview.db || []).length + (detail.preview.loc || []).length
        + (detail.preview.files || []).filter((item) => item.operation !== 'delete').length
      : 0;
    const canExport = !!(detail.export_plan && detail.export_plan.has_changes);
    const errorCount = detail.validation && detail.validation.counts ? (detail.validation.counts.errors || 0) : 0;
    const layersHtml = (detail.layers || []).map((l) => layerHtml(l, changesByLayer[l.id] || [], detail)).join('') || '<div class="empty-state">还没有变更层。先创建一层，再添加改动。</div>';
    root.innerHTML = `
      <button class="back-link" id="proj-back">${AP.backLabel('← 返回工程列表')}</button>
      <div class="card panel" style="margin-bottom:14px">
        <div class="section-head">
          <div>
            <h3 class="section-title">工程会话</h3>
            <div class="section-sub">${session.is_open ? '当前工程已开启；业务对象页面会自动显示「快照 + 本工程」数据。' : '当前工程未开启；开启后，业务对象的「编辑到工程」和直接编辑按钮才可用。'}</div>
          </div>
          <button class="btn ${session.is_open ? '' : 'btn-primary'}" id="proj-session-toggle">${session.is_open ? '关闭当前工程' : '开启当前工程'}</button>
        </div>
        <div class="toolbar" style="margin-top:8px">
          <label class="small muted" for="proj-current-layer">当前编辑层</label>
          <select id="proj-current-layer" class="input" style="max-width:420px" ${session.is_open && activeLayers.length ? '' : 'disabled'}>${activeLayers.length ? currentLayerOptions : '<option value="">没有启用中的变更层</option>'}</select>
          <span class="faint small">直接编辑默认写入该层；未开启工程、无可用层或基线漂移时编辑入口会禁用。</span>
        </div>
        ${session.is_open && (session.blocking_reasons || []).length ? `<div class="notice warn" style="margin-top:8px">${esc((session.blocking_reasons || []).join('；'))}</div>` : ''}
      </div>
      <div class="toolbar">
        <button class="btn btn-primary" id="proj-add-layer">新增变更层</button>
        <button class="btn" id="proj-import-pack">导入 pack</button>
        ${activeLayers.length ? '<button class="btn" id="proj-add-change-top">添加改动</button>' : '<span class="muted small">先新增变更层才能添加改动。</span>'}
        <button class="btn" id="proj-business-op">批量解锁</button>
        <button class="btn" id="proj-clone-unit">克隆兵种</button>
        <button class="btn" id="proj-unit-abilities">兵种技能</button>
        <button class="btn" id="proj-batch-turns">批量回合</button>
        <span class="spacer"></span>
        <button class="btn" id="proj-duplicate">另存 / 复制</button>
        <button class="btn btn-danger" id="proj-delete">删除工程文件</button>
      </div>
      <input type="hidden" id="proj-import-pack-target" value="">
      ${driftHtml(detail)}
      <div class="grid-cards" style="margin-bottom:14px">
        <div class="card stat"><div class="stat-label">修订</div><div class="stat-value">${esc(detail.revision)}</div><div class="stat-hint">${esc(AP.fmtDate(detail.updated_at))}</div></div>
        <div class="card stat"><div class="stat-label">变更层</div><div class="stat-value">${activeLayers.length}<span class="muted" style="font-size:13px"> / ${(detail.layers || []).length}</span></div><div class="stat-hint">启用 / 全部</div></div>
        <div class="card stat"><div class="stat-label">操作 / 字段改动</div><div class="stat-value">${AP.fmtCount((detail.operations || []).length)}<span class="muted" style="font-size:13px"> / ${AP.fmtCount((detail.changes || []).length)}</span></div><div class="stat-hint">按一次保存或业务动作分组</div></div>
        <div class="card stat"><div class="stat-label">有效改动</div><div class="stat-value">${AP.fmtCount(previewCount)}</div><div class="stat-hint">当前启用层对基线的净改动</div></div>
        <div class="card stat"><div class="stat-label">导出</div><div class="stat-value">${AP.fmtCount((detail.exports || []).length)}</div><div class="stat-hint">每次导出都记录哈希</div></div>
      </div>
      <div class="card panel" style="margin-bottom:14px">
        <div class="kv-grid">
          <div class="kv"><div class="kv-key">工程文件</div><div class="kv-val mono" style="word-break:break-all">${esc(detail.file)}</div></div>
          <div class="kv"><div class="kv-key">输出 pack</div><div class="kv-val mono">${esc(detail.output_pack_name)}</div></div>
          <div class="kv"><div class="kv-key">基线快照</div><div class="kv-val mono">${esc(detail.baseline.snapshot_id || '—')}</div></div>
          <div class="kv"><div class="kv-key">目标 / 输出类型</div><div class="kv-val small">${esc(detail.target_game || '—')} · ${esc(detail.output_pack_type || 'Mod')} / ${esc(detail.pack_format || 'PFH4')}</div></div>
          <div class="kv"><div class="kv-key">RPFM / schema</div><div class="kv-val small">${esc(detail.baseline.rpfm_version || '—')} · ${esc(detail.baseline.schema_fingerprint ? detail.baseline.schema_fingerprint.slice(0, 16) : '—')}</div></div>
        </div>
      </div>
      <h3 class="panel-title">变更层</h3>
      <div class="stack" style="margin-bottom:18px">${layersHtml}</div>
      <h3 class="panel-title">当前生效改动</h3>
      <div style="margin-bottom:18px">${previewHtml(detail)}</div>
      <h3 class="panel-title">校验</h3>
      <div style="margin-bottom:18px">${validationHtml(detail.validation)}</div>
      <h3 class="panel-title">导出 pack</h3>
      <div class="card panel" style="margin-bottom:14px">
        <div class="section-head">
          <div><div class="section-sub">导出使用「基线 + 启用的变更层」；有删行的表走 datacore 整表输出，其余表输出 fragment；loc 只导出变更 key。</div></div>
          <button class="btn btn-primary" id="proj-export" ${canExport ? '' : 'disabled'}>导出 pack</button>
        </div>
        ${errorCount ? `<div class="notice error" style="margin-bottom:10px">校验有 ${AP.fmtCount(errorCount)} 个错误。点击导出会先要求确认忽略，并在导出记录中标记。</div>` : ''}
        <div class="notice" style="margin-bottom:10px">只写入 <span class="code">workbench/data/exports/${esc(detail.id)}/</span>，绝不写游戏目录，也不覆盖已有文件；输出名为 ${esc(detail.output_pack_name)}，重名时自动加修订后缀。</div>
        <div id="proj-export-plan">${exportPlanHtml(detail.export_plan)}</div>
        <div id="proj-exports">${exportsHtml(detail)}</div>
      </div>
      <h3 class="panel-title">修订历史</h3>
      <div class="card panel">${revisionsHtml(detail)}</div>`;

    root.querySelector('#proj-back').addEventListener('click', async () => {
      if (!(await AP.goBack())) { s.currentId = null; s.detail = null; await AP.renderView(); }
    });
    const sessionToggle = root.querySelector('#proj-session-toggle');
    if (sessionToggle) sessionToggle.addEventListener('click', async () => {
      try {
        if (session.is_open) await AP.post('/api/project/session/close', { project_id: detail.id });
        else await AP.post('/api/project/session/open', { project_id: detail.id });
        await refreshAfterSessionChange();
        s.detail = null;
        await AP.renderView();
      } catch (e) {
        AP.toast(e.message, 'error');
      }
    });
    const currentLayerSelect = root.querySelector('#proj-current-layer');
    if (currentLayerSelect) currentLayerSelect.addEventListener('change', async () => {
      if (!currentLayerSelect.value) return;
      try {
        await AP.post('/api/project/session/layer', { project_id: detail.id, layer_id: Number(currentLayerSelect.value) });
        await refreshAfterSessionChange();
        s.detail = null;
        await AP.renderView();
      } catch (e) {
        AP.toast(e.message, 'error');
      }
    });
    root.querySelector('#proj-add-layer').addEventListener('click', () => openAddLayerModal(s));
    root.querySelector('#proj-import-pack').addEventListener('click', () => chooseImportPack(s));
    const topAdd = root.querySelector('#proj-add-change-top');
    if (topAdd) topAdd.addEventListener('click', () => openAddChangeModal(detail, activeLayers[0] && activeLayers[0].id, s));
    root.querySelector('#proj-business-op').addEventListener('click', () => openBatchUnlockModal(s));
    root.querySelector('#proj-clone-unit').addEventListener('click', () => openCloneUnitModal(s));
    root.querySelector('#proj-unit-abilities').addEventListener('click', () => openUnitAbilitiesModal(s));
    root.querySelector('#proj-batch-turns').addEventListener('click', () => openBatchTurnsModal(s));
    const rebaseBtn = root.querySelector('#proj-rebase');
    if (rebaseBtn) rebaseBtn.addEventListener('click', () => confirmRebase(detail, s));
    root.querySelector('#proj-delete').addEventListener('click', () => confirmDeleteProject({ id: detail.id, name: detail.name }, s));
    const duplicateBtn = root.querySelector('#proj-duplicate');
    if (duplicateBtn) duplicateBtn.addEventListener('click', () => openDuplicateProjectModal(s, {
      id: detail.id, name: detail.name, output_pack_name: detail.output_pack_name,
    }));
    const exportBtn = root.querySelector('#proj-export');
    if (exportBtn) exportBtn.addEventListener('click', () => exportProject(s));
    AP.$$('[data-verify-export]', root).forEach((btn) => btn.addEventListener('click', () => {
      verifyExportRecord(s, Number(btn.dataset.verifyExport), btn);
    }));
    AP.$$('[data-proj-remove-change]', root).forEach((btn) => btn.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      confirmRemoveProjectChange(detail, Number(btn.dataset.projRemoveChange), s);
    }));
    AP.$$('[data-proj-remove-operation]', root).forEach((btn) => btn.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      confirmRemoveProjectOperation(detail, Number(btn.dataset.projRemoveOperation), s);
    }));
    AP.$$('[data-proj-action]', root).forEach((btn) => btn.addEventListener('click', async () => {
      const action = btn.dataset.projAction;
      const layerId = Number(btn.dataset.layerId);
      try {
        if (action === 'toggle-layer') {
          btn.disabled = true;
          await AP.post('/api/project/layers/toggle', { project_id: s.currentId, layer_id: layerId, enabled: btn.dataset.enable === '1' });
          await refreshAfterSessionChange();
          await AP.renderView();
        } else if (action === 'open-change') {
          openAddChangeModal(detail, layerId, s);
        } else if (action === 'revert-layer') {
          confirmRevertLayer(detail, layerId, s);
        }
      } catch (e) {
        AP.toast(e.message, 'error');
        if (action === 'toggle-layer') btn.disabled = false;
      }
    }));
  }

  function openAddLayerModal(s) {
    const detail = s.detail || {};
    const types = detail.source_types || {};
    const opts = Object.entries(types).map(([v, label]) => `<option value="${esc(v)}">${esc(label)}</option>`).join('');
    const modal = AP.showModal({
      title: '新增变更层',
      subtitle: '同一字段被多层改动时，后层覆盖前层',
      wide: true,
      html: `<div class="form-grid">
        <div class="field"><label class="field-label">层名称</label><input id="new-layer-name" class="input" placeholder="例如：手动修正" autocomplete="off"></div>
        <div class="field"><label class="field-label">改动来源</label><select id="new-layer-source" class="input">${opts}</select></div>
        <div class="field"><label class="field-label">来源细节</label><input id="new-layer-detail" class="input" placeholder="文件、对象或 AI 任务标识" autocomplete="off"></div>
        <div class="field"><label class="field-label">操作人 / 备注</label><input id="new-layer-author" class="input" placeholder="可选" autocomplete="off"></div>
        <div class="field wide"><label class="field-label">说明</label><textarea id="new-layer-desc" class="input" placeholder="可选：这一层做了什么"></textarea></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '创建层', primary: true,
          onClick: async (close) => {
            const name = modal.body.querySelector('#new-layer-name').value.trim();
            if (!name) throw new Error('请填写层名称');
            await AP.post('/api/project/layers', {
              project_id: s.currentId, name,
              source_type: modal.body.querySelector('#new-layer-source').value,
              source_detail: modal.body.querySelector('#new-layer-detail').value.trim(),
              author: modal.body.querySelector('#new-layer-author').value.trim(),
              description: modal.body.querySelector('#new-layer-desc').value.trim(),
            });
            close();
            AP.toast('变更层已创建', 'success');
            await refreshAfterSessionChange();
            await AP.renderView();
          },
        },
      ],
    });
  }

  function chooseImportPack(s) {
    const target = document.querySelector('#proj-import-pack-target');
    if (!AP.openPathPicker || !target) {
      AP.toast('路径选择器不可用', 'error');
      return;
    }
    AP.openPathPicker('file', target.id, {
      title: '选择已有 pack',
      hint: '点击一个 .pack 文件作为导入源；只接受只包含 DB 表和 text/db/*.loc 的文件。',
      onSelect: (path) => openImportPackModal(s, path),
    });
  }

  function openImportPackModal(s, selectedPath) {
    const detail = s.detail || {};
    const modal = AP.showModal({
      title: '导入已有 pack',
      subtitle: `导入到工程：${detail.name || s.currentId}`,
      wide: true,
      html: `<div class="stack" style="gap:12px">
        <div class="field">
          <label class="field-label">pack 文件</label>
          <input id="import-pack-path" class="input mono" value="${esc(selectedPath || '')}" autocomplete="off">
          <div class="field-hint">支持 DB 表、text/db/*.loc，以及 startpos、脚本、VMD、模型、UI 等其他资源；资源文件按内部路径写入导入层；无法解析的 db/ 文件和带压缩/特殊标记 pack 的资源文件仍会拒绝。</div>
        </div>
        <div class="notice">导入后会新增一个来源为「导入已有 pack」的变更层，并设为当前编辑层；原 pack 不会被修改，现有工程层保留。fragment 按行覆盖，datacore 按整表替换，差异基于导入时工程生效数据生成；其他资源文件按内部路径写入文件改动。</div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '导入', primary: true,
          onClick: async (close) => {
            const path = modal.body.querySelector('#import-pack-path').value.trim();
            if (!path) throw new Error('请先选择 pack 文件');
            AP.toast('正在读取 pack 并生成变更层…');
            const result = await AP.post('/api/project/import-pack', { project_id: s.currentId, path });
            close();
            const st = result.stats || {};
            AP.toast(`已导入：表 ${AP.fmtCount(st.tables || 0)}，loc key ${AP.fmtCount(st.loc_keys || 0)}，资源文件 ${AP.fmtCount(st.resource_files || 0)}，改动 ${AP.fmtCount(st.changes || 0)}（新增 ${AP.fmtCount(st.insert || 0)} / 修改 ${AP.fmtCount(st.update || 0)} / 删除 ${AP.fmtCount(st.delete || 0)}）`, 'success', { ms: 7000 });
            await refreshAfterSessionChange();
            s.detail = null;
            await AP.renderView();
          },
        },
      ],
    });
  }

  function openBatchUnlockModal(s) {
    const modal = AP.showModal({
      title: '批量解锁兵种到建筑',
      subtitle: '自动新建一个来源为「业务操作」的变更层，并生成 building_units_allowed 插入改动',
      wide: true,
      html: `<div class="form-grid">
        <div class="field wide"><label class="field-label">变更层名称（可选）</label><input id="op-layer-name" class="input" placeholder="批量解锁：兵种 → 建筑等级" autocomplete="off"></div>
        <div class="field wide"><label class="field-label">兵种 key（每行或逗号分隔，必须是 main_units.unit）</label><textarea id="op-units" class="input mono" placeholder="cj_out_kite_sword_1"></textarea></div>
        <div class="field"><label class="field-label">建筑等级 key（可选）</label><textarea id="op-levels" class="input mono" placeholder="att_bld_all_agriculture_generic_1"></textarea></div>
        <div class="field"><label class="field-label">建筑链 key（可选，自动展开全部等级）</label><textarea id="op-chains" class="input mono" placeholder="att_bch_all_agriculture"></textarea>
          <div class="field-hint">建筑解锁通常要逐级累积；填建筑链会按当前工程生效数据展开该链全部等级，避免漏级。</div>
        </div>
        <div class="field"><label class="field-label">派系 key（可选）</label><input id="op-faction" class="input mono" autocomplete="off"></div>
        <div class="field"><label class="field-label">XP</label><input id="op-xp" class="input" value="0" autocomplete="off"></div>
        <div class="field"><label class="field-label">conditions（可选）</label><input id="op-conditions" class="input" autocomplete="off"></div>
        <div class="field"><label class="field-label">操作人（可选）</label><input id="op-author" class="input" placeholder="工作台业务操作" autocomplete="off"></div>
        <div class="field"><label class="checkbox-row"><input type="checkbox" id="op-enabled"> enabled 设为 true（默认 false）</label></div>
        <div class="field wide"><div class="field-hint">每个“建筑等级 × 兵种（× 派系）”生成一行 building_units_allowed，已有组合会跳过；主键 key 自动生成（从 1,000,000,000 起避免常见范围冲突）；一次最多 5000 行。</div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '执行并新建层', primary: true,
          onClick: async (close) => {
            const split = (text) => text.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
            const units = split(modal.body.querySelector('#op-units').value);
            const levels = split(modal.body.querySelector('#op-levels').value);
            const chains = split(modal.body.querySelector('#op-chains').value);
            if (!units.length) throw new Error('请填写至少一个兵种 key');
            if (!levels.length && !chains.length) throw new Error('请填写建筑等级或建筑链');
            const result = await AP.post('/api/project/business-operation', {
              project_id: s.currentId, operation: 'batch_unlock_units',
              params: {
                units, building_levels: levels, building_chains: chains,
                faction: modal.body.querySelector('#op-faction').value.trim(),
                XP: modal.body.querySelector('#op-xp').value || 0,
                conditions: modal.body.querySelector('#op-conditions').value,
                enabled: modal.body.querySelector('#op-enabled').checked,
                author: modal.body.querySelector('#op-author').value.trim(),
                layer_name: modal.body.querySelector('#op-layer-name').value.trim(),
              },
            });
            close();
            AP.toast(`批量解锁完成：插入 ${AP.fmtCount(result.inserted || 0)} 行，跳过已存在 ${AP.fmtCount(result.skipped_existing || 0)} 个组合`, 'success', { ms: 6000 });
            await AP.renderView();
          },
        },
      ],
    });
  }

  function openCloneUnitModal(s) {
    const modal = AP.showModal({
      title: '克隆兵种',
      subtitle: '从工程当前生效数据读取源兵种，新建一个来源为「业务操作」的变更层并复制核心表行',
      wide: true,
      html: `<div class="form-grid">
        <div class="field wide"><label class="field-label">源兵种 key（main_units.unit）</label><input id="clone-source" class="input mono" placeholder="cj_out_anticav_cav_1" autocomplete="off"></div>
        <div class="field"><label class="field-label">新兵种 key（建议 cj_ 前缀）</label><input id="clone-new-unit" class="input mono" placeholder="cj_out_new_unit" autocomplete="off"></div>
        <div class="field"><label class="field-label">新陆地单位 key（可选）</label><input id="clone-new-land" class="input mono" placeholder="留空则与 new_unit 相同" autocomplete="off">
          <div class="field-hint">常规兵种可以留空；需要独立陆地单位 key 时填写，建议 cj_land_ 前缀。</div>
        </div>
        <div class="field wide"><label class="field-label">新显示名（可选）</label><input id="clone-display-name" class="input" placeholder="留空则复制源兵种的显示名 loc 文本" autocomplete="off"></div>
        <div class="field"><label class="field-label">变更层名称（可选）</label><input id="clone-layer-name" class="input" placeholder="克隆兵种：源 → 新" autocomplete="off"></div>
        <div class="field"><label class="field-label">操作人（可选）</label><input id="clone-author" class="input" placeholder="工作台业务操作" autocomplete="off"></div>
        <div class="field wide"><div class="field-hint">
          会复制：main_units、land_units（新 key）、unit_variants（新兵种/新陆地单位两套 key，按需回退）、兵种技能连接、军事组、building_units_allowed（自动分配新主键）、自定义战斗权限、将军可选单位权限、专属派系权限、所需科技连接，以及两个显示名 loc key 的插入（new_unit 与 new_land 相同时合并）。
          <br>不会复制：科技升级链、叛军兵种、AI 生成器权重、custom battle 单位集合等其他关联表。新兵种 key 必须是工程当前不存在的 main_units.unit，新陆地单位 key 也不能已存在；unique_index 和 BUA key 会自动避让工程已有值。游戏内是否可用仍需实际验收。
        </div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '执行克隆并新建层', primary: true,
          onClick: async (close) => {
            const source = modal.body.querySelector('#clone-source').value.trim();
            const newUnit = modal.body.querySelector('#clone-new-unit').value.trim();
            if (!source || !newUnit) throw new Error('请填写源兵种 key 和新兵种 key');
            const result = await AP.post('/api/project/business-operation', {
              project_id: s.currentId, operation: 'clone_unit',
              params: {
                source_unit: source,
                new_unit: newUnit,
                new_land_unit: modal.body.querySelector('#clone-new-land').value.trim(),
                display_name: modal.body.querySelector('#clone-display-name').value.trim(),
                layer_name: modal.body.querySelector('#clone-layer-name').value.trim(),
                author: modal.body.querySelector('#clone-author').value.trim(),
              },
            });
            close();
            const counts = Object.entries(result.table_counts || {})
              .filter(([, n]) => n).map(([t, n]) => `${t} ${n}`).join('、');
            AP.toast(`克隆完成：插入 ${AP.fmtCount(result.inserted || 0)} 条改动（${counts || '仅 loc'}）`, 'success', { ms: 7000 });
            await AP.renderView();
          },
        },
      ],
    });
  }

  function openUnitAbilitiesModal(s) {
    const modal = AP.showModal({
      title: '批量添加/移除兵种技能',
      subtitle: '按 main_units.unit 解析到 land_unit，再写入配置表 land_units_to_unit_abilites_junctions',
      wide: true,
      html: `<div class="form-grid">
        <div class="field wide"><label class="field-label">兵种 key（每行或逗号分隔，main_units.unit）</label><textarea id="ua-units" class="input mono" placeholder="att_rom_cohors"></textarea></div>
        <div class="field wide"><label class="field-label">兵种技能 key（每行或逗号分隔，unit_abilities.key）</label><textarea id="ua-abilities" class="input mono" placeholder="frenzied_charge_inf"></textarea></div>
        <div class="field"><label class="field-label">操作</label><select id="ua-mode" class="input"><option value="add">添加技能连接</option><option value="remove">移除技能连接</option></select></div>
        <div class="field"><label class="field-label">变更层名称（可选）</label><input id="ua-layer-name" class="input" autocomplete="off"></div>
        <div class="field"><label class="field-label">操作人（可选）</label><input id="ua-author" class="input" placeholder="工作台业务操作" autocomplete="off"></div>
        <div class="field wide"><div class="field-hint">
          技能连接挂在兵种的 land_unit 上：多个兵种共用同一个 land_unit 时只写一行；移除会删除这个共享连接，因此可能同时影响共用该陆地单位的其他兵种。已有连接在添加时跳过，不存在的连接在移除时跳过。技能必须存在于当前工程生效数据的 unit_abilities.key；一次最多 5000 条连接；操作会新建一个来源为「业务操作」的变更层。
        </div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '执行并新建层', primary: true,
          onClick: async (close) => {
            const split = (text) => text.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
            const units = split(modal.body.querySelector('#ua-units').value);
            const abilities = split(modal.body.querySelector('#ua-abilities').value);
            const mode = modal.body.querySelector('#ua-mode').value;
            if (!units.length) throw new Error('请填写至少一个兵种 key');
            if (!abilities.length) throw new Error('请填写至少一个兵种技能 key');
            const result = await AP.post('/api/project/business-operation', {
              project_id: s.currentId, operation: 'batch_unit_abilities',
              params: {
                units, abilities, mode,
                layer_name: modal.body.querySelector('#ua-layer-name').value.trim(),
                author: modal.body.querySelector('#ua-author').value.trim(),
              },
            });
            close();
            AP.toast(`兵种技能${result.mode === 'remove' ? '移除' : '添加'}完成：插入 ${AP.fmtCount(result.inserted || 0)} 行，删除 ${AP.fmtCount(result.deleted || 0)} 行，跳过 ${AP.fmtCount(result.skipped || 0)} 个连接`, 'success', { ms: 7000 });
            await AP.renderView();
          },
        },
      ],
    });
  }

  function openBatchTurnsModal(s) {
    const selected = new Map();
    let currentItems = [];
    let total = 0;
    let loadSeq = 0;
    const modal = AP.showModal({
      title: '批量修改回合数',
      subtitle: '建筑等级改 building_levels.create_time，兵种改 main_units.create_time；会新建一个业务操作层',
      wide: true,
      html: `<div class="form-grid">
        <div class="field"><label class="field-label">对象类型</label>
          <select id="bt-type" class="input">
            <option value="unit">兵种（main_units.create_time）</option>
            <option value="building">建筑等级（building_levels.create_time）</option>
          </select>
        </div>
        <div class="field"><label class="field-label">目标回合数</label><input id="bt-turns" class="input" type="number" min="0" value="1" autocomplete="off"></div>
        <div class="field wide"><label class="field-label">筛选对象</label><input id="bt-q" class="input" placeholder="按名称或 key 搜索…" autocomplete="off"></div>
        <div class="field wide"><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <button type="button" class="btn btn-sm" id="bt-select-all">全选当前结果</button>
          <button type="button" class="btn btn-sm" id="bt-clear">清空已选</button>
          <span class="faint small" id="bt-selected-count">已选 0 个</span>
          <span class="faint small" id="bt-total"></span>
        </div></div>
        <div class="field wide"><div id="bt-results" class="stack" style="max-height:320px;overflow:auto"></div></div>
        <div class="field"><label class="field-label">变更层名称（可选）</label><input id="bt-layer-name" class="input" autocomplete="off"></div>
        <div class="field wide"><div class="field-hint">
          科技没有直接的“回合数”字段，当前不纳入此操作。建筑/兵种分别修改 create_time；已经是目标值的对象会跳过。操作会新建来源为「业务操作」的变更层，可单独停用或撤回。
        </div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '执行并新建层', primary: true,
          onClick: async (close) => {
            const keys = Array.from(selected.keys());
            if (!keys.length) throw new Error('请至少选择一个对象');
            const rawTurns = modal.body.querySelector('#bt-turns').value.trim();
            const turns = Number(rawTurns);
            if (!rawTurns || !Number.isInteger(turns) || turns < 0) throw new Error('目标回合数必须是非负整数');
            const result = await AP.post('/api/project/business-operation', {
              project_id: s.currentId, operation: 'batch_set_turns',
              params: {
                type: modal.body.querySelector('#bt-type').value,
                keys, turns,
                layer_name: modal.body.querySelector('#bt-layer-name').value.trim(),
              },
            });
            close();
            AP.toast(`批量回合完成：更新 ${AP.fmtCount(result.updated || 0)} 行，跳过 ${AP.fmtCount(result.skipped || 0)} 行`, 'success', { ms: 7000 });
            await AP.renderView();
          },
        },
      ],
    });
    const typeSelect = modal.body.querySelector('#bt-type');
    const search = modal.body.querySelector('#bt-q');
    const results = modal.body.querySelector('#bt-results');
    const countLabel = modal.body.querySelector('#bt-selected-count');
    const totalLabel = modal.body.querySelector('#bt-total');
    function updateSelectedCount() {
      countLabel.textContent = `已选 ${AP.fmtCount(selected.size)} 个`;
    }
    function renderResults() {
      if (!currentItems.length) {
        results.innerHTML = '<div class="faint small">没有匹配项。</div>';
        return;
      }
      results.innerHTML = (total > currentItems.length
        ? `<div class="faint small" style="margin-bottom:4px">共 ${AP.fmtCount(total)} 个，显示前 ${AP.fmtCount(currentItems.length)} 个；继续输入可缩小范围</div>`
        : `<div class="faint small" style="margin-bottom:4px">共 ${AP.fmtCount(total)} 个</div>`) + currentItems.map((item) => `<label class="relation-card" style="display:flex;gap:8px;align-items:center;margin-top:4px;cursor:pointer">
          <input type="checkbox" data-bt-key="${esc(item.key)}" ${selected.has(item.key) ? 'checked' : ''}>
          <span style="flex:1">${esc(item.display || item.key)} <span class="faint mono">${esc(item.key)}</span></span>
          <span class="faint small">当前 ${esc(AP.fmtVal(item.current_turns))} 回合</span>
        </label>`).join('');
    }
    async function load() {
      const seq = ++loadSeq;
      results.innerHTML = '<div class="faint small">读取中…</div>';
      try {
        const data = await AP.get('/api/project/turn-options' + AP.query({
          project_id: s.currentId, type: typeSelect.value, q: search.value.trim(), limit: 200,
        }));
        if (seq !== loadSeq) return;
        currentItems = data.items || [];
        total = data.total || currentItems.length;
        totalLabel.textContent = `当前结果 ${AP.fmtCount(total)} 个`;
        renderResults();
      } catch (e) {
        if (seq !== loadSeq) return;
        results.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      }
    }
    typeSelect.addEventListener('change', () => { selected.clear(); updateSelectedCount(); load(); });
    search.addEventListener('input', AP.debounce(load, 250));
    results.addEventListener('change', (ev) => {
      const box = ev.target.closest && ev.target.closest('[data-bt-key]');
      if (!box) return;
      if (box.checked) selected.set(box.dataset.btKey, true);
      else selected.delete(box.dataset.btKey);
      updateSelectedCount();
    });
    modal.body.querySelector('#bt-select-all').addEventListener('click', () => {
      currentItems.forEach((item) => selected.set(item.key, true));
      updateSelectedCount();
      renderResults();
    });
    modal.body.querySelector('#bt-clear').addEventListener('click', () => {
      selected.clear();
      updateSelectedCount();
      renderResults();
    });
    updateSelectedCount();
    load();
  }

  function confirmRevertLayer(detail, layerId, s) {
    const layer = (detail.layers || []).find((l) => l.id === layerId);
    AP.showModal({
      title: '撤回整个变更层？',
      subtitle: layer ? layer.name : `层 ${layerId}`,
      html: '<div class="notice warn">撤回后这一层不再参与预览和导出，层里的改动记录仍保留在工程文件中，但这一层不能再重新启用。此操作会记录到修订历史。</div>',
      actions: [
        { label: '取消' },
        {
          label: '撤回层', danger: true,
          onClick: async (close) => {
            await AP.post('/api/project/layers/revert', { project_id: s.currentId, layer_id: layerId });
            close();
            AP.toast('变更层已撤回', 'success');
            await refreshAfterSessionChange();
            await AP.renderView();
          },
        },
      ],
    });
  }

  function confirmRemoveProjectChange(detail, changeId, s) {
    const change = (detail.changes || []).find((item) => Number(item.id) === Number(changeId));
    if (!change) {
      AP.toast('找不到这条改动，可能已经被刷新', 'error');
      return;
    }
    const oldVal = parseJson(change.old_value_json, null);
    const newVal = parseJson(change.new_value_json, null);
    const target = change.kind === 'loc'
      ? `loc ${change.row_key}`
      : `${change.table_name} / ${change.row_key}${change.column_name && change.column_name !== '*' ? ' / ' + change.column_name : ''}`;
    const operation = (detail.operations || []).find((op) => Number(op.id) === Number(change.operation_id));
    AP.showModal({
      title: '移除这条改动？',
      subtitle: `改动 #${change.id} · ${target}`,
      html: `<div class="notice warn">只会从工程里删除这条改动记录，不会修改游戏文件。${operation ? `它属于操作「${esc(operation.name || operation.kind || '')}」（#${operation.id}）；如果这是该操作最后一条改动，操作记录也会一并移除。` : ''}移除后预览和导出会按新状态重新计算。</div>
        <div class="small" style="margin-top:8px"><div>原值：<span class="mono">${esc(shortText(oldVal, 120))}</span></div><div>新值：<span class="mono">${esc(shortText(newVal, 120))}</span></div></div>`,
      actions: [
        { label: '取消' },
        {
          label: '移除', danger: true,
          onClick: async (close) => {
            const result = await AP.post('/api/project/changes/remove', {
              project_id: s.currentId, change_id: change.id,
            });
            close();
            AP.toast(result.removed_operation ? '改动已移除，空操作也已移除' : '改动已移除', 'success');
            await refreshAfterSessionChange();
            s.detail = null;
            await AP.renderView();
          },
        },
      ],
    });
  }

  function confirmRemoveProjectOperation(detail, operationId, s) {
    const op = (detail.operations || []).find((item) => Number(item.id) === Number(operationId));
    if (!op) {
      AP.toast('找不到这个操作，可能已经被刷新', 'error');
      return;
    }
    AP.showModal({
      title: '移除整个操作？',
      subtitle: `操作 #${op.id} · ${op.name || op.kind || '未命名操作'}`,
      html: `<div class="notice warn">只会从工程里删除这个操作及其 ${AP.fmtCount(op.change_count || 0)} 条字段改动${op.file_count ? '、' + AP.fmtCount(op.file_count) + ' 个文件改动' : ''}，不会修改游戏文件。移除后预览和导出会按新状态重新计算；操作中的改动记录不会保留。</div>`,
      actions: [
        { label: '取消' },
        {
          label: '移除操作', danger: true,
          onClick: async (close) => {
            await AP.post('/api/project/operations/remove', {
              project_id: s.currentId, operation_id: op.id,
            });
            close();
            AP.toast('操作已移除', 'success');
            await refreshAfterSessionChange();
            s.detail = null;
            await AP.renderView();
          },
        },
      ],
    });
  }

  function openAddChangeModal(detail, defaultLayerId, s) {
    const layers = (detail.layers || []).filter((l) => l.enabled && !l.reverted_at);
    if (!layers.length) {
      AP.toast('没有启用中的变更层，请先创建或启用一层', 'error');
      return;
    }
    const opts = layers.map((l) => `<option value="${l.id}" ${l.id === defaultLayerId ? 'selected' : ''}>层 ${l.id} · ${esc(l.name)}</option>`).join('');
    const opOpts = [
      ['db_update', '修改数据表字段'], ['db_delete', '删除数据表行'],
      ['db_insert', '新增数据表行（完整 JSON）'], ['loc_update', '修改本地化文本'],
      ['loc_insert', '新增本地化 key'],
    ].map(([v, label]) => `<option value="${v}">${label}</option>`).join('');
    const modal = AP.showModal({
      title: '添加改动',
      subtitle: '改动会写入你选择的变更层，并保留原值及其来源',
      wide: true,
      html: `<div class="form-grid">
        <div class="field"><label class="field-label">变更层</label><select id="chg-layer" class="input">${opts}</select></div>
        <div class="field"><label class="field-label">操作</label><select id="chg-op" class="input">${opOpts}</select></div>
        <div class="field wide" data-op-group="db_update db_delete db_insert"><label class="field-label">表（逻辑表名，例如 cultures）</label><input id="chg-table" class="input mono" placeholder="main_units" autocomplete="off"></div>
        <div class="field" data-op-group="db_update db_delete"><label class="field-label">行键 row_key</label><input id="chg-row" class="input mono" autocomplete="off"></div>
        <div class="field" data-op-group="db_update"><label class="field-label">列名</label><input id="chg-column" class="input mono" autocomplete="off"></div>
        <div class="field" data-op-group="db_update"><label class="field-label">新值</label><input id="chg-new-value" class="input" placeholder="空字符串可清空文本" autocomplete="off"></div>
        <div class="field wide" data-op-group="db_insert"><label class="field-label">完整行 JSON（必须包含表的所有列）</label><textarea id="chg-values" class="input mono" placeholder='{"key":"...","column":"..."}'></textarea><div class="field-hint">新增行必须提供完整列；键名使用逻辑列名。</div></div>
        <div class="field" data-op-group="loc_update loc_insert"><label class="field-label">loc key</label><input id="chg-loc-key" class="input mono" autocomplete="off"></div>
        <div class="field wide" data-op-group="loc_update loc_insert"><label class="field-label">本地化文本</label><textarea id="chg-loc-text" class="input" placeholder="新的文本"></textarea></div>
      </div>
      <div class="notice" style="margin-top:12px">一次只添加一条原子改动。列名必须是 RPFM schema 中的列；暂不支持直接修改主键列。</div>`,
      actions: [
        { label: '取消' },
        {
          label: '添加改动', primary: true,
          onClick: async (close) => {
            const layerId = Number(modal.body.querySelector('#chg-layer').value);
            const op = modal.body.querySelector('#chg-op').value;
            let change;
            if (op.startsWith('db_')) {
              const table = modal.body.querySelector('#chg-table').value.trim();
              if (!table) throw new Error('请填写表名');
              if (op === 'db_update') {
                const rowKey = modal.body.querySelector('#chg-row').value.trim();
                const column = modal.body.querySelector('#chg-column').value.trim();
                if (!rowKey || !column) throw new Error('请填写 row_key 和列名');
                change = { kind: 'db', operation: 'update', table_name: table, row_key: rowKey, column, new_value: modal.body.querySelector('#chg-new-value').value };
              } else if (op === 'db_delete') {
                const rowKey = modal.body.querySelector('#chg-row').value.trim();
                if (!rowKey) throw new Error('请填写 row_key');
                change = { kind: 'db', operation: 'delete', table_name: table, row_key: rowKey };
              } else {
                let values;
                try { values = JSON.parse(modal.body.querySelector('#chg-values').value); } catch (_) { throw new Error('新增行的 JSON 无法解析'); }
                if (!values || typeof values !== 'object' || Array.isArray(values)) throw new Error('新增行的 values 必须是 JSON 对象');
                change = { kind: 'db', operation: 'insert', table_name: table, values };
              }
            } else {
              const key = modal.body.querySelector('#chg-loc-key').value.trim();
              const text = modal.body.querySelector('#chg-loc-text').value;
              if (!key) throw new Error('请填写 loc key');
              change = { kind: 'loc', operation: op === 'loc_update' ? 'update' : 'insert', key, new_text: text };
            }
            await AP.post('/api/project/changes', { project_id: s.currentId, layer_id: layerId, changes: [change] });
            close();
            AP.toast('改动已添加', 'success');
            await AP.renderView();
          },
        },
      ],
    });
    const opSelect = modal.body.querySelector('#chg-op');
    const sync = () => {
      const op = opSelect.value;
      AP.$$('[data-op-group]', modal.body).forEach((el) => {
        el.classList.toggle('hidden', !el.dataset.opGroup.split(' ').includes(op));
      });
    };
    opSelect.addEventListener('change', sync);
    sync();
  }

  async function exportProject(s) {
    const validation = s.detail && s.detail.validation;
    const errors = validation && validation.counts ? (validation.counts.errors || 0) : 0;
    if (errors > 0) {
      const items = validation.errors || [];
      AP.showModal({
        title: '校验有错误，仍要导出？',
        subtitle: `${AP.fmtCount(errors)} 个错误`,
        html: `<div class="notice warn">导出会忽略校验错误并继续写入 pack；错误将在导出记录的校验结果中标记。
          <ul style="margin:6px 0 0 18px;padding:0">${items.slice(0, 8).map((it) => `<li>${esc(it.message || it.code || '')}</li>`).join('')}${errors > 8 ? `<li>… 其余 ${AP.fmtCount(errors - 8)} 个错误</li>` : ''}</ul>
        </div>`,
        actions: [
          { label: '取消' },
          {
            label: '忽略错误并导出', danger: true,
            onClick: async (close) => {
              close();
              await exportNow(s, true);
            },
          },
        ],
      });
      return;
    }
    await exportNow(s, false);
  }

  async function exportNow(s, ignoreErrors) {
    const btn = AP.$('#proj-export');
    if (btn) { btn.disabled = true; btn.textContent = '导出中…'; }
    try {
      const result = await AP.post('/api/project/export', { project_id: s.currentId, ignore_errors: !!ignoreErrors });
      AP.toast('已导出：' + result.pack_path, 'success', { ms: 6500 });
      await AP.renderView();
    } catch (e) {
      AP.toast(e.message, 'error');
      if (btn) { btn.disabled = false; btn.textContent = '导出 pack'; }
    }
  }
})();
