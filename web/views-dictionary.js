(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  function noSnapshot() {
    return AP.dataViews.noSnapshotHtml();
  }

  function openDictionaryImportModal() {
    const sample = `{
  "tables": [
    {
      "table": "main_units",
      "table_doc": {"name_zh": "兵种主表", "description_zh": "兵种说明"},
      "columns": {
        "unit": {"name_zh": "兵种 key", "description_zh": "兵种唯一标识"},
        "weight": {
          "description_zh": "单位卡重量等级",
          "values": [{"value": "light", "zh": "轻装", "en": "Light"}]
        }
      }
    }
  ]
}`;
    const modal = AP.showModal({
      title: '批量导入 AI 草稿',
      subtitle: '导入内容一律记为 AI 初稿待核对；不会覆盖已人工核对或官方条目',
      wide: true,
      html: `<div class="form-grid">
        <div class="field wide"><label class="field-label">选择 JSON 文件（可选）</label><input type="file" id="dict-import-file" accept=".json,application/json"></div>
        <div class="field wide"><label class="field-label">或直接粘贴 JSON</label><textarea id="dict-import-json" class="input mono" style="min-height:240px" autocomplete="off"></textarea></div>
        <div class="field wide"><label class="checkbox-row"><input type="checkbox" id="dict-import-overwrite"> 覆盖已有 AI 初稿（不会覆盖已人工核对/官方条目）</label></div>
        <div class="field wide"><details><summary class="small muted" style="cursor:pointer">查看导入 JSON 格式示例</summary>
          <pre class="code-block" style="margin-top:7px">${esc(sample)}</pre>
        </details>
        <div class="field-hint" style="margin-top:6px">每个文本字段可以写字符串，或写 {"text": "...", "status": "..."}；导入时状态一律设为 AI 初稿待核对。默认只补充待补充/空条目；勾选覆盖后才会替换已有 AI 初稿。表/列必须存在于当前快照。</div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '导入 AI 草稿', primary: true,
          onClick: async (close) => {
            const textarea = modal.body.querySelector('#dict-import-json');
            const raw = textarea.value.trim();
            if (!raw) throw new Error('请粘贴 JSON，或选择一个 JSON 文件');
            let parsed;
            try {
              parsed = JSON.parse(raw);
            } catch (e) {
              throw new Error('JSON 解析失败：' + e.message);
            }
            let payload;
            if (Array.isArray(parsed)) {
              payload = { tables: parsed };
            } else if (parsed && typeof parsed === 'object' && Array.isArray(parsed.tables)) {
              payload = { tables: parsed.tables };
            } else if (parsed && typeof parsed === 'object' && parsed.tables && typeof parsed.tables === 'object') {
              payload = { tables: [parsed.tables] };
            } else if (parsed && typeof parsed === 'object' && parsed.table) {
              payload = { tables: [parsed] };
            } else {
              throw new Error('JSON 需要 table 对象、table 对象数组，或 tables 数组');
            }
            payload.overwrite = modal.body.querySelector('#dict-import-overwrite').checked;
            const result = await AP.post('/api/dictionary/import', payload);
            close();
            await AP.refreshOverview();
            await AP.renderView();
            const summary = `AI 草稿导入完成：更新字段 ${AP.fmtCount(result.updated_fields || 0)} 个、值域条目 ${AP.fmtCount(result.updated_values || 0)} 个；跳过字段 ${AP.fmtCount(result.skipped_fields || 0)} 个、值域条目 ${AP.fmtCount(result.skipped_values || 0)} 个`;
            if (result.warnings && result.warnings.length) {
              openDictionaryImportResult(result, summary);
            } else {
              AP.toast(summary, 'success', { ms: 7000 });
            }
            return false;
          },
        },
      ],
    });
    const fileInput = modal.body.querySelector('#dict-import-file');
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      modal.body.querySelector('#dict-import-json').value = await file.text();
    });
  }

  function openDictionaryImportResult(result, summary) {
    const warnings = result.warnings || [];
    AP.showModal({
      title: 'AI 草稿导入完成（有警告）',
      wide: true,
      html: `<div class="notice success" style="margin-bottom:10px">${esc(summary)}</div>
        <div class="notice warn" style="margin-bottom:10px">有 ${AP.fmtCount(warnings.length)} 条表/列校验警告，未阻止其余内容导入。</div>
        <ul style="margin:0 0 0 18px;padding:0">${warnings.slice(0, 50).map((w) => `<li>${esc(w)}</li>`).join('')}</ul>
        ${warnings.length > 50 ? `<div class="faint small" style="margin-top:6px">只显示前 50 条，共 ${AP.fmtCount(warnings.length)} 条。</div>` : ''}`,
    });
  }

  // ---------- 数据字典总览 ----------

  V.dictionary = async (root) => {
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('数据字典', '数据字典', '');
      root.innerHTML = noSnapshot();
      return;
    }
    const cov = S.overview.coverage || {};
    AP.setHeader('数据字典', '数据字典', '');
    root.innerHTML = `
      <div class="grid-cards">
        <div class="card stat"><div class="stat-label">字段总数</div><div class="stat-value">${AP.fmtCount(cov.columns)}</div><div class="stat-hint">${AP.fmtCount(cov.tables)} 张表</div></div>
        <div class="card stat"><div class="stat-label">有中文说明</div><div class="stat-value">${AP.fmtCount(cov.documented_columns)}</div><div class="stat-hint">覆盖率 ${cov.columns ? Math.round(100 * cov.documented_columns / cov.columns) : 0}%</div></div>
        <div class="card stat"><div class="stat-label">已人工核对</div><div class="stat-value">${AP.fmtCount(cov.verified_columns)}</div><div class="stat-hint">只有用户确认才会进入此状态</div></div>
        <div class="card stat"><div class="stat-label">AI 初稿待核对</div><div class="stat-value">${AP.fmtCount(cov.ai_draft_columns)}</div><div class="stat-hint">批量导入的草稿</div></div>
        <div class="card stat"><div class="stat-label">待补充</div><div class="stat-value">${AP.fmtCount(cov.todo_columns)}</div><div class="stat-hint">还没有中文说明</div></div>
      </div>
      <div class="card panel" style="margin-top:14px">
        <div class="section-head">
          <div><h3 class="section-title">说明的四个状态</h3><div class="section-sub">官方原文来自 RPFM schema；中文释义只有「AI 初稿待核对」「已人工核对」两种人工/辅助状态；没有内容的是「待补充」。字典源文件进 git，可 diff。</div></div>
          <div class="toolbar">
            <button class="btn" data-nav="tables">按表浏览</button>
            <button class="btn btn-primary" id="dict-import-open">批量导入 AI 草稿</button>
          </div>
        </div>
        <div class="source-line"><span class="doc-badge doc-official">官方原文</span><span class="doc-badge doc-ai_draft">AI 初稿待核对</span><span class="doc-badge doc-verified">已人工核对</span><span class="doc-badge doc-todo">待补充</span></div>
      </div>
      <div class="toolbar" style="margin-top:18px">
        <input id="dict-table-search" class="input" placeholder="按表名搜索，进入某张表编辑字典…" autocomplete="off">
        <span class="spacer"></span><span id="dict-table-total" class="muted small"></span>
      </div>
      <div id="dict-table-list"></div>`;
    const input = root.querySelector('#dict-table-search');
    input.value = S.dictionaryList.q || '';
    input.addEventListener('input', AP.debounce(() => {
      S.dictionaryList.q = input.value.trim();
      loadDictionaryTableList(root, true);
    }, 250));
    const importBtn = root.querySelector('#dict-import-open');
    if (importBtn) importBtn.addEventListener('click', () => openDictionaryImportModal());
    const holder = root.querySelector('#dict-table-list');
    await loadDictionaryTableList(root, true);
  };

  async function loadDictionaryTableList(root, reset) {
    const st = S.dictionaryList;
    if (st.loading) return;
    st.loading = true;
    if (reset) { st.offset = 0; st.items = []; }
    const holder = root.querySelector('#dict-table-list');
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载中…</div>';
    try {
      const data = await AP.get('/api/tables' + AP.query({ q: st.q, limit: 100, offset: st.offset }));
      st.total = data.total;
      st.items = st.items.concat(data.items);
      st.offset = st.items.length;
      renderDictionaryTableList(root, holder);
      const total = root.querySelector('#dict-table-total');
      if (total) total.textContent = `${AP.fmtCount(st.total)} 张表`;
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      st.loading = false;
    }
  }

  function renderDictionaryTableList(root, holder) {
    const st = S.dictionaryList;
    const rows = st.items.map((t) => `
      <tr class="clickable" data-open-table="${esc(t.name)}" data-open-tab="dictionary">
        <td><div class="mono">${esc(t.name)}</div>${t.error ? `<div class="small danger">${esc(t.error)}</div>` : ''}</td>
        <td class="num">${AP.fmtCount(t.rows)}</td>
        <td>${t.schema_known ? AP.coverageHtml(t.coverage) : '<span class="doc-badge doc-todo">schema 缺失，仅表级说明</span>'}</td>
      </tr>`).join('');
    holder.innerHTML = `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>表</th><th class="num">生效行</th><th>数据字典覆盖</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="muted">没有匹配的表。</td></tr>'}</tbody>
    </table></div>
    ${st.items.length < st.total ? '<div style="margin-top:12px"><button class="btn" id="dict-table-load-more">加载更多</button></div>' : ''}`;
    const more = holder.querySelector('#dict-table-load-more');
    if (more) more.addEventListener('click', () => loadDictionaryTableList(root, false));
  }

  // ---------- 表详情内的字典标签页 ----------

  function draftFromMerged(merged, table) {
    const draft = { table, domain: merged.table.domain || '', table_doc: {}, columns: {} };
    ['name_zh', 'name_en', 'description_zh', 'description_en'].forEach((key) => {
      draft.table_doc[key] = AP.copyDoc(merged.table[key]);
    });
    (merged.columns || []).forEach((col) => {
      draft.columns[col.name] = {
        name_zh: AP.copyDoc(col.name_zh),
        description_zh: AP.copyDoc(col.description_zh),
        description_en: AP.copyDoc(col.description_en),
        values: (col.values || []).map((v) => ({
          value: v.value, zh: AP.copyDoc(v.zh), en: AP.copyDoc(v.en),
        })),
      };
    });
    return draft;
  }

  function payloadFromDraft(draft) {
    const payload = {
      table: draft.table, domain: draft.domain || '',
      table_doc: {}, columns: {},
    };
    Object.keys(draft.table_doc || {}).forEach((key) => {
      payload.table_doc[key] = AP.copyDoc(draft.table_doc[key]);
    });
    Object.entries(draft.columns || {}).forEach(([name, col]) => {
      payload.columns[name] = {
        name_zh: AP.copyDoc(col.name_zh),
        description_zh: AP.copyDoc(col.description_zh),
        description_en: AP.copyDoc(col.description_en),
        values: (col.values || []).map((v) => ({
          value: v.value, zh: AP.copyDoc(v.zh), en: AP.copyDoc(v.en),
        })),
      };
    });
    return payload;
  }

  function statusSelectAttr(status, attrs) {
    return `<select class="input" ${attrs}>${['todo', 'ai_draft', 'verified'].map((s) =>
      `<option value="${s}" ${s === status ? 'selected' : ''}>${esc(AP.DOC_LABEL[s])}</option>`).join('')}</select>`;
  }

  function docFieldHtml(label, doc, baseAttrs, multiline) {
    const value = doc && doc.text ? doc.text : '';
    const status = doc && doc.status ? doc.status : 'todo';
    const input = multiline
      ? `<textarea class="input" ${baseAttrs} data-doc-part="text">${esc(value)}</textarea>`
      : `<input class="input" ${baseAttrs} data-doc-part="text" value="${esc(value)}" autocomplete="off">`;
    return `<div class="doc-field">
      <div class="doc-label">${esc(label)}</div>
      <div class="doc-edit">${input}${statusSelectAttr(status, `${baseAttrs} data-doc-part="status"`)}</div>
    </div>`;
  }

  function columnDot(doc) {
    if (!doc || !(doc.text || '').trim()) return '';
    if (doc.status === 'verified') return 'verified';
    if (doc.status === 'ai_draft') return 'ai_draft';
    return 'documented';
  }

  function columnListItemsHtml(dict) {
    const filter = (dict.filter || '').toLowerCase();
    const cols = (dict.merged.columns || []).filter((c) => !filter || c.name.toLowerCase().includes(filter));
    if (!cols.length) return '<div class="muted small" style="padding:10px">没有匹配的字段。</div>';
    return cols.map((c) => {
      const draft = dict.draft.columns[c.name] || {};
      const dot = columnDot(draft.description_zh);
      return `<button class="dict-col ${c.name === dict.selectedColumn ? 'active' : ''}" data-dict-select="${esc(c.name)}" title="${esc(c.name)}">
        <span class="dict-col-name">${esc(c.name)}</span><span class="dict-col-dot ${dot}"></span>
      </button>`;
    }).join('');
  }

  function valueTableHtml(colDraft, colName) {
    const values = colDraft.values || [];
    if (!values.length) {
      return '<div class="muted small" style="padding:8px 0">还没有值域说明。可以点「读取数据中实测值」，或手动添加。</div>';
    }
    const rows = values.map((v, idx) => `<tr>
      <td><input class="input mono" data-value-col="${esc(colName)}" data-value-idx="${idx}" data-value-part="value" value="${esc(v.value || '')}" autocomplete="off"></td>
      <td><input class="input" data-value-col="${esc(colName)}" data-value-idx="${idx}" data-value-part="zh.text" value="${esc((v.zh && v.zh.text) || '')}" autocomplete="off"></td>
      <td>${statusSelectAttr((v.zh && v.zh.status) || 'todo', `data-value-col="${esc(colName)}" data-value-idx="${idx}" data-value-part="zh.status"`)}</td>
      <td><input class="input" data-value-col="${esc(colName)}" data-value-idx="${idx}" data-value-part="en.text" value="${esc((v.en && v.en.text) || '')}" autocomplete="off"></td>
      <td>${statusSelectAttr((v.en && v.en.status) || 'todo', `data-value-col="${esc(colName)}" data-value-idx="${idx}" data-value-part="en.status"`)}</td>
      <td class="value-actions"><button class="btn btn-sm btn-ghost" data-dict-action="remove-value" data-value-idx="${idx}" title="删除这个值">×</button></td>
    </tr>`).join('');
    return `<div class="table-wrap"><table class="value-table">
      <thead><tr><th>值</th><th>中文含义</th><th>中文状态</th><th>英文含义</th><th>英文状态</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  function editorHtml(dict) {
    const name = dict.selectedColumn;
    if (!name) return '<div class="empty-state"><div class="empty-text">选择左侧字段开始编辑说明。</div></div>';
    const info = (dict.merged.columns || []).find((c) => c.name === name);
    if (!info) return '<div class="empty-state">字段不存在。</div>';
    const colDraft = dict.draft.columns[name] || {};
    const tech = [];
    tech.push(`<span class="tag">${esc(info.field_type || '未知类型')}</span>`);
    if (info.is_key) tech.push('<span class="tag schema">主键</span>');
    if (info.default_value !== null && info.default_value !== undefined) tech.push(`<span class="tag">默认 ${esc(info.default_value)}</span>`);
    if (info.is_reference) tech.push(`<span class="tag">引用 ${esc(info.is_reference.table)}.${esc(info.is_reference.column)}</span>`);
    if (info.lookup) tech.push(`<span class="tag">lookup ${esc(info.lookup)}</span>`);
    if (info.unused) tech.push('<span class="tag modified">unused</span>');
    if (info.is_filename) tech.push('<span class="tag">文件路径</span>');
    const schemaDesc = info.schema_description && info.schema_description.text
      ? `<div class="schema-description"><span class="doc-badge doc-official" style="margin-right:6px">官方原文</span>${esc(info.schema_description.text)}</div>`
      : '<div class="faint small" style="margin-top:9px">RPFM schema 没有这个字段的英文说明。</div>';
    return `<div class="section-head">
        <div><h3 class="section-title mono">${esc(name)}</h3><div class="col-tech" style="margin-bottom:0">${tech.join('')}</div></div>
      </div>
      ${schemaDesc}
      <div class="doc-grid" style="margin-top:12px">
        ${docFieldHtml('中文名', colDraft.name_zh, 'data-col-doc="name_zh"', false)}
        ${docFieldHtml('中文说明', colDraft.description_zh, 'data-col-doc="description_zh"', true)}
        ${docFieldHtml('英文说明（补充）', colDraft.description_en, 'data-col-doc="description_en"', true)}
      </div>
      <div class="divider"></div>
      <div class="section-head">
        <div><h3 class="section-title">值域说明</h3><div class="section-sub">每个值都要有中英文含义。读取实测值会只读取当前快照中生效行里的值。</div></div>
        <div class="toolbar" style="margin-bottom:0">
          <button class="btn btn-sm" data-dict-action="observe">读取数据中实测值</button>
          <button class="btn btn-sm" data-dict-action="add-value">添加手动值</button>
        </div>
      </div>
      <div id="dict-values-wrap">${valueTableHtml(colDraft, name)}</div>`;
  }

  function coverageDomHtml(cov) {
    return AP.coverageHtml(cov);
  }

  function renderDictionaryChrome(container, detail) {
    const dict = S.dictionary;
    const merged = dict.merged;
    const cols = merged.columns || [];
    const coverage = dict.coverage || (S.tableDetail ? S.tableDetail.coverage : null);
    container.innerHTML = `
      <div class="card panel">
        <div class="section-head">
          <div><h3 class="section-title">表级说明</h3><div class="section-sub">这里编辑的是数据字典；它的源文件在 workbench/meta/dictionary。schema 的英文原文来自 RPFM，只读。</div></div>
          <div id="dict-coverage">${coverage ? coverageDomHtml(coverage) : ''}</div>
        </div>
        <div class="form-grid">
          <div class="field"><label class="field-label">所属领域（如：兵种 / 建筑 / 技能）</label>
            <input class="input" id="dict-domain" data-domain="1" value="${esc(dict.draft.domain || '')}" autocomplete="off">
          </div>
          <div></div>
          ${docFieldHtml('表中文名', dict.draft.table_doc.name_zh, 'data-table-doc="name_zh"', false)}
          ${docFieldHtml('表英文名', dict.draft.table_doc.name_en, 'data-table-doc="name_en"', false)}
          <div style="grid-column:1/-1">${docFieldHtml('表中文说明', dict.draft.table_doc.description_zh, 'data-table-doc="description_zh"', true)}</div>
          <div style="grid-column:1/-1">${docFieldHtml('表英文说明', dict.draft.table_doc.description_en, 'data-table-doc="description_en"', true)}</div>
        </div>
      </div>
      <div class="dict-layout" style="margin-top:14px">
        <div class="card panel dict-columns">
          <div class="section-head" style="margin-bottom:6px"><div><h3 class="section-title">字段</h3><div class="section-sub">${AP.fmtCount(cols.length)} 个</div></div></div>
          <input class="input" id="dict-col-filter" placeholder="筛选字段名…" value="${esc(dict.filter || '')}" autocomplete="off">
          <div class="dict-col-list" id="dict-col-list"></div>
        </div>
        <div class="card panel dict-editor" id="dict-editor"></div>
      </div>
      <div class="dict-savebar">
        <span class="dirty-dot" id="dict-dirty">${dict.dirty ? '有未保存修改' : '已保存'}</span>
        <div class="toolbar" style="margin:0">
          <button class="btn btn-ghost" data-dict-action="reload">放弃修改并重载</button>
          <button class="btn btn-primary" data-dict-action="save" id="dict-save">保存数据字典</button>
        </div>
      </div>`;
    const list = container.querySelector('#dict-col-list');
    const editor = container.querySelector('#dict-editor');
    if (list) list.innerHTML = columnListItemsHtml(dict);
    if (editor) editor.innerHTML = editorHtml(dict);
    updateDirtyDom(container);
  }

  function updateDirtyDom(container) {
    const el = container.querySelector('#dict-dirty');
    if (!el) return;
    if (S.dictionary) {
      el.textContent = S.dictionary.dirty ? '有未保存修改' : '已保存';
    }
  }

  function updateColumnListDom(container) {
    const list = container.querySelector('#dict-col-list');
    if (list && S.dictionary) list.innerHTML = columnListItemsHtml(S.dictionary);
  }

  function updateEditorDom(container) {
    const editor = container.querySelector('#dict-editor');
    if (editor && S.dictionary) editor.innerHTML = editorHtml(S.dictionary);
  }

  function updateCoverageDom(container) {
    const el = container.querySelector('#dict-coverage');
    if (!el) return;
    let cov = S.dictionary && S.dictionary.coverage;
    if (!cov && S.tableDetail) cov = S.tableDetail.coverage;
    if (cov) el.innerHTML = coverageDomHtml(cov);
  }

  function applyObservation(dict, colName, values) {
    const col = dict.draft.columns[colName];
    if (!col) return 0;
    const existing = new Set((col.values || []).map((v) => String(v.value)));
    let added = 0;
    (values || []).forEach((item) => {
      const v = String(item.value);
      if (!existing.has(v)) {
        existing.add(v);
        col.values.push({ value: v, zh: AP.emptyDoc(), en: AP.emptyDoc() });
        added++;
      }
    });
    return added;
  }

  function updateDraftFromEvent(ev) {
    const t = ev.target;
    if (!S.dictionary) return false;
    if (t.id === 'dict-col-filter') {
      S.dictionary.filter = t.value;
      updateColumnListDom(ev.currentTarget);
      return false;
    }
    const dict = S.dictionary;
    let changed = false;
    if (t.dataset.domain !== undefined) {
      dict.draft.domain = t.value;
      changed = true;
    } else if (t.dataset.tableDoc) {
      const key = t.dataset.tableDoc;
      const part = t.dataset.docPart || 'text';
      if (!dict.draft.table_doc[key]) dict.draft.table_doc[key] = AP.emptyDoc();
      dict.draft.table_doc[key][part] = t.value;
      changed = true;
    } else if (t.dataset.colDoc) {
      const name = dict.selectedColumn;
      if (!name) return false;
      const key = t.dataset.colDoc;
      const part = t.dataset.docPart || 'text';
      if (!dict.draft.columns[name]) dict.draft.columns[name] = {};
      if (!dict.draft.columns[name][key]) dict.draft.columns[name][key] = AP.emptyDoc();
      dict.draft.columns[name][key][part] = t.value;
      changed = true;
    } else if (t.dataset.valueCol) {
      const name = t.dataset.valueCol;
      const idx = Number(t.dataset.valueIdx);
      const part = t.dataset.valuePart || 'value';
      const col = dict.draft.columns[name];
      const item = col && col.values ? col.values[idx] : null;
      if (item) {
        if (part === 'value') item.value = t.value;
        else if (part === 'zh.text') item.zh.text = t.value;
        else if (part === 'zh.status') item.zh.status = t.value;
        else if (part === 'en.text') item.en.text = t.value;
        else if (part === 'en.status') item.en.status = t.value;
        changed = true;
      }
    }
    if (changed) {
      dict.dirty = true;
      updateDirtyDom(ev.currentTarget);
      if (t.dataset.colDoc) updateColumnListDom(ev.currentTarget);
      if (t.dataset.valueCol) {
        // 值域编辑只改变当前字段，不重建表格以免丢焦点。
      }
    }
    return changed;
  }

  async function dictionaryAction(ev, detail, container) {
    const btn = ev.target.closest('[data-dict-action], [data-dict-select]');
    if (!btn) return;
    if (btn.hasAttribute('data-dict-select')) {
      if (!S.dictionary) return;
      S.dictionary.selectedColumn = btn.dataset.dictSelect;
      updateColumnListDom(container);
      updateEditorDom(container);
      return;
    }
    const action = btn.dataset.dictAction;
    const dict = S.dictionary;
    if (!dict) return;
    if (action === 'save') {
      await saveDictionary(detail, container, btn);
    } else if (action === 'reload') {
      if (dict.dirty && !window.confirm('放弃未保存的修改并重新加载吗？')) return;
      S.dictionary = null;
      AP.renderDictionaryTab(container, detail);
    } else if (action === 'add-value') {
      if (!dict.selectedColumn) return;
      const col = dict.draft.columns[dict.selectedColumn];
      if (!col) return;
      if (!col.values) col.values = [];
      col.values.push({ value: '', zh: AP.emptyDoc(), en: AP.emptyDoc() });
      dict.dirty = true;
      updateDirtyDom(container);
      updateEditorDom(container);
    } else if (action === 'remove-value') {
      const idx = Number(btn.dataset.valueIdx);
      if (!dict.selectedColumn) return;
      const col = dict.draft.columns[dict.selectedColumn];
      if (col && col.values && idx >= 0 && idx < col.values.length) {
        col.values.splice(idx, 1);
        dict.dirty = true;
        updateDirtyDom(container);
        updateEditorDom(container);
      }
    } else if (action === 'observe') {
      if (!dict.selectedColumn) return;
      btn.disabled = true;
      try {
        const data = await AP.get('/api/table/column-values' + AP.query({
          name: detail.name, column: dict.selectedColumn, limit: 500,
        }));
        const added = applyObservation(dict, dict.selectedColumn, data.values || []);
        if (added) {
          dict.dirty = true;
          updateDirtyDom(container);
          updateEditorDom(container);
          AP.toast(`已加入 ${added} 个实测值，请填写中英文含义`, 'success');
        } else {
          AP.toast('没有发现新的实测值');
        }
      } catch (e) {
        AP.toast(e.message, 'error');
      } finally {
        btn.disabled = false;
      }
    }
  }

  async function saveDictionary(detail, container, btn) {
    const dict = S.dictionary;
    if (!dict || dict.saving) return;
    dict.saving = true;
    if (btn) btn.disabled = true;
    try {
      const resp = await AP.put('/api/dictionary/' + AP.enc(detail.name), payloadFromDraft(dict.draft));
      const merged = resp.dictionary;
      const selected = dict.selectedColumn;
      const filter = dict.filter || '';
      S.dictionary = {
        table: detail.name, merged,
        draft: draftFromMerged(merged, detail.name),
        selectedColumn: (merged.columns || []).some((c) => c.name === selected) ? selected : ((merged.columns || [])[0] || {}).name || null,
        dirty: false, saving: false, filter,
        coverage: resp.coverage,
      };
      if (S.tableDetail) {
        S.tableDetail.dictionary = merged;
        S.tableDetail.coverage = resp.coverage;
      }
      updateCoverageDom(container);
      updateColumnListDom(container);
      updateEditorDom(container);
      updateDirtyDom(container);
      AP.toast('数据字典已保存', 'success');
    } catch (e) {
      AP.toast(e.message, 'error');
    } finally {
      if (S.dictionary) S.dictionary.saving = false;
      if (btn) btn.disabled = false;
    }
  }

  AP.renderDictionaryTab = function renderDictionaryTab(container, detail) {
    if (!S.dictionary || S.dictionary.table !== detail.name) {
      const merged = detail.dictionary;
      S.dictionary = {
        table: detail.name, merged,
        draft: draftFromMerged(merged, detail.name),
        selectedColumn: ((merged.columns || [])[0] || {}).name || null,
        dirty: false, saving: false, filter: '',
        coverage: detail.coverage,
      };
    }
    renderDictionaryChrome(container, detail);
    if (container._dictInputHandler) container.removeEventListener('input', container._dictInputHandler);
    if (container._dictChangeHandler) container.removeEventListener('change', container._dictChangeHandler);
    if (container._dictClickHandler) container.removeEventListener('click', container._dictClickHandler);
    const inputHandler = (ev) => updateDraftFromEvent(ev);
    const clickHandler = (ev) => { dictionaryAction(ev, detail, container).catch((e) => AP.toast(e.message, 'error')); };
    container._dictInputHandler = inputHandler;
    container._dictChangeHandler = inputHandler;
    container._dictClickHandler = clickHandler;
    container.addEventListener('input', inputHandler);
    container.addEventListener('change', inputHandler);
    container.addEventListener('click', clickHandler);
  };

  AP.dictionaryDraftFromMerged = draftFromMerged;
})();
