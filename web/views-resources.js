(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  const TYPE_LABELS = {
    all: '全部资源', ui: 'UI 资源', texture: '贴图', model: '模型', script: '脚本',
    text: '文本', audio: '音频', video: '视频', other: '其他',
  };

  function state() {
    if (!S.resources) S.resources = { q: '', type: '', items: [], total: 0, offset: 0, loading: false };
    return S.resources;
  }

  function bytesToBase64(bytes) {
    let binary = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  function textToBase64(text) {
    return bytesToBase64(new TextEncoder().encode(text));
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const text = String(reader.result || '');
        const comma = text.indexOf(',');
        resolve(comma >= 0 ? text.slice(comma + 1) : text);
      };
      reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
      reader.readAsDataURL(file);
    });
  }

  function editTargetHtml() {
    const session = S.session || {};
    if (session.edit_ready) {
      const layer = (session.layers || []).find((item) => item.id === session.current_layer_id);
      return `<span class="faint small">编辑目标：${esc(session.project ? session.project.name : session.open_project_id)} · ${esc(layer ? layer.name : '当前编辑层')}</span>`;
    }
    const reason = (session.blocking_reasons || []).join('；');
    return `<span class="faint small">只读查看：请先在工程页打开工程并选择编辑层${reason ? '（' + esc(reason) + '）' : ''}</span><button class="btn btn-sm" data-nav="projects">去工程页</button>`;
  }

  async function currentEditSession() {
    const session = await AP.refreshProjectSession();
    if (!session || !session.edit_ready) throw new Error('当前没有可用编辑层，请先在工程页打开工程并选择当前编辑层');
    return session;
  }

  async function writeFile(path, operation, contentBase64, name) {
    const session = await currentEditSession();
    return AP.post('/api/project/file-changes', {
      project_id: session.open_project_id,
      layer_id: session.current_layer_id,
      files: [{ path, operation, content_base64: contentBase64 }],
      operation: {
        name: name || (operation === 'delete' ? '移除工程文件改动' : '资源文件修改'),
        kind: 'file_changes',
        source_detail: '资源页',
      },
    });
  }

  async function afterWrite(modal, message, reopenPath) {
    if (modal) modal.close();
    AP.toast(message, 'success', { ms: 7000 });
    await AP.refreshProjectSession();
    await AP.renderView();
    if (reopenPath) AP.resourceViews.openResourceModal(reopenPath);
  }

  V.resources = async (root) => {
    try { await AP.refreshProjectSession(); } catch (_) { /* keep current session */ }
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('资源', '资源文件', '');
      const noSnapshot = AP.dataViews && AP.dataViews.noSnapshotHtml
        ? AP.dataViews.noSnapshotHtml()
        : '<div class="empty-state">还没有数据快照，请先导入快照。</div>';
      root.innerHTML = noSnapshot;
      return;
    }
    AP.setHeader('资源', '资源文件', '');
    const st = state();
    const typeOptions = Object.entries(TYPE_LABELS).map(([key, label]) => (
      `<option value="${key}" ${key === (st.type || 'all') ? 'selected' : ''}>${esc(label)}</option>`
    )).join('');
    root.innerHTML = `
      <div class="toolbar">
        <input id="res-search" class="input" placeholder="按路径搜索资源…" autocomplete="off">
        <select id="res-type" class="input" style="max-width:180px">${typeOptions}</select>
        <button class="btn" id="res-add">添加资源</button>
        <span class="spacer"></span>
        <span id="res-total" class="muted small"></span>
        ${editTargetHtml()}
      </div>
      <div class="faint small" style="margin-bottom:8px">DB 表和 loc 仍分别在「数据表」「本地化」编辑；这里处理 UI、脚本、贴图、模型和其他资源文件。资源改动会进入当前工程当前编辑层，并随工程导出。</div>
      <div id="res-list"></div>`;
    const search = root.querySelector('#res-search');
    const typeSelect = root.querySelector('#res-type');
    search.value = st.q || '';
    search.addEventListener('input', AP.debounce(() => {
      st.q = search.value.trim();
      loadResourceList(root, true);
    }, 250));
    typeSelect.addEventListener('change', () => {
      st.type = typeSelect.value;
      loadResourceList(root, true);
    });
    root.querySelector('#res-add').addEventListener('click', () => openAddResourceModal());
    root.querySelector('#res-list').addEventListener('click', (ev) => {
      const more = ev.target.closest('#res-load-more');
      if (more) { loadResourceList(root, false); return; }
      const row = ev.target.closest('tr[data-res-path]');
      if (row) openResourceModal(row.dataset.resPath);
    });
    await loadResourceList(root, true);
  };

  async function loadResourceList(root, reset) {
    const st = state();
    if (st.loading) return;
    st.loading = true;
    if (reset) { st.offset = 0; st.items = []; }
    const holder = root.querySelector('#res-list');
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载中…</div>';
    try {
      const data = await AP.get('/api/resources' + AP.query({
        q: st.q, type: st.type || 'all', limit: 100, offset: st.offset,
      }));
      st.total = data.total || 0;
      st.items = st.items.concat(data.items || []);
      st.offset = st.items.length;
      if (holder) renderResourceList(holder);
      const total = root.querySelector('#res-total');
      if (total) total.textContent = `${AP.fmtCount(st.total)} 个资源`;
      updateTypeOptions(root, data.type_counts || {}, data.total || 0, st.type || 'all');
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      st.loading = false;
    }
  }

  function updateTypeOptions(root, counts, total, selected) {
    const select = root.querySelector('#res-type');
    if (!select) return;
    const sum = Object.values(counts).reduce((a, b) => a + (b || 0), 0);
    for (const option of Array.from(select.options)) {
      const key = option.value;
      const count = key === 'all' ? sum : (counts[key] || 0);
      option.textContent = `${TYPE_LABELS[key] || key}${count ? '（' + AP.fmtCount(count) + '）' : ''}`;
    }
    select.value = selected || 'all';
  }

  function renderResourceList(holder) {
    const st = state();
    const rows = st.items.map((item) => {
      const type = item.type || { key: 'other', label: '其他' };
      return `<tr class="clickable" data-res-path="${esc(item.path)}">
        <td class="mono small" style="max-width:560px;word-break:break-all">${esc(item.path)}</td>
        <td><span class="tag">${esc(type.label || type.key || '其他')}</span></td>
        <td class="num">${esc(AP.fmtBytes(item.size || 0))}</td>
        <td>${AP.renderSource(item.source)}</td>
      </tr>`;
    }).join('');
    holder.innerHTML = `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>资源路径</th><th>类型</th><th>大小</th><th>来源</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="4" class="muted">没有匹配的资源。</td></tr>'}</tbody>
    </table></div>
    ${st.items.length < st.total ? '<div style="margin-top:12px"><button class="btn" id="res-load-more">加载更多</button></div>' : ''}`;
  }

  async function openResourceModal(path) {
    const modal = AP.showModal({
      title: '资源预览', subtitle: path, wide: true,
      html: '<div class="empty-state">读取资源…</div>',
    });
    try {
      const [data] = await Promise.all([
        AP.get('/api/resource?path=' + AP.enc(path)),
        AP.refreshProjectSession().catch(() => S.session || {}),
      ]);
      const session = S.session || {};
      const editReady = !!(session.edit_ready && session.open_project_id);
      let uiTool = null;
      if (data.ui_layout) {
        try { uiTool = await AP.get('/api/ui/status'); } catch (e) { uiTool = { available: false, reason: e.message || '无法读取 UI 工具状态' }; }
      }
      const type = data.type || { label: '' };
      const source = data.source;
      let previewHtml = '';
      let editHtml = '';
      if (data.image) {
        const dims = data.width && data.height ? `${data.width} × ${data.height}` : '';
        previewHtml = `<div class="card panel" style="text-align:center;padding:12px">
          <img src="${data.image}" alt="${esc(path)}" style="max-width:100%;max-height:480px;image-rendering:auto">
          ${dims ? `<div class="faint small" style="margin-top:6px">${esc(dims)}${data.preview_width ? ' · 预览 ' + data.preview_width + ' × ' + data.preview_height : ''}</div>` : ''}
        </div>`;
        if (editReady) {
          editHtml = `<div class="card panel"><div class="section-title" style="margin-bottom:6px">替换贴图</div>
            <input type="file" id="res-replace-file" class="input">
            <div style="margin-top:8px"><button class="btn btn-primary" id="res-replace-save">保存为工程替换</button></div>
            <div class="faint small" style="margin-top:6px">需要外部编辑贴图后上传；保存后进入当前工程当前编辑层。</div>
          </div>`;
        }
      } else if (data.text !== undefined) {
        previewHtml = `<div class="card panel"><textarea id="res-text" class="input mono" style="min-height:320px;width:100%" ${editReady ? '' : 'readonly'}>${esc(data.text)}</textarea>
          ${data.truncated ? '<div class="notice warn" style="margin-top:6px">文本较大，预览只显示前一部分；保存前请确认完整内容。</div>' : ''}
        </div>`;
        if (editReady) {
          editHtml = `<div class="card panel" style="margin-top:10px"><button class="btn btn-primary" id="res-text-save">保存文本到当前工程</button>
            <span class="faint small" style="margin-left:8px">写入当前工程当前编辑层，随工程导出。</span></div>`;
        }
      } else if (data.preview_error) {
        previewHtml = `<div class="notice error">${esc(data.preview_error)}</div>`;
      } else if (data.binary) {
        previewHtml = `<div class="notice">${data.ui_binary ? 'UI 二进制文件。' : data.model_binary ? '模型二进制文件。' : '二进制资源。'}当前没有内嵌预览，可下载后用外部工具查看/修改。</div>
          ${data.hex_preview ? `<details class="small"><summary class="muted" style="cursor:pointer">前 256 字节</summary><pre class="mono small" style="white-space:pre-wrap;word-break:break-all">${esc(data.hex_preview)}</pre></details>` : ''}`;
        if (editReady) {
          editHtml = `<div class="card panel" style="margin-top:10px"><div class="section-title" style="margin-bottom:6px">替换文件</div>
            <input type="file" id="res-replace-file" class="input">
            <div style="margin-top:8px"><button class="btn btn-primary" id="res-replace-save">保存为工程替换</button></div>
          </div>`;
        }
      }
      if (!editReady) {
        editHtml += `<div class="notice warn" style="margin-top:10px">当前没有可用编辑层，只能查看/下载。请先在工程页打开工程并选择当前编辑层。</div>`;
      }
      let uiEditHtml = '';
      if (data.ui_layout) {
        if (!editReady) {
          uiEditHtml = '<div class="notice" style="margin-top:10px">当前没有可用编辑层，不能保存 UI 布局修改。</div>';
        } else if (uiTool && uiTool.available) {
          uiEditHtml = `<div class="card panel" style="margin-top:10px">
            <div class="section-title" style="margin-bottom:6px">UI 布局编辑（twuiplug）</div>
            <button class="btn btn-primary" id="res-edit-ui">编辑 UI 布局（.ui ↔ XML）</button>
            <div class="faint small" style="margin-top:6px">用 twuiplug 将 .ui 转成 XML，编辑后转回 .ui 并写入当前工程当前编辑层，随工程导出。</div>
          </div>`;
        } else {
          uiEditHtml = `<div class="notice warn" style="margin-top:10px">UI 布局编辑需要 Java 和 twuiplug：${esc((uiTool && uiTool.reason) || '工具不可用')}。可以在「设置」配置 java_exe 与 twuiplug 目录；也可以用下方「替换文件」上传外部工具改好的 .ui。</div>`;
        }
      }
      if (source && source.kind === 'project' && editReady) {
        editHtml += `<div class="card panel" style="margin-top:10px">
          <div class="section-title" style="margin-bottom:6px">撤销工程修改</div>
          <div class="faint small" style="margin-bottom:8px">移除这个路径在工程里的修改；如果原版/加载层有同名文件，会回到原文件；如果是工程新增文件，会从工程导出中消失。</div>
          <button class="btn btn-danger" id="res-remove-change">从工程移除这个改动</button>
        </div>`;
      }
      modal.body.innerHTML = `
        <div class="card panel" style="margin-bottom:10px">
          <div class="kv"><div class="kv-key">路径</div><div class="kv-val mono" style="word-break:break-all">${esc(data.path)}</div></div>
          <div class="kv"><div class="kv-key">类型</div><div class="kv-val">${esc(type.label || type.key || '')}</div></div>
          <div class="kv"><div class="kv-key">大小</div><div class="kv-val">${esc(AP.fmtBytes(data.size || 0))}</div></div>
          <div class="kv"><div class="kv-key">来源</div><div class="kv-val">${AP.renderSource(source)}${data.operation && source && source.kind === 'project' ? ' <span class="tag modified">' + esc(data.operation) + '</span>' : ''}</div></div>
          <div style="margin-top:8px"><a class="btn btn-sm" href="/api/resource/raw?path=${encodeURIComponent(path)}" download>下载原始文件</a></div>
        </div>
        ${previewHtml}
        ${uiEditHtml}
        ${editHtml}`;
      const textSave = modal.body.querySelector('#res-text-save');
      if (textSave) {
        textSave.addEventListener('click', async () => {
          textSave.disabled = true;
          try {
            const text = modal.body.querySelector('#res-text').value;
            await writeFile(path, 'replace', textToBase64(text), `保存文本：${path}`);
            await afterWrite(modal, '文本已写入当前工程');
          } catch (e) {
            if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
          } finally { textSave.disabled = false; }
        });
      }
      const replaceSave = modal.body.querySelector('#res-replace-save');
      if (replaceSave) {
        replaceSave.addEventListener('click', async () => {
          replaceSave.disabled = true;
          try {
            const file = modal.body.querySelector('#res-replace-file').files[0];
            if (!file) throw new Error('请选择要替换的文件');
            const base64 = await fileToBase64(file);
            await writeFile(path, 'replace', base64, `替换资源：${path}`);
            await afterWrite(modal, '资源已写入当前工程');
          } catch (e) {
            if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
          } finally { replaceSave.disabled = false; }
        });
      }
      const editUiBtn = modal.body.querySelector('#res-edit-ui');
      if (editUiBtn) editUiBtn.addEventListener('click', () => { openUiXmlEditor(path); });
      const removeBtn = modal.body.querySelector('#res-remove-change');
      if (removeBtn) {
        removeBtn.addEventListener('click', async () => {
          removeBtn.disabled = true;
          try {
            await writeFile(path, 'delete', '', `移除工程文件改动：${path}`);
            await afterWrite(modal, '已从当前工程移除该文件改动');
          } catch (e) {
            if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
          } finally { removeBtn.disabled = false; }
        });
      }
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  async function openAddResourceModal() {
    try { await AP.refreshProjectSession(); } catch (_) {}
    const session = S.session || {};
    const editReady = !!(session.edit_ready && session.open_project_id);
    const modal = AP.showModal({
      title: '添加资源文件',
      subtitle: '上传文件到当前工程当前编辑层；导出时写入 pack',
      wide: true,
      html: `<div class="form-grid">
        <div class="field wide"><label class="field-label">资源路径</label><input id="res-add-path" class="input mono" placeholder="例如 models/xxx/xxx.variantmeshdefinition 或 ui/xxx.ui" autocomplete="off"></div>
        <div class="field wide"><label class="field-label">本地文件</label><input id="res-add-file" class="input" type="file"></div>
        <div class="field wide"><div class="field-hint">路径使用包内路径，斜杠会自动统一。DB 表、loc 和 *.rpfm_reserved 请分别在数据表/本地化页面处理。写入当前工程后随工程导出；同名路径会覆盖现有工程改动。</div></div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '添加到当前工程', primary: true,
          onClick: async (close) => {
            if (!editReady) throw new Error('当前没有可用编辑层，请先在工程页打开工程并选择当前编辑层');
            const pathInput = modal.body.querySelector('#res-add-path');
            const path = pathInput.value.trim();
            const file = modal.body.querySelector('#res-add-file').files[0];
            if (!path) throw new Error('请填写资源路径');
            if (!file) throw new Error('请选择本地文件');
            const base64 = await fileToBase64(file);
            await writeFile(path, 'add', base64, `添加资源：${path}`);
            close();
            AP.toast('资源已添加到当前工程', 'success', { ms: 7000 });
            await AP.refreshProjectSession();
            await AP.renderView();
            AP.resourceViews.openResourceModal(path);
          },
        },
      ],
    });
    if (!editReady) {
      AP.toast('当前没有可用编辑层，请先打开工程并选择编辑层', 'error');
    }
  }

  async function openUiXmlEditor(path) {
    const modal = AP.showModal({
      title: '编辑 UI 布局', subtitle: path, wide: true,
      html: '<div class="empty-state">使用 twuiplug 将 .ui 转为 XML…</div>',
    });
    try {
      const data = await AP.get('/api/ui/xml?path=' + AP.enc(path));
      modal.body.innerHTML = `<div class="notice" style="margin-bottom:8px">正在编辑 <span class="mono">${esc(path)}</span>。保存后 XML 会转回 .ui，并写入当前工程当前编辑层；编辑会随工程导出。</div>
        <textarea id="res-ui-xml" class="input mono" style="width:100%;min-height:480px" spellcheck="false">${esc(data.xml)}</textarea>
        <div class="toolbar" style="margin-top:10px;margin-bottom:0">
          <button class="btn btn-primary" id="res-ui-save">保存并转回 .ui</button>
          <button class="btn" id="res-ui-cancel">取消</button>
        </div>`;
      modal.body.querySelector('#res-ui-cancel').addEventListener('click', () => modal.close());
      const saveBtn = modal.body.querySelector('#res-ui-save');
      saveBtn.addEventListener('click', async () => {
        saveBtn.disabled = true;
        try {
          const xml = modal.body.querySelector('#res-ui-xml').value;
          await AP.post('/api/ui/save', { path, xml });
          modal.close();
          AP.toast('UI 布局已写入当前工程', 'success', { ms: 7000 });
          await AP.refreshProjectSession();
          await AP.renderView();
          AP.resourceViews.openResourceModal(path);
        } catch (e) {
          if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
        } finally {
          saveBtn.disabled = false;
        }
      });
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  AP.resourceViews = { openResourceModal, openAddResourceModal, openUiXmlEditor };
})();
