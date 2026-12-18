(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  function relationLine(r) {
    if (r.kind === 'loc') {
      return `<span class="code">${esc(r.from_table)}</span><span class="arrow"> → </span><span class="code">loc: ${esc((r.to_columns || []).join(', '))}</span>`;
    }
    return `<span class="code">${esc(r.from_table)}.${esc((r.from_columns || []).join(' + '))}</span><span class="arrow"> → </span><span class="code">${esc(r.to_table)}.${esc((r.to_columns || []).join(' + '))}</span>`;
  }

  const KIND_LABEL = { schema: 'schema 显式', implicit: '隐式关系', loc: 'loc 命名约定' };
  const KIND_OPTIONS = ['schema', 'implicit', 'loc'];
  const REL_STATUS_OPTIONS = ['todo', 'ai_draft', 'verified'];

  // ---------- 表关系 ----------

  V.relations = async (root) => {
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('表关系', '表关系', '');
      root.innerHTML = AP.dataViews.noSnapshotHtml();
      return;
    }
    AP.setHeader('表关系', '表关系', '关系来自 RPFM schema 的显式引用，加上人工登记的隐式关系和 loc 命名约定。');
    const st = S.relations;
    root.innerHTML = `
      <div class="toolbar">
        <input id="rel-table" class="input" placeholder="按表名筛选，例如 main_units" autocomplete="off">
        <input id="rel-q" class="input" placeholder="搜索表、列、角色、loc key…" autocomplete="off">
        <select id="rel-kind" class="input" style="max-width:170px">
          <option value="">全部类型</option>
          ${KIND_OPTIONS.map((k) => `<option value="${k}">${esc(KIND_LABEL[k])}</option>`).join('')}
        </select>
        <span class="spacer"></span>
        <button class="btn" id="rel-clear">清除筛选</button>
        <button class="btn btn-primary" id="rel-add">添加隐式关系</button>
      </div>
      <div class="toolbar" style="margin-top:-4px"><span class="spacer"></span><span id="rel-summary" class="muted small"></span></div>
      <div id="rel-holder"></div>`;
    const tableInput = root.querySelector('#rel-table');
    const qInput = root.querySelector('#rel-q');
    const kindSelect = root.querySelector('#rel-kind');
    tableInput.value = st.table || '';
    qInput.value = st.q || '';
    kindSelect.value = st.kind || '';
    tableInput.addEventListener('input', AP.debounce(() => {
      S.relations.table = tableInput.value.trim();
      loadRelations(root, true);
    }, 250));
    qInput.addEventListener('input', AP.debounce(() => {
      S.relations.q = qInput.value.trim();
      loadRelations(root, true);
    }, 250));
    kindSelect.addEventListener('change', () => {
      S.relations.kind = kindSelect.value;
      loadRelations(root, true);
    });
    AP.bindRootEvent(root, 'click', 'relations', (ev) => {
      const add = ev.target.closest('#rel-add');
      if (add) { openImplicitRelationModal(root); return; }
      const clear = ev.target.closest('#rel-clear');
      if (clear) {
        S.relations.table = ''; S.relations.q = ''; S.relations.kind = '';
        V.relations(root);
        return;
      }
      const edit = ev.target.closest('[data-rel-edit]');
      if (edit) {
        const rel = S.relations.items.find((x) => x.id === edit.dataset.relEdit);
        if (rel) openRelationAnnotateModal(rel, root);
        return;
      }
      const del = ev.target.closest('[data-rel-delete]');
      if (del) { deleteImplicitRelation(del.dataset.relDelete, root); return; }
      const more = ev.target.closest('#rel-load-more');
      if (more) loadRelations(root, false);
    });
    await loadRelations(root, true);
  };

  async function loadRelations(root, reset) {
    const st = S.relations;
    if (st.loading) return;
    st.loading = true;
    if (reset) { st.offset = 0; st.items = []; }
    const holder = root.querySelector('#rel-holder');
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载中…</div>';
    try {
      const data = await AP.get('/api/relations' + AP.query({
        table: st.table, q: st.q, kind: st.kind, limit: 100, offset: st.offset,
      }));
      st.total = data.total;
      st.coverage = data.coverage || null;
      st.items = st.items.concat(data.items);
      st.offset = st.items.length;
      renderRelations(root);
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      st.loading = false;
    }
  }

  function renderRelations(root) {
    const st = S.relations;
    const holder = root.querySelector('#rel-holder');
    const summary = root.querySelector('#rel-summary');
    if (summary) {
      const cov = st.coverage;
      const covText = cov
        ? ` · 角色已标注 ${AP.fmtCount(cov.role_documented || 0)}/${AP.fmtCount(cov.total || 0)} · 必填性已标注 ${AP.fmtCount(cov.required_marked || 0)}/${AP.fmtCount(cov.total || 0)} · 目标待确认 ${AP.fmtCount(cov.target_unconfirmed || 0)} · 目标列缺失 ${AP.fmtCount(cov.target_missing || 0)} · loc 约定 ${AP.fmtCount(cov.loc_patterns || 0)}`
        : '';
      summary.textContent = `${AP.fmtCount(st.total)} 条关系${covText}`;
    }
    if (!holder) return;
    const html = st.items.map((r) => {
      const actions = [];
      if (r.kind === 'schema') actions.push(`<button class="btn btn-sm" data-rel-edit="${esc(r.id)}">编辑标注</button>`);
      if (r.kind === 'implicit') actions.push(`<button class="btn btn-sm btn-danger" data-rel-delete="${esc(r.id)}">删除</button>`);
      return `<div class="card relation-card">
        <div class="relation-head">
          <div class="relation-line">${relationLine(r)}</div>
          <div class="source-line">${actions.join('')}</div>
        </div>
        <div class="relation-role">${esc(r.role_zh || r.role_en || '尚未填写业务角色')}${r.role_zh && r.role_en ? ` <span class="faint">/ ${esc(r.role_en)}</span>` : ''}</div>
        <div class="relation-meta">
          <span class="tag ${r.kind === 'schema' ? 'schema' : ''}">${esc(KIND_LABEL[r.kind] || r.kind)}</span>
          ${AP.docBadge(r.status)}
          ${r.kind === 'schema' && r.target_state === 'missing' ? `<span class="tag error" title="${esc(r.target_issue || '')}">目标列不存在</span>` : ''}
          ${r.kind === 'schema' && r.target_state === 'unconfirmed' ? `<span class="tag warning" title="${esc(r.target_issue || '')}">目标待确认</span>` : ''}
          ${r.cardinality ? `<span class="tag">${esc(r.cardinality)}</span>` : ''}
          ${typeof r.required === 'boolean' ? `<span class="tag">${r.required ? '必填' : '可选'}</span>` : ''}
          <span class="faint small mono">${esc(r.id)}</span>
        </div>
        ${r.notes ? `<div class="small muted">${esc(r.notes)}</div>` : ''}
      </div>`;
    }).join('');
    holder.innerHTML = `${html || '<div class="notice">没有匹配的关系。</div>'}
      ${st.items.length < st.total ? '<div style="margin-top:12px"><button class="btn" id="rel-load-more">加载更多</button></div>' : ''}`;
  }

  function openRelationAnnotateModal(rel, root) {
    const status = rel.status === 'official' || !rel.status ? 'todo' : rel.status;
    AP.showModal({
      title: '编辑关系标注',
      subtitle: rel.id,
      wide: true,
      html: `<div class="form-grid">
        <div class="field"><label class="field-label">业务角色（中文）</label><input id="rel-role-zh" class="input" value="${esc(rel.role_zh || '')}" autocomplete="off"></div>
        <div class="field"><label class="field-label">业务角色（英文）</label><input id="rel-role-en" class="input" value="${esc(rel.role_en || '')}" autocomplete="off"></div>
        <div class="field"><label class="field-label">基数（如 1:1 / 1:N / N:1 / M:N）</label><input id="rel-cardinality" class="input" value="${esc(rel.cardinality || '')}" autocomplete="off"></div>
        <div class="field"><label class="field-label">核对状态</label><select id="rel-status" class="input">${REL_STATUS_OPTIONS.map((s) => `<option value="${s}" ${s === status ? 'selected' : ''}>${esc(AP.DOC_LABEL[s])}</option>`).join('')}</select></div>
        <div class="field"><label class="checkbox-row"><input type="checkbox" id="rel-required" ${rel.required === true ? 'checked' : ''}> 必填关联（不勾选表示可选）</label></div>
        <div class="field" style="grid-column:1/-1"><label class="field-label">备注 / 依据</label><textarea id="rel-notes" class="input">${esc(rel.notes || '')}</textarea></div>
      </div>`,
      actions: [
        { label: '取消' },
        { label: '保存标注', primary: true, onClick: async () => {
          const body = {
            id: rel.id,
            role_zh: document.getElementById('rel-role-zh').value,
            role_en: document.getElementById('rel-role-en').value,
            cardinality: document.getElementById('rel-cardinality').value,
            status: document.getElementById('rel-status').value,
            notes: document.getElementById('rel-notes').value,
            required: document.getElementById('rel-required').checked,
          };
          await AP.post('/api/relations/annotate', body);
          AP.toast('关系标注已保存', 'success');
          await loadRelations(root, true);
        } },
      ],
    });
  }

  function openImplicitRelationModal(root) {
    AP.showModal({
      title: '添加隐式关系',
      subtitle: 'schema 无法表达的关联在此人工登记；核对前状态保持「待补充」。',
      wide: true,
      html: `<div class="form-grid">
        <div class="field"><label class="field-label">来源表</label><input id="imp-from-table" class="input" placeholder="main_units" autocomplete="off"></div>
        <div class="field"><label class="field-label">来源列（逗号分隔）</label><input id="imp-from-cols" class="input" placeholder="land_unit" autocomplete="off"></div>
        <div class="field"><label class="field-label">目标表</label><input id="imp-to-table" class="input" placeholder="land_units" autocomplete="off"></div>
        <div class="field"><label class="field-label">目标列（逗号分隔）</label><input id="imp-to-cols" class="input" placeholder="key" autocomplete="off"></div>
        <div class="field"><label class="field-label">基数</label><input id="imp-cardinality" class="input" placeholder="N:1" autocomplete="off"></div>
        <div class="field"><label class="field-label">状态</label><select id="imp-status" class="input">${REL_STATUS_OPTIONS.map((s) => `<option value="${s}">${esc(AP.DOC_LABEL[s])}</option>`).join('')}</select></div>
        <div class="field"><label class="checkbox-row"><input type="checkbox" id="imp-required"> 必填关联（不勾选表示可选）</label></div>
        <div class="field"><label class="field-label">业务角色（中文）</label><input id="imp-role-zh" class="input" autocomplete="off"></div>
        <div class="field"><label class="field-label">业务角色（英文）</label><input id="imp-role-en" class="input" autocomplete="off"></div>
        <div class="field" style="grid-column:1/-1"><label class="field-label">备注 / 依据</label><textarea id="imp-notes" class="input"></textarea></div>
      </div>`,
      actions: [
        { label: '取消' },
        { label: '添加', primary: true, onClick: async () => {
          const fromTable = document.getElementById('imp-from-table').value.trim();
          const toTable = document.getElementById('imp-to-table').value.trim();
          if (!fromTable || !toTable) throw new Error('来源表和目标表都要填写');
          await AP.post('/api/relations/implicit', {
            from_table: fromTable,
            from_columns: document.getElementById('imp-from-cols').value,
            to_table: toTable,
            to_columns: document.getElementById('imp-to-cols').value,
            cardinality: document.getElementById('imp-cardinality').value.trim() || 'N:1',
            status: document.getElementById('imp-status').value,
            role_zh: document.getElementById('imp-role-zh').value,
            role_en: document.getElementById('imp-role-en').value,
            notes: document.getElementById('imp-notes').value,
            required: document.getElementById('imp-required').checked,
          });
          AP.toast('隐式关系已添加', 'success');
          await loadRelations(root, true);
        } },
      ],
    });
  }

  async function deleteImplicitRelation(id, root) {
    if (!window.confirm('删除这条隐式关系？')) return;
    try {
      await AP.post('/api/relations/implicit/delete', { id });
      AP.toast('隐式关系已删除', 'success');
      await loadRelations(root, true);
    } catch (e) {
      AP.toast(e.message, 'error');
    }
  }

  // ---------- 快照与图层 ----------

  V.snapshots = async (root) => {
    AP.setHeader('快照与图层', '快照与图层', '快照是不可变的数据基线；工程会引用它。新的导入会生成新快照。');
    let snaps, layers;
    try {
      [snaps, layers] = await Promise.all([AP.get('/api/snapshots'), AP.get('/api/layers')]);
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      return;
    }
    S.snapshots = { items: snaps.items || [], active: snaps.active || null, layers: layers.items || [] };
    if (!S.snapshots.items.length) {
      root.innerHTML = `<div class="card panel">
        <div class="empty-state">
          <div class="empty-glyph">◈</div>
          <div class="empty-title">还没有快照</div>
          <div class="empty-text">导入一次游戏数据后，这里会显示官方包、启用 mod 的加载顺序和每个包的数据来源。</div>
          <div class="toolbar" style="justify-content:center;margin-top:16px">
            <button class="btn btn-primary" data-action="import">导入游戏数据快照</button>
            <button class="btn" data-nav="settings">打开设置</button>
          </div>
        </div>
      </div>`;
      return;
    }
    const active = S.snapshots.active;
    const cards = S.snapshots.items.map((s) => `<div class="card snapshot-card ${s.id === active ? 'active' : ''}">
      <div class="snapshot-id"><span>${esc(s.id)}</span>${s.id === active ? '<span class="tag schema">当前生效</span>' : ''}</div>
      <div class="snapshot-meta">
        <span>${esc(AP.fmtDate(s.created_at))}</span>
        <span>${AP.fmtCount(s.tables)} 张表</span>
        <span>${AP.fmtCount(s.rows)} 行</span>
        <span>${AP.fmtCount(s.loc_keys)} loc</span>
        <span>${esc(AP.fmtBytes(s.size_bytes))}</span>
      </div>
      <div class="snapshot-meta"><span>RPFM ${esc(s.rpfm_version || '-')}</span><span class="mono">schema ${esc((s.schema_fingerprint || '').slice(0, 12))}</span>${(s.warnings || []).length ? `<span class="danger">${s.warnings.length} 条提示</span>` : ''}</div>
      <div class="snapshot-actions">
        ${s.id === active ? '' : `<button class="btn btn-sm" data-snapshot-action="activate" data-snapshot-id="${esc(s.id)}">设为当前</button>`}
        ${s.id === active ? '' : `<button class="btn btn-sm btn-danger" data-snapshot-action="delete" data-snapshot-id="${esc(s.id)}">删除</button>`}
      </div>
    </div>`).join('');
    const layerRows = S.snapshots.layers.map((l) => `<tr>
      <td class="num">${esc(l.id)}</td>
      <td title="${esc(l.path || '')}">${AP.packBadge(l.name, l.kind)}<div class="faint small mono">${esc(l.layer_group || '')} · ${esc(l.kind || '')}</div></td>
      <td class="num">${AP.fmtCount(l.db_file_count)}</td>
      <td class="num">${AP.fmtCount(l.loc_file_count)}</td>
      <td class="num">${AP.fmtCount(l.imported_rows)}</td>
      <td class="num">${AP.fmtCount(l.imported_loc_rows)}</td>
      <td>${l.resource_only ? '<span class="tag">纯资源</span>' : '<span class="tag schema">数据</span>'}${l.status && l.status !== 'ok' ? `<span class="tag modified">${esc(l.status)}</span>` : ''}${l.error ? `<div class="danger small">${esc(l.error)}</div>` : ''}</td>
      <td class="mono small" title="${esc(l.sha256 || '')}">${esc((l.sha256 || '').slice(0, 12) || '-')}</td>
    </tr>`).join('');
    root.innerHTML = `
      <div class="toolbar">
        <span class="muted small">共 ${S.snapshots.items.length} 个快照。只有工具自己启动的 RPFM 服务可以在设置页直接停止。</span>
        <span class="spacer"></span>
        <button class="btn" data-action="manage-mods">管理 Mod 清单</button>
        <button class="btn btn-primary" data-action="import">导入新快照</button>
      </div>
      <div class="snapshot-grid">${cards}</div>
      <div class="card panel" style="margin-top:18px">
        <div class="section-head">
          <div><h3 class="section-title">当前生效快照的图层</h3><div class="section-sub">官方包按白名单顺序加载，随后按工作区 Mod 加载清单顺序叠加。纯资源包只登记，不读取内容。</div></div>
          ${layers.snapshot ? `<span class="tag mono">${esc(layers.snapshot)}</span>` : ''}
        </div>
        <div class="table-wrap"><table class="sys-table">
          <thead><tr><th>#</th><th>Pack</th><th class="num">DB 文件</th><th class="num">Loc 文件</th><th class="num">贡献行</th><th class="num">loc 行</th><th>状态</th><th>SHA256</th></tr></thead>
          <tbody>${layerRows || '<tr><td colspan="8" class="muted">没有图层。</td></tr>'}</tbody>
        </table></div>
      </div>`;
    AP.bindRootEvent(root, 'click', 'snapshots', async (ev) => {
      const btn = ev.target.closest('[data-snapshot-action]');
      if (!btn) return;
      const id = btn.dataset.snapshotId;
      const action = btn.dataset.snapshotAction;
      try {
        if (action === 'activate') {
          await AP.post('/api/snapshots/activate', { id });
          AP.toast('已切换当前快照', 'success');
        } else if (action === 'delete') {
          if (!window.confirm(`删除快照 ${id}？删除后无法恢复。`)) return;
          await AP.del('/api/snapshots/' + AP.enc(id));
          AP.toast('快照已删除', 'success');
        }
        await AP.refreshOverview();
        await V.snapshots(root);
      } catch (e) {
        AP.toast(e.message, 'error');
      }
    });
  };

  // ---------- 设置 ----------

  function rpfmCardHtml(st) {
    if (!st) return '<div class="empty-state">正在读取 RPFM 状态…</div>';
    const cls = AP.rpfmClass(st);
    const owner = st.ownership === 'external' ? '外部启动（如 RPFM UI）' : st.ownership === 'tool' ? '由本工作台启动' : '-';
    return `
      <div class="section-head">
        <div><h3 class="section-title">RPFM 服务</h3><div class="section-sub">用于读取 pack、schema 和后续导出。只有导入/导出时才需要它。</div></div>
        <span class="status-pill ${cls}"><span class="pill-dot"></span>${esc(AP.rpfmLabel(st).replace(/^RPFM：/, ''))}</span>
      </div>
      <div class="kv-grid" style="grid-template-columns:1fr">
        <div class="kv"><div class="kv-key">状态</div><div class="kv-val">${esc(st.state || 'unknown')}</div></div>
        <div class="kv"><div class="kv-key">版本 / PID</div><div class="kv-val">${esc(st.version || '-')} / ${esc(st.pid || '-')}</div></div>
        <div class="kv"><div class="kv-key">启动来源</div><div class="kv-val">${esc(owner)}</div></div>
        <div class="kv"><div class="kv-key">端口</div><div class="kv-val mono">${esc(st.port ?? '-')}</div></div>
        <div class="kv"><div class="kv-key">服务程序</div><div class="kv-val mono" style="word-break:break-all">${esc(st.exe || '-')}</div></div>
        <div class="kv"><div class="kv-key">日志</div><div class="kv-val mono" style="word-break:break-all">${esc(st.log_path || '-')}</div></div>
      </div>
      ${st.error ? `<div class="notice error" style="margin-top:10px">${esc(st.error)}</div>` : ''}
      ${st.log_tail ? `<pre class="code-block" style="margin-top:10px">${esc(st.log_tail)}</pre>` : ''}
      <div class="toolbar" style="margin-top:12px;margin-bottom:0">
        <button class="btn btn-primary" data-settings-action="rpfm-start" ${st.running || !st.exe_exists ? 'disabled' : ''}>启动服务</button>
        <button class="btn btn-danger" data-settings-action="rpfm-stop" ${st.running ? '' : 'disabled'}>停止服务</button>
        <button class="btn btn-ghost" data-settings-action="rpfm-refresh">刷新状态</button>
      </div>`;
  }

  function settingsHtml() {
    const cfg = S.config || {};
    return `
      <div class="two-col">
        <div class="card panel">
          <div class="section-head">
            <div><h3 class="section-title">路径设置</h3><div class="section-sub">游戏目录、RPFM 和 UI 工具路径保存在本机工作区 config.local.json；导出文件固定写入工作区 data/exports。</div></div>
          </div>
          <div class="form-grid">
            <div class="field" style="grid-column:1/-1">
              <label class="field-label">游戏根目录</label>
              <div class="form-row">
                <input id="cfg-game-root" class="input mono" value="${esc(cfg.game_root || '')}" autocomplete="off">
                <button class="btn" data-settings-action="pick-dir" data-target="cfg-game-root">选择…</button>
              </div>
              <div class="field-hint">包含 data/data.pack 的游戏根目录。</div>
            </div>
            <div class="field" style="grid-column:1/-1">
              <label class="field-label">RPFM 服务程序（rpfm_server.exe）</label>
              <div class="form-row">
                <input id="cfg-rpfm-exe" class="input mono" value="${esc(cfg.rpfm_server_exe || '')}" autocomplete="off">
                <button class="btn" data-settings-action="pick-file" data-target="cfg-rpfm-exe">选择…</button>
              </div>
              <div class="field-hint">当前配置：${esc(cfg.config_path || '')}</div>
            </div>
            <div class="field" style="grid-column:1/-1">
              <label class="field-label">Java 可执行文件（UI 布局编辑可选）</label>
              <div class="form-row">
                <input id="cfg-java-exe" class="input mono" value="${esc(cfg.java_exe || '')}" placeholder="例如 D:/tools/jdk-21/bin/java.exe" autocomplete="off">
                <button class="btn" data-settings-action="pick-file" data-target="cfg-java-exe">选择…</button>
              </div>
              <div class="field-hint">twuiplug 的 .ui ↔ XML 转换需要 JDK/Java。未配置时，UI 布局编辑会提示需要工具；贴图、模型和其它资源仍可正常修改。</div>
            </div>
            <div class="field" style="grid-column:1/-1">
              <label class="field-label">twuiplug 目录</label>
              <div class="form-row">
                <input id="cfg-twuiplug-dir" class="input mono" value="${esc(cfg.twuiplug_dir || '')}" autocomplete="off">
                <button class="btn" data-settings-action="pick-dir" data-target="cfg-twuiplug-dir">选择…</button>
              </div>
              <div class="field-hint">默认使用工作区 tools/twuiplug；需要 lib/jruby-complete-*.jar、work/etwng/ui 和 work/xml2ui_driver.rb。</div>
            </div>
            <div class="field" style="grid-column:1/-1">
              <label class="field-label">Blender 可执行文件（单位卡高质量渲染可选）</label>
              <div class="form-row">
                <input id="cfg-blender-path" class="input mono" value="${esc(cfg.blender_path || '')}" placeholder="例如 D:/work/.../data/tools/blender-4.5.15-windows-x64/blender.exe" autocomplete="off">
                <button class="btn" data-settings-action="pick-file" data-target="cfg-blender-path">选择…</button>
              </div>
              <div class="field-hint">用于 Blender headless 单位卡渲染；未配置或不可用时仍可交互预览和 Three.js 快速拍照。当前检测：${esc(cfg.blender_effective_path || '未找到')}${cfg.blender_available ? '（可用）' : '（不可用）'}。</div>
            </div>
            <div class="field" style="grid-column:1/-1">
              <label class="field-label">导出文件夹</label>
              <div class="form-row">
                <input id="cfg-export-dir" class="input mono" value="${esc(cfg.export_dir || '')}" readonly>
                <button class="btn" data-settings-action="open-export-dir">打开文件夹</button>
              </div>
              <div class="field-hint">每次导出写入该目录下的 &lt;工程 ID&gt;/；具体 pack 路径可在工程详情的导出记录查看。</div>
            </div>
            <div class="field" style="grid-column:1/-1">
              <label class="checkbox-row"><input type="checkbox" id="cfg-auto-start" ${cfg.auto_start_rpfm ? 'checked' : ''}> 导入/导出需要 RPFM 时自动启动服务</label>
            </div>
          </div>
          <div class="toolbar" style="margin-top:16px;margin-bottom:0">
            <button class="btn btn-primary" data-settings-action="save-config">保存设置</button>
            <span class="muted small">端口固定读取 RPFM 的 45127。</span>
          </div>
        </div>
        <div class="card panel" id="rpfm-card">${rpfmCardHtml(S.rpfm)}</div>
      </div>`;
  }

  V.settings = async (root) => {
    AP.setHeader('设置', '设置', '配置游戏目录、RPFM 服务程序，查看导出目录，并手动启停 RPFM 服务。');
    root.innerHTML = '<div class="empty-state">加载设置…</div>';
    try {
      const [cfg, st] = await Promise.all([AP.get('/api/config'), AP.get('/api/rpfm/status')]);
      if (S.view !== 'settings') return;
      S.config = cfg; S.rpfm = st;
      root.innerHTML = settingsHtml();
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      return;
    }
    AP.bindRootEvent(root, 'click', 'settings', async (ev) => {
      const btn = ev.target.closest('[data-settings-action]');
      if (btn) {
        const action = btn.dataset.settingsAction;
        if (action === 'save-config') {
          try {
            S.config = await AP.put('/api/config', {
              game_root: root.querySelector('#cfg-game-root').value.trim(),
              rpfm_server_exe: root.querySelector('#cfg-rpfm-exe').value.trim(),
              java_exe: root.querySelector('#cfg-java-exe').value.trim(),
              twuiplug_dir: root.querySelector('#cfg-twuiplug-dir').value.trim(),
              blender_path: root.querySelector('#cfg-blender-path').value.trim(),
              auto_start_rpfm: root.querySelector('#cfg-auto-start').checked,
            });
            AP.toast('设置已保存', 'success');
            try {
              S.rpfm = await AP.get('/api/rpfm/status');
              updateRpfmCard();
              if (AP.updateShell) AP.updateShell();
            } catch (_) {}
          } catch (e) {
            AP.toast(e.message, 'error');
          }
          return;
        }
        if (action === 'open-export-dir') {
          try {
            const result = await AP.post('/api/export-dir/open', {});
            AP.toast('已打开导出目录：' + (result.path || ''), 'success', { ms: 5000 });
          } catch (e) {
            AP.toast(e.message, 'error');
          }
          return;
        }
        if (action === 'pick-dir' || action === 'pick-file') {
          openPathPicker(action === 'pick-file' ? 'file' : 'dir', btn.dataset.target);
          return;
        }
        if (action === 'rpfm-refresh') {
          try {
            S.rpfm = await AP.get('/api/rpfm/status');
            updateRpfmCard();
            if (AP.updateShell) AP.updateShell();
          } catch (e) { AP.toast(e.message, 'error'); }
          return;
        }
        if (action === 'rpfm-start' || action === 'rpfm-stop') {
          if (S._rpfmBusy) return;
          S._rpfmBusy = true;
          btn.disabled = true;
          try {
            if (action === 'rpfm-start') {
              AP.toast('正在启动 RPFM 服务…');
              S.rpfm = await AP.post('/api/rpfm/start', {});
            } else {
              const external = S.rpfm && S.rpfm.ownership === 'external';
              if (external && !window.confirm('RPFM 服务由外部启动（可能是 RPFM UI），停止它会影响正在使用的 RPFM。确定停止？')) {
                return;
              }
              try {
                S.rpfm = await AP.post('/api/rpfm/stop', { allow_external: !!external });
              } catch (e) {
                if (e.code === 'confirm_external_stop' && window.confirm(e.message)) {
                  S.rpfm = await AP.post('/api/rpfm/stop', { allow_external: true });
                } else {
                  throw e;
                }
              }
            }
            updateRpfmCard();
            if (AP.updateShell) AP.updateShell();
          } catch (e) {
            AP.toast(e.message, 'error');
          } finally {
            S._rpfmBusy = false;
            btn.disabled = false;
          }
          return;
        }
      }
    });
  };

  function updateRpfmCard() {
    if (S.view !== 'settings') return;
    const card = document.querySelector('#rpfm-card');
    if (card) card.innerHTML = rpfmCardHtml(S.rpfm);
  }
  AP.updateSettingsRpfmDom = updateRpfmCard;

  // ---------- 路径选择 ----------

  function openPathPicker(mode, targetId, options = {}) {
    const target = document.getElementById(targetId);
    if (!target) return;
    let start = (target.value || '').trim();
    if (mode === 'file' && start) {
      const m = start.match(/^(.*)[\\/][^\\/]*$/);
      if (m) start = m[1];
    }
    if (!start && options.start) start = options.start;
    if (!start) start = (S.config && S.config.game_root) || (S.config && S.config.workbench_dir) || '';
    let currentPath = '';
    let currentParent = null;
    let currentDirs = [];
    let currentFiles = [];
    let filterText = '';
    const modal = AP.showModal({
      title: options.title || (mode === 'file' ? '选择 RPFM 服务程序' : '选择游戏目录'),
      subtitle: '点击目录进入；输入完整路径后按回车可直接跳转。',
      wide: true,
      html: `<div class="toolbar">
          <button class="btn" id="picker-up">↑ 上一级</button>
          <input class="input mono" id="picker-path" placeholder="输入路径后回车">
          <button class="btn" id="picker-go">前往</button>
        </div>
        <input class="input" id="picker-filter" placeholder="${mode === 'file' ? '按文件名筛选…' : '按目录名筛选…'}" autocomplete="off">
        <div class="fs-list" id="picker-list"></div>
        <div class="faint small" style="margin-top:8px">${options.hint || (mode === 'file' ? '点击一个 .exe 文件作为 RPFM 服务程序。' : '进入目标目录后点击下方「选择当前目录」。')}</div>`,
      actions: mode === 'dir' ? [
        { label: '取消' },
        { label: '选择当前目录', primary: true, onClick: () => {
          if (!currentPath) { AP.toast('还没读取到目录', 'error'); return false; }
          target.value = currentPath;
        } },
      ] : [
        { label: '取消' },
      ],
    });
    const pathInput = modal.body.querySelector('#picker-path');
    const filterInput = modal.body.querySelector('#picker-filter');
    const list = modal.body.querySelector('#picker-list');
    const upBtn = modal.body.querySelector('#picker-up');
    function applyFilter() {
      const q = filterText.toLowerCase();
      Array.from(list.querySelectorAll('[data-fs-kind]')).forEach((el) => {
        el.classList.toggle('hidden', q && !el.dataset.fsName.toLowerCase().includes(q));
      });
    }
    function renderFs() {
      const items = [];
      currentDirs.forEach((d) => items.push(`<button class="fs-item dir" data-fs-kind="dir" data-fs-name="${esc(d.name)}" data-fs-path="${esc(d.path)}"><span class="fs-icon">▸</span><span>${esc(d.name)}</span></button>`));
      if (mode === 'file') currentFiles.forEach((f) => items.push(`<button class="fs-item file" data-fs-kind="file" data-fs-name="${esc(f.name)}" data-fs-path="${esc(f.path)}"><span class="fs-icon">•</span><span>${esc(f.name)}</span></button>`));
      list.innerHTML = items.join('') || '<div class="empty-state">这个目录下没有可显示的内容。</div>';
      applyFilter();
    }
    async function loadFs(path) {
      list.innerHTML = '<div class="empty-state">读取目录…</div>';
      try {
        const data = await AP.get('/api/fs/list' + AP.query({ path, files: mode === 'file' ? '1' : '0' }));
        currentPath = data.path;
        currentParent = data.parent;
        currentDirs = data.dirs || [];
        currentFiles = data.files || [];
        pathInput.value = currentPath;
        upBtn.disabled = !currentParent;
        renderFs();
      } catch (e) {
        list.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
        pathInput.value = path || '';
      }
    }
    filterInput.addEventListener('input', () => {
      filterText = filterInput.value.trim();
      applyFilter();
    });
    list.addEventListener('click', (ev) => {
      const item = ev.target.closest('[data-fs-kind]');
      if (!item) return;
      if (item.dataset.fsKind === 'dir') {
        loadFs(item.dataset.fsPath);
      } else if (mode === 'file') {
        target.value = item.dataset.fsPath;
        modal.close();
        if (typeof options.onSelect === 'function') options.onSelect(item.dataset.fsPath);
      }
    });
    upBtn.addEventListener('click', () => { if (currentParent) loadFs(currentParent); });
    modal.body.querySelector('#picker-go').addEventListener('click', () => loadFs(pathInput.value.trim()));
    pathInput.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') loadFs(pathInput.value.trim());
    });
    loadFs(start);
  }

  AP.openPathPicker = openPathPicker;
})();
