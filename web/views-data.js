(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  function noSnapshotHtml() {
    return `<div class="card panel">
      <div class="empty-state">
        <div class="empty-glyph">◈</div>
        <div class="empty-title">还没有数据快照</div>
        <div class="empty-text">先确认为 RPFM 服务程序、游戏根目录配置正确，然后导入一次游戏数据。导入需要读取官方包和当前启用的 mod，会在后台执行。</div>
        <div class="toolbar" style="justify-content:center;margin-top:18px">
          <button class="btn btn-primary" data-action="import">导入游戏数据快照</button>
          <button class="btn" data-nav="settings">打开设置</button>
        </div>
      </div>
    </div>`;
  }

  function findTableColumn(detail, name) {
    const cols = (detail.dictionary && detail.dictionary.columns) || [];
    return cols.find((c) => c.name === name) || null;
  }

  // ---------- 总览 ----------

  V.overview = async (root) => {
    AP.setHeader('总览', '数据工作台', '只读查看游戏数据、来源、数据字典与关系。');
    try {
      await AP.refreshOverview();
    } catch (_) { /* keep last known overview */ }
    const ov = S.overview;
    if (!ov || !ov.snapshot) {
      root.innerHTML = noSnapshotHtml();
      return;
    }
    const snap = ov.snapshot;
    const effective = ov.effective && !ov.effective.error ? ov.effective : null;
    const effectiveRows = effective ? effective.rows : snap.rows;
    const effectiveLoc = effective ? effective.loc_keys : snap.loc_keys;
    const cov = ov.coverage || {};
    const layerInfo = ov.layers || {};
    const warns = snap.warnings || [];
    const docPct = cov.columns ? Math.round(100 * cov.documented_columns / cov.columns) : 0;
    const relCov = cov.relations || {};
    const importBusy = S.job && (S.job.state === 'queued' || S.job.state === 'running');
    root.innerHTML = `
      <div class="grid-cards">
        <div class="card stat"><div class="stat-label">数据表</div><div class="stat-value">${AP.fmtCount(snap.tables)}</div><div class="stat-hint">其中 ${AP.fmtCount(ov.schema_missing || 0)} 张缺 schema</div></div>
        <div class="card stat"><div class="stat-label">生效行</div><div class="stat-value">${AP.fmtCount(effectiveRows)}</div><div class="stat-hint">${effective ? '快照 + 当前打开工程' : '后加载的层覆盖先加载的层'}</div></div>
        <div class="card stat"><div class="stat-label">本地化 key</div><div class="stat-value">${AP.fmtCount(effectiveLoc)}</div><div class="stat-hint">${effective ? '快照 + 当前打开工程' : '官方 + 启用 mod'}</div></div>
        <div class="card stat"><div class="stat-label">加载层</div><div class="stat-value">${AP.fmtCount(snap.layers)}</div><div class="stat-hint">官方数据 ${layerInfo.official || 0} · mod 数据 ${layerInfo.mod || 0} · 纯资源 ${layerInfo.resource_only || 0}</div></div>
        <div class="card stat"><div class="stat-label">快照文件</div><div class="stat-value">${esc(AP.fmtBytes(snap.size_bytes))}</div><div class="stat-hint">${esc(snap.id || '')}</div></div>
      </div>

      <div class="two-col" style="margin-top:14px">
        <div class="card panel">
          <div class="section-head">
            <div><h3 class="section-title">数据字典覆盖率</h3><div class="section-sub">说明存在仓库的 workbench/meta/dictionary 中，SQLite 只存数据快照。</div></div>
            <span class="doc-badge doc-todo">${AP.fmtCount(cov.columns || 0)} 个字段</span>
          </div>
          <div class="source-line" style="justify-content:space-between"><span class="muted">字段说明覆盖</span><span class="mono">${AP.fmtCount(cov.documented_columns || 0)} / ${AP.fmtCount(cov.columns || 0)}</span></div>
          <div style="margin:8px 0 12px">${AP.progressHtml(docPct, 'green')}</div>
          <div class="source-line">
            <span class="tag">已核对 ${AP.fmtCount(cov.verified_columns || 0)}</span>
            <span class="tag">AI 初稿 ${AP.fmtCount(cov.ai_draft_columns || 0)}</span>
            <span class="tag">待补充 ${AP.fmtCount(cov.todo_columns || 0)}</span>
            <span class="tag">表级说明 ${AP.fmtCount(cov.tables_documented || 0)} / ${AP.fmtCount(cov.tables || 0)}</span>
          </div>
          <div class="source-line" style="margin-top:6px">
            <span class="tag">关系角色 ${AP.fmtCount(relCov.role_documented || 0)} / ${AP.fmtCount(relCov.total || 0)}</span>
            <span class="tag">必填性已标注 ${AP.fmtCount(relCov.required_marked || 0)} / ${AP.fmtCount(relCov.total || 0)}</span>
            <span class="tag">关系待补角色 ${AP.fmtCount(relCov.role_missing || 0)}</span>
            ${relCov.target_unconfirmed ? `<span class="tag warning" title="目标表未加载或无 schema，无法确认引用">关系目标待确认 ${AP.fmtCount(relCov.target_unconfirmed)}</span>` : ''}
            ${relCov.target_missing ? `<span class="tag error" title="目标列不在目标表 schema 中">关系目标列缺失 ${AP.fmtCount(relCov.target_missing)}</span>` : ''}
          </div>
          <div class="divider"></div>
          <div class="toolbar" style="margin-bottom:0">
            <button class="btn" data-nav="dictionary">打开数据字典</button>
            <button class="btn btn-ghost" data-nav="tables">浏览全部表</button>
            <button class="btn btn-ghost" data-nav="relations">查看表关系</button>
          </div>
        </div>
        <div class="card panel">
          <h3 class="panel-title">当前快照</h3>
          <div class="kv-grid" style="grid-template-columns:1fr">
            <div class="kv"><div class="kv-key">快照 ID</div><div class="kv-val mono">${esc(snap.id)}</div></div>
            <div class="kv"><div class="kv-key">生成时间</div><div class="kv-val">${esc(AP.fmtDate(snap.created_at))}</div></div>
            <div class="kv"><div class="kv-key">RPFM 版本</div><div class="kv-val">${esc(snap.rpfm_version || '-')}</div></div>
            <div class="kv"><div class="kv-key">schema 指纹</div><div class="kv-val mono">${esc((snap.schema_fingerprint || '').slice(0, 20))}${snap.schema_fingerprint ? '…' : ''}</div></div>
          </div>
          <div class="toolbar" style="margin-top:12px;margin-bottom:0">
            <button class="btn btn-primary" data-action="import" ${importBusy ? 'disabled' : ''}>${importBusy ? '正在导入…' : '导入新快照'}</button>
            <button class="btn" data-nav="snapshots">查看快照与图层</button>
            <button class="btn btn-ghost" data-nav="loc">搜索本地化</button>
          </div>
        </div>
      </div>

      ${warns.length ? `<div class="card panel" style="margin-top:14px">
        <h3 class="panel-title">本次导入的提示</h3>
        ${warns.map((w) => `<div class="notice warn" style="margin-bottom:6px">${esc(w)}</div>`).join('')}
      </div>` : ''}
    `;
  };

  // ---------- 数据表列表 ----------

  V.tables = async (root) => {
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('数据表', '数据表', '');
      root.innerHTML = noSnapshotHtml();
      return;
    }
    AP.setHeader('数据表', '数据表', '');
    root.innerHTML = `
      <div class="toolbar">
        <input id="table-search" class="input" placeholder="按表名搜索，例如 main_units / building" autocomplete="off">
        <span class="spacer"></span>
        <span id="table-total" class="muted small"></span>
      </div>
      <div id="table-list"></div>`;
    const input = AP.$('#table-search', root);
    input.value = S.tables.q || '';
    input.addEventListener('input', AP.debounce(() => {
      S.tables.q = input.value.trim();
      loadTablesList(root, true);
    }, 250));
    await loadTablesList(root, true);
  };

  async function loadTablesList(root, reset) {
    const st = S.tables;
    if (st.loading) return;
    st.loading = true;
    if (reset) { st.offset = 0; st.items = []; }
    const holder = AP.$('#table-list', root);
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载中…</div>';
    try {
      const data = await AP.get('/api/tables' + AP.query({ q: st.q, limit: 100, offset: st.offset }));
      st.total = data.total;
      st.items = st.items.concat(data.items);
      st.offset = st.items.length;
      renderTableList(holder, st, root);
      const totalEl = AP.$('#table-total', root);
      if (totalEl) totalEl.textContent = `${AP.fmtCount(st.total)} 张表`;
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      st.loading = false;
    }
  }

  function renderTableList(holder, st, root, opt = {}) {
    if (!holder) return;
    const tab = opt.tab || 'rows';
    const table = opt.dictionary ? 'dictionary' : 'tables';
    const rows = st.items.map((t) => `
      <tr class="clickable" data-open-table="${esc(t.name)}" data-open-tab="${esc(tab)}">
        <td><div class="mono">${esc(t.name)}</div>${t.error ? `<div class="small danger">${esc(t.error)}</div>` : ''}</td>
        <td class="num">${AP.fmtCount(t.rows)}</td>
        <td>${t.schema_known ? AP.coverageHtml(t.coverage) : '<span class="doc-badge doc-todo">schema 缺失</span>'}</td>
        <td>${t.has_datacore ? '<span class="tag datacore">datacore</span>' : ''}</td>
      </tr>`).join('');
    holder.innerHTML = `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>表</th><th class="num">生效行</th><th>数据字典</th><th>结构</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="4" class="muted">没有匹配的表。</td></tr>'}</tbody></table></div>
      ${st.items.length < st.total ? `<div style="margin-top:12px"><button class="btn" id="table-load-more">加载更多</button></div>` : ''}`;
    const more = holder.querySelector('#table-load-more');
    if (more) more.addEventListener('click', () => loadTablesList(root, false));
  }

  // ---------- 单张表 ----------

  V.table = async (root) => {
    const name = S.tableName;
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('数据表', '数据表', '');
      root.innerHTML = noSnapshotHtml();
      return;
    }
    if (!name) { AP.go('tables'); return; }
    AP.setHeader('数据表', name, '加载中…');
    root.innerHTML = '<div class="empty-state">加载表信息…</div>';
    try {
      const detail = await AP.get('/api/table?name=' + AP.enc(name));
      if (S.view !== 'table' || S.tableName !== name) return;
      S.tableDetail = detail;
      renderTableDetail(root, detail);
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  };

  function renderTableDetail(root, detail) {
    const dict = detail.dictionary || { table: {}, columns: [] };
    const zhName = dict.table && dict.table.name_zh && dict.table.name_zh.text ? dict.table.name_zh.text : '';
    const sub = `${AP.fmtCount(detail.rows)} 行 · ${detail.schema.known ? AP.fmtCount((dict.columns || []).length) + ' 列' : 'schema 缺失'}${detail.has_datacore ? ' · datacore 整表' : ''}`;
    AP.setHeader('数据表', detail.name, sub);

    const tabs = [
      ['rows', '数据行', detail.rows],
      ['dictionary', '数据字典', (dict.columns || []).length],
      ['relations', '表关系', (detail.relations || []).length],
      ['sources', '来源与文件', (detail.files || []).length],
    ];
    root.innerHTML = `
      <button class="back-link" id="table-back">${AP.backLabel('← 返回数据表列表')}</button>
      <div class="detail-head">
        ${zhName ? `<h2 class="detail-title">${esc(zhName)}</h2>` : ''}
        <div class="detail-keyline">
          <span class="code">${esc(detail.name)}</span>
          ${detail.schema.known ? '<span class="tag schema">schema 已定义</span>' : '<span class="tag modified">schema 缺失</span>'}
          <span class="faint">主键：${detail.schema.key_columns && detail.schema.key_columns.length ? esc(detail.schema.key_columns.join(', ')) : '无（按整行做键）'}</span>
        </div>
        ${detail.error ? `<div class="notice warn" style="margin-top:10px">${esc(detail.error)}</div>` : ''}
      </div>
      <div class="tabs" id="table-tabs">
        ${tabs.map(([id, label, count]) => `<button class="tab ${S.tableTab === id ? 'active' : ''}" data-tab="${id}">${esc(label)}<span class="count">${AP.fmtCount(count || 0)}</span></button>`).join('')}
      </div>
      <div id="table-tab-body"></div>`;
    const back = root.querySelector('#table-back');
    if (back) back.addEventListener('click', async () => {
      if (!(await AP.goBack())) await AP.go('tables');
    });
    AP.$$('#table-tabs [data-tab]', root).forEach((btn) => {
      btn.addEventListener('click', () => {
        const next = btn.dataset.tab;
        if (next === S.tableTab) return;
        if (S.dictionary && S.dictionary.dirty && S.tableTab === 'dictionary') {
          if (!window.confirm('数据字典有未保存的修改，确定离开？')) return;
          S.dictionary = null;
        }
        S.tableTab = next;
        renderTableDetail(root, detail);
      });
    });
    const body = root.querySelector('#table-tab-body');
    if (S.tableTab === 'rows') renderRowsTab(body, detail);
    else if (S.tableTab === 'dictionary') AP.renderDictionaryTab(body, detail);
    else if (S.tableTab === 'relations') renderRelationsTab(body, detail);
    else renderSourcesTab(body, detail);
  }

  function renderRowsTab(body, detail) {
    body.innerHTML = `
      <div class="toolbar">
        <input id="row-search" class="input" placeholder="按行键或 JSON 内容搜索…" autocomplete="off">
        <span class="spacer"></span>
        <span id="row-total" class="muted small"></span>
      </div>
      <div id="rows-grid-wrap"></div>`;
    const input = body.querySelector('#row-search');
    input.value = S.rows.q || '';
    input.addEventListener('input', AP.debounce(() => {
      S.rows.q = input.value.trim();
      loadRows(body, detail, true);
    }, 250));
    body.addEventListener('click', (ev) => {
      const tr = ev.target.closest('tr[data-row-index]');
      if (tr) {
        const row = S.rows.items[Number(tr.dataset.rowIndex)];
        if (row) openRowModal(detail.name, row);
        return;
      }
      const more = ev.target.closest('#rows-load-more');
      if (more) loadRows(body, detail, false);
    });
    loadRows(body, detail, true);
  }

  async function loadRows(body, detail, reset) {
    if (S.rows.loading) return;
    S.rows.loading = true;
    const wrap = body.querySelector('#rows-grid-wrap');
    if (reset) { S.rows.offset = 0; S.rows.items = []; }
    try {
      const data = await AP.get('/api/table/rows' + AP.query({ name: detail.name, q: S.rows.q, limit: 100, offset: S.rows.offset }));
      S.rows.total = data.total;
      S.rows.columns = data.columns || [];
      S.rows.items = S.rows.items.concat(data.rows);
      S.rows.offset = S.rows.items.length;
      renderRowsGrid(body, detail);
      const totalEl = body.querySelector('#row-total');
      if (totalEl) totalEl.textContent = `${AP.fmtCount(S.rows.total)} 行`;
    } catch (e) {
      if (wrap) wrap.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      S.rows.loading = false;
    }
  }

  function renderRowsGrid(body, detail) {
    const wrap = body.querySelector('#rows-grid-wrap');
    if (!wrap) return;
    let cols = S.rows.columns.slice();
    if (!cols.length) {
      const first = S.rows.items[0];
      cols = first ? Object.keys(first.data) : [];
    }
    const rows = S.rows.items.map((row, idx) => {
      const cells = cols.map((col) => {
        const val = row.data ? row.data[col] : undefined;
        const text = AP.fmtVal(val);
        return `<td class="cell" title="${esc(text)}"><span>${val === null || val === undefined ? '' : esc(text)}</span></td>`;
      }).join('');
      return `<tr class="clickable" data-row-index="${idx}">
        <td class="col-source">${AP.renderSource(row.source)}</td>
        ${cells}
      </tr>`;
    }).join('');
    wrap.innerHTML = `<div class="table-wrap"><table class="data-grid">
      <thead><tr><th>来源</th>${cols.map((c) => `<th title="${esc(c)}">${esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${rows || `<tr><td colspan="${cols.length + 1}" class="muted">没有匹配的行。</td></tr>`}</tbody>
    </table></div>
    ${S.rows.items.length < S.rows.total ? '<div style="margin-top:12px"><button class="btn" id="rows-load-more">加载更多</button></div>' : ''}`;
  }

  function changeSummary(prev, curr) {
    const keys = new Set([...Object.keys(prev || {}), ...Object.keys(curr || {})]);
    const out = [];
    for (const k of keys) {
      const a = JSON.stringify(prev ? prev[k] : undefined);
      const b = JSON.stringify(curr ? curr[k] : undefined);
      if (a !== b) out.push(k);
    }
    return out;
  }

  function impactHtml(impact) {
    const relations = impact.relations || [];
    if (!relations.length) {
      return '<div class="notice">没有发现引用这一行的其他表行。</div>';
    }
    const groups = relations.map((rel) => {
      const rows = rel.rows || [];
      const rowsHtml = rows.map((item) => `<div class="relation-card" style="margin-top:7px">
        ${item.source ? `<div class="source-line">${AP.renderSource(item.source, { layer: true })}</div>` : ''}
        <details><summary class="mono small">${esc(item.row_key || '')}</summary>
          <pre class="code-block" style="margin-top:7px">${esc(JSON.stringify(item.data || {}, null, 2))}</pre>
        </details>
      </div>`).join('');
      return `<div class="card relation-card" style="margin-bottom:8px">
        <div class="relation-head">
          <div><span class="tag">${esc(rel.kind || 'relation')}</span>
            <span class="mono small">${esc(rel.from_table || '')}.${esc((rel.from_columns || []).join(','))}</span>
            <span class="faint small"> → </span>
            <span class="mono small">${esc(rel.to_table || '')}.${esc((rel.to_columns || []).join(','))}</span>
          </div>
          <div class="faint small">${esc(rel.role_zh || rel.role_en || rel.cardinality || '')}</div>
        </div>
        <div class="faint small" style="margin-top:4px">引用 ${AP.fmtCount(rel.total || 0)} 行${rel.truncated ? `（只显示前 ${rows.length} 行）` : ''}${rel.status ? ` · 状态 ${esc(rel.status)}` : ''}</div>
        ${rowsHtml}
      </div>`;
    }).join('');
    return `<div class="notice" style="margin-bottom:8px">共 ${AP.fmtCount(impact.total_rows || 0)} 行引用，涉及 ${AP.fmtCount(impact.relation_count || 0)} 个关系（检查了 ${AP.fmtCount(impact.checked_relations || 0)} 个入向关系）。</div>${groups}`;
  }

  async function openRowModal(tableName, row) {
    const modal = AP.showModal({
      title: tableName,
      subtitle: `行键：${row.row_key}`,
      wide: true,
      html: `<div class="section-head" style="margin-bottom:8px"><div><div class="muted small">来源</div><div class="source-line">${AP.renderSource(row.source, { layer: true })}</div></div></div>
        <div class="card panel"><div class="kv-grid">${AP.kvHtml(row.data)}</div></div>
        <div style="margin-top:14px"><h3 class="panel-title">影响范围（引用此行的行）</h3><div id="row-impact">正在读取…</div></div>
        <div style="margin-top:14px"><h3 class="panel-title">行历史（快照层 + 工程当前）</h3><div id="row-history">正在读取…</div></div>`,
    });
    try {
      const impact = await AP.get('/api/table/impact' + AP.query({ name: tableName, row_key: row.row_key, limit: 50 }));
      const box = modal.body.querySelector('#row-impact');
      if (box) box.innerHTML = impactHtml(impact);
    } catch (e) {
      const box = modal.body.querySelector('#row-impact');
      if (box) box.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
    try {
      const data = await AP.get('/api/table/history' + AP.query({ name: tableName, row_key: row.row_key }));
      const box = modal.body.querySelector('#row-history');
      if (!box) return;
      const versions = data.versions || [];
      const projectCurrent = data.project_current || null;
      if (!versions.length && !projectCurrent) {
        box.innerHTML = '<div class="notice warn">没有找到这个行键的历史版本。</div>';
        return;
      }
      const hasProjectCurrent = Boolean(projectCurrent);
      const html = versions.map((v, i) => {
        const prev = i > 0 ? versions[i - 1].data : null;
        const changes = i === 0 ? [] : changeSummary(prev, v.data);
        const isLast = i === versions.length - 1;
        const effective = isLast && data.current && !hasProjectCurrent;
        return `<div class="card relation-card" style="margin-bottom:8px">
          <div class="relation-head">
            <div class="source-line">${AP.packBadge(v.pack, v.kind)}<span class="file code">${esc(v.file || '')}</span>${v.is_datacore ? '<span class="tag datacore">datacore</span>' : ''}<span class="faint small">第 ${esc(v.layer_id)} 层</span></div>
            <div>${effective ? '<span class="tag schema">当前生效</span>' : '<span class="tag">被覆盖</span>'}</div>
          </div>
          <div class="small muted">${i === 0 ? '首次出现' : (changes.length ? '相对上一版本变化：' + changes.map(esc).join(', ') : '与上一版本相同')}</div>
          <details><summary class="small muted" style="cursor:pointer">查看完整字段</summary><pre class="code-block" style="margin-top:7px">${esc(JSON.stringify(v.data, null, 2))}</pre></details>
        </div>`;
      }).join('');
      const projectCard = projectCurrent ? `<div class="card relation-card" style="margin-bottom:8px">
        <div class="relation-head">
          <div class="source-line">${projectCurrent.source ? AP.renderSource(projectCurrent.source, { layer: true }) : '<span class="pack-badge pack-project">工程文件</span> <span class="faint small">工程修改</span>'}</div>
          <div><span class="tag schema">工程当前</span></div>
        </div>
        <div class="small muted">${projectCurrent.present ? '工程叠加后的当前生效数据' : '工程内已删除这一行'}</div>
        ${projectCurrent.present ? `<details><summary class="small muted" style="cursor:pointer">查看完整字段</summary><pre class="code-block" style="margin-top:7px">${esc(JSON.stringify(projectCurrent.data, null, 2))}</pre></details>` : ''}
      </div>` : '';
      box.innerHTML = (data.current ? '' : '<div class="notice warn" style="margin-bottom:8px">当前生效数据中不存在这一行（可能被后面的 datacore 表整体替换）。</div>') + projectCard + html;
    } catch (e) {
      const box = modal.body.querySelector('#row-history');
      if (box) box.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  function relationLine(r) {
    if (r.kind === 'loc') {
      return `<span class="code">${esc(r.from_table)}</span> <span class="arrow">→</span> <span class="code">loc keys: ${esc((r.to_columns || []).join(', '))}</span>`;
    }
    const fromCols = (r.from_columns || []).join(' + ');
    const toCols = (r.to_columns || []).join(' + ');
    return `<span class="code">${esc(r.from_table)}.${esc(fromCols)}</span> <span class="arrow">→</span> <span class="code">${esc(r.to_table)}.${esc(toCols)}</span>`;
  }

  function renderRelationsTab(body, detail) {
    const rels = detail.relations || [];
    body.innerHTML = `
      <div class="section-head">
        <div><h3 class="section-title">表关系</h3><div class="section-sub">来自 RPFM schema 的显式关系，加上人工登记的隐式关系与 loc 命名约定。</div></div>
        <button class="btn" id="open-table-relations">在关系页中筛选</button>
      </div>
      <div id="table-relations-list"></div>`;
    const list = body.querySelector('#table-relations-list');
    if (!rels.length) {
      list.innerHTML = '<div class="notice">没有找到与这张表相关的关系。</div>';
    } else {
      list.innerHTML = rels.map((r) => `<div class="card relation-card" style="margin-bottom:8px">
        <div class="relation-line">${relationLine(r)}</div>
        <div class="relation-role">${esc(r.role_zh || r.role_en || '尚未填写业务角色')}</div>
        <div class="relation-meta">
          <span class="tag">${esc(r.direction === 'out' ? '出向' : r.direction === 'in' ? '入向' : '双向')}</span>
          <span class="tag">${esc(r.kind === 'schema' ? 'schema 显式' : r.kind === 'loc' ? 'loc 约定' : '隐式关系')}</span>
          ${AP.docBadge(r.status)}
          <span class="faint small">${esc(r.cardinality || '')}</span>
          ${typeof r.required === 'boolean' ? `<span class="tag">${r.required ? '必填' : '可选'}</span>` : ''}
        </div>
      </div>`).join('');
    }
    const btn = body.querySelector('#open-table-relations');
    if (btn) btn.addEventListener('click', () => {
      S.relations.table = detail.name;
      S.relations.q = '';
      S.relations.kind = '';
      AP.go('relations');
    });
  }

  function renderSourcesTab(body, detail) {
    const sources = detail.sources || [];
    const files = detail.files || [];
    const errors = detail.errors || [];
    const overlay = detail.project_overlay || null;
    const overlayName = overlay
      ? ((S.session && S.session.project && S.session.project.name) || overlay.project_id)
      : '';
    body.innerHTML = `
      <div class="section-head">
        <div><h3 class="section-title">来源与文件</h3><div class="section-sub">逐层展示这张表由哪些包贡献，以及每个表文件的解析状态。</div></div>
        <button class="btn" data-nav="snapshots">查看全部图层</button>
      </div>
      ${overlay ? `<div class="notice" style="margin-bottom:10px">当前工程叠加：${esc(overlayName)} · ${AP.fmtCount(overlay.rows)} 行改动 · 生效 ${AP.fmtCount(overlay.total_rows)} 行。</div>` : ''}
      ${errors.length ? `<div class="notice warn" style="margin-bottom:10px">${errors.length} 个表文件解析失败或被跳过。</div>` : ''}
      <div class="table-wrap" style="margin-bottom:14px"><table class="sys-table">
        <thead><tr><th>层</th><th>Pack</th><th>类别</th><th class="num">文件</th><th class="num">贡献行</th><th class="num">当前生效行</th><th class="num">datacore</th><th class="num">错误</th></tr></thead>
        <tbody>${sources.map((s) => `<tr>
          <td class="num">${esc(s.id)}</td>
          <td>${AP.packBadge(s.name, s.kind)} <span class="faint small">${esc(s.layer_group || '')}</span></td>
          <td>${esc(s.kind || '')}</td>
          <td class="num">${AP.fmtCount(s.files)}</td>
          <td class="num">${AP.fmtCount(s.contributions)}</td>
          <td class="num">${AP.fmtCount(s.effective_rows)}</td>
          <td class="num">${AP.fmtCount(s.datacore_files)}</td>
          <td class="num">${AP.fmtCount(s.error_files)}</td>
        </tr>`).join('') || '<tr><td colspan="8" class="muted">没有来源。</td></tr>'}</tbody>
      </table></div>
      <div class="table-wrap"><table class="sys-table">
        <thead><tr><th>层</th><th>表文件</th><th>类型</th><th class="num">行数</th><th>状态</th></tr></thead>
        <tbody>${files.map((f) => `<tr>
          <td class="num">${esc(f.layer_id)}</td>
          <td class="mono small">${esc(f.path)}</td>
          <td>${f.is_datacore ? '<span class="tag datacore">datacore</span>' : '<span class="tag">fragment</span>'}</td>
          <td class="num">${AP.fmtCount(f.row_count)}</td>
          <td>${f.error ? `<span class="danger">${esc(f.error)}</span>` : '<span class="muted">ok</span>'}</td>
        </tr>`).join('') || '<tr><td colspan="5" class="muted">没有表文件。</td></tr>'}</tbody>
      </table></div>`;
  }

  // ---------- 本地化 ----------

  V.loc = async (root) => {
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('本地化', '本地化', '');
      root.innerHTML = noSnapshotHtml();
      return;
    }
    AP.setHeader('本地化', '本地化', '');
    root.innerHTML = `
      <div class="toolbar">
        <input id="loc-search" class="input" placeholder="按 loc key 或文本搜索…" autocomplete="off">
        <span class="spacer"></span><span id="loc-total" class="muted small"></span>
      </div>
      <div id="loc-list"></div>`;
    const input = root.querySelector('#loc-search');
    input.value = S.loc.q || '';
    input.addEventListener('input', AP.debounce(() => {
      S.loc.q = input.value.trim();
      loadLocList(root, true);
    }, 250));
    const holder = root.querySelector('#loc-list');
    holder.addEventListener('click', (ev) => {
      const tr = ev.target.closest('tr[data-loc-key]');
      if (tr) openLocModal(tr.dataset.locKey);
      const more = ev.target.closest('#loc-load-more');
      if (more) loadLocList(root, false);
    });
    await loadLocList(root, true);
  };

  async function loadLocList(root, reset) {
    const st = S.loc;
    if (st.loading) return;
    st.loading = true;
    if (reset) { st.offset = 0; st.items = []; }
    const holder = root.querySelector('#loc-list');
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载中…</div>';
    try {
      const data = await AP.get('/api/loc' + AP.query({ q: st.q, limit: 100, offset: st.offset }));
      st.total = data.total;
      st.items = st.items.concat(data.items);
      st.offset = st.items.length;
      if (holder) renderLocList(holder);
      const total = root.querySelector('#loc-total');
      if (total) total.textContent = `${AP.fmtCount(st.total)} 条`;
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      st.loading = false;
    }
  }

  function renderLocList(holder) {
    const st = S.loc;
    const rows = st.items.map((item) => `<tr class="clickable" data-loc-key="${esc(item.key)}">
      <td class="mono small" style="max-width:360px;word-break:break-word">${esc(item.key)}</td>
      <td style="max-width:540px">${esc(item.text)}</td>
      <td>${AP.renderSource(item.source)}</td>
    </tr>`).join('');
    holder.innerHTML = `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>key</th><th>生效文本</th><th>来源</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="muted">没有匹配的 loc。</td></tr>'}</tbody>
    </table></div>
    ${st.items.length < st.total ? '<div style="margin-top:12px"><button class="btn" id="loc-load-more">加载更多</button></div>' : ''}`;
  }

  async function openLocModal(key) {
    const modal = AP.showModal({ title: '本地化条目', subtitle: key, wide: true, html: '<div class="empty-state">加载历史…</div>' });
    try {
      const [data] = await Promise.all([
        AP.get('/api/loc/history?key=' + AP.enc(key)),
        AP.refreshProjectSession().catch(() => S.session || {}),
      ]);
      const versions = data.versions || [];
      const projectCurrent = data.project_current || null;
      const hasProjectCurrent = Boolean(projectCurrent);
      const currentText = data.current && data.current.text != null ? data.current.text : '';
      const session = S.session || {};
      const layer = session.open_project_id && session.layers
        ? (session.layers.find((item) => item.id === session.current_layer_id) || null)
        : null;
      const editReady = !!(session.edit_ready && session.open_project_id && session.current_layer_id);
      const blocker = (session.blocking_reasons || []).join('；');
      const editCard = editReady ? `<div class="card panel" style="margin-bottom:12px">
        <div class="section-title" style="margin-bottom:8px">编辑并写入当前工程</div>
        <div class="faint small" style="margin-bottom:6px">工程：${esc(session.project ? session.project.name : session.open_project_id)} · 当前编辑层：${esc(layer ? layer.name : session.current_layer_id)}。保存后写入当前编辑层，并随工程导出；游戏内语言文本仍按这个 key 生效。</div>
        <textarea id="loc-edit-text" class="input" style="min-height:110px;width:100%">${esc(currentText)}</textarea>
        <div style="margin-top:8px"><button class="btn btn-primary" id="loc-save-project">保存到当前工程</button></div>
      </div>` : `<div class="notice warn" style="margin-bottom:12px;display:flex;gap:10px;align-items:center;justify-content:space-between">
        <span>${esc(session.open_project_id ? ('当前工程还没有可用的编辑层，无法保存。' + (blocker ? '原因：' + blocker : '请先在工程页选择当前编辑层。')) : '当前未打开工程，无法保存到工程。请先在工程页打开工程并选择编辑层。')}</span>
        <button class="btn btn-sm" data-nav="projects">去工程页</button>
      </div>`;
      const projectCard = projectCurrent ? `<div class="card relation-card" style="margin-bottom:8px">
        <div class="relation-head">
          <div class="source-line">${projectCurrent.source ? AP.renderSource(projectCurrent.source, { layer: true }) : '<span class="pack-badge pack-project">工程文件</span> <span class="faint small">工程修改</span>'}</div>
          <div><span class="tag schema">工程当前</span></div>
        </div>
        <div class="small muted">${projectCurrent.present ? '工程叠加后的当前生效文本' : '工程内已删除这个 key'}</div>
        ${projectCurrent.present ? `<div style="white-space:pre-wrap;margin-top:6px">${esc(projectCurrent.text || '')}</div>` : ''}
      </div>` : '';
      modal.body.innerHTML = `
        ${editCard}
        <div class="card panel" style="margin-bottom:12px">
          <div class="kv"><div class="kv-key">key</div><div class="kv-val mono">${esc(key)}</div></div>
          <div class="kv"><div class="kv-key">生效文本</div><div class="kv-val" style="white-space:pre-wrap">${esc(currentText)}</div></div>
        </div>
        <div class="section-title" style="margin-bottom:8px">所有版本</div>
        ${projectCard}
        ${versions.map((v, i) => `<div class="card relation-card" style="margin-bottom:8px">
          <div class="relation-head">
            <div class="source-line">${AP.packBadge(v.pack_name, v.pack_kind)}<span class="file code">${esc(v.file_path || '')}</span><span class="faint small">第 ${esc(v.layer_id)} 层</span></div>
            ${i === versions.length - 1 && !hasProjectCurrent ? '<span class="tag schema">当前生效</span>' : '<span class="tag">被覆盖</span>'}
          </div>
          <div style="white-space:pre-wrap">${esc(v.text || '')}</div>
        </div>`).join('') || (projectCurrent ? '' : '<div class="notice">没有历史版本。</div>')}`;
      const saveBtn = modal.body.querySelector('#loc-save-project');
      if (saveBtn) {
        saveBtn.addEventListener('click', async () => {
          saveBtn.disabled = true;
          try {
            const fresh = await AP.refreshProjectSession();
            if (!fresh || !fresh.edit_ready) throw new Error('当前工程没有可用编辑层，请重新打开工程');
            const textarea = modal.body.querySelector('#loc-edit-text');
            const newText = textarea ? textarea.value : '';
            await AP.post('/api/project/changes', {
              project_id: fresh.open_project_id,
              layer_id: fresh.current_layer_id,
              changes: [{ kind: 'loc', operation: 'update', key, new_text: newText }],
            });
            modal.close();
            AP.toast('已写入当前工程，可到工程页导出 pack', 'success', {
              ms: 7000,
              action: { label: '打开工程', onClick: () => { AP.openProject(fresh.open_project_id); } },
            });
            await AP.refreshProjectSession();
            try { await AP.refreshOverview(); } catch (_) { /* keep rendering loc page */ }
            await AP.renderView();
          } catch (e) {
            if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
          } finally {
            saveBtn.disabled = false;
          }
        });
      }
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  AP.dataViews = { noSnapshotHtml, relationLine, findTableColumn, openRow: openRowModal, impactHtml };
})();
