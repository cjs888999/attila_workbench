(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  function mergeState() {
    if (!S.packMerge) {
      S.packMerge = { paths: [], outputName: '', result: null, busy: false };
    }
    return S.packMerge;
  }

  function pad2(value) {
    return String(value).padStart(2, '0');
  }

  function defaultOutputName() {
    const d = new Date();
    return `merged_${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}_${pad2(d.getHours())}${pad2(d.getMinutes())}${pad2(d.getSeconds())}.pack`;
  }

  function packListHtml(st) {
    if (!st.paths.length) {
      return '<div class="empty-state">还没有选择 pack。点击「添加 pack…」从任意路径选择 `.pack`，可以重复添加多个。</div>';
    }
    const rows = st.paths.map((item, index) => {
      const last = index === st.paths.length - 1;
      return `<tr>
        <td class="mono small">${index + 1}${last ? ' <span class="tag modified">最后覆盖</span>' : ''}</td>
        <td><span class="tag">${esc(item.name)}</span><div class="faint small">${item.db_tables.length} 张表 / ${item.db_file_count} DB 文件</div></td>
        <td class="mono small" style="word-break:break-word">${esc(item.path)}</td>
        <td class="small">${item.loc_file_count} loc / ${item.resource_file_count} 其他资源</td>
        <td class="small">${AP.fmtBytes(item.size)}</td>
        <td><span style="display:inline-flex;gap:4px;flex-wrap:wrap">
          <button class="btn btn-sm btn-ghost" data-pm-action="up" data-pm-index="${index}" ${index === 0 ? 'disabled' : ''} title="上移">↑</button>
          <button class="btn btn-sm btn-ghost" data-pm-action="down" data-pm-index="${index}" ${last ? 'disabled' : ''} title="下移">↓</button>
          <button class="btn btn-sm btn-danger" data-pm-action="remove" data-pm-index="${index}">移除</button>
        </span></td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>顺序</th><th>文件</th><th>来源路径</th><th>内容</th><th>大小</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  function resultHtml(st) {
    const r = st.result;
    if (!r) return '';
    const warnings = (r.warnings || []).map((text) => `<div class="notice warn" style="margin-bottom:8px">${esc(text)}</div>`).join('');
    return `<div class="card panel" style="margin-top:14px">
      <div class="section-head">
        <div><h3 class="section-title">合并完成</h3><div class="section-sub">输出文件在工作区导出目录的 merged 子目录中。</div></div>
      </div>
      <div class="kv-grid">
        <div class="kv"><div class="kv-key">输出文件</div><div class="kv-val mono" style="word-break:break-all">${esc(r.output_path)}</div></div>
        <div class="kv"><div class="kv-key">大小 / 文件数</div><div class="kv-val">${AP.fmtBytes(r.size)} / ${AP.fmtCount(r.file_count)} 个文件</div></div>
        <div class="kv"><div class="kv-key">DB 表</div><div class="kv-val">${AP.fmtCount(r.tables.total)} 张（fragment ${AP.fmtCount(r.tables.fragment)} / datacore ${AP.fmtCount(r.tables.datacore)}），共 ${AP.fmtCount(r.tables.rows)} 行</div></div>
        <div class="kv"><div class="kv-key">loc</div><div class="kv-val">${AP.fmtCount(r.loc.keys)} 个 key</div></div>
        <div class="kv"><div class="kv-key">其他资源</div><div class="kv-val">${AP.fmtCount(r.resources.files)} 个文件</div></div>
        <div class="kv"><div class="kv-key">后选覆盖</div><div class="kv-val">DB 行 ${AP.fmtCount(r.tables.row_overrides)} / loc key ${AP.fmtCount(r.loc.overrides)} / 资源文件 ${AP.fmtCount(r.resources.overrides)}</div></div>
      </div>
      ${warnings}
    </div>`;
  }

  V.packmerge = async (root) => {
    const st = mergeState();
    if (!st.outputName) st.outputName = defaultOutputName();
    let cfg = S.config;
    if (!cfg || !cfg.pack_merge_dir) {
      try {
        cfg = await AP.get('/api/config');
        S.config = cfg;
      } catch (_) {
        cfg = cfg || {};
      }
    }
    AP.setHeader('Pack 合并', 'Pack 合并', '从任意路径添加多个 .pack；列表越靠下越后加载，后选覆盖。');
    root.innerHTML = `
      <div class="notice" style="margin-bottom:14px">
        DB 表和 loc 按数据合并：DB 按行主键、loc 按 key，后面的 pack 覆盖同一主键/key，其他行保留。其他资源（startpos、模型、variantmesh、UI、脚本等）按文件路径合并，后面的 pack 覆盖同名文件；RPFM 内部 <span class="code">*.rpfm_reserved</span> 元数据不参与。含 datacore 的表按整表语义输出。输出只写工作区，不修改任何源 pack。
      </div>
      <div class="card panel">
        <div class="section-head">
          <div><h3 class="section-title">待合并 pack</h3><div class="section-sub">列表顺序即加载顺序；当前列表有 ${AP.fmtCount(st.paths.length)} 个 pack。</div></div>
          <div class="toolbar" style="margin:0;gap:6px">
            <button class="btn btn-sm" id="pack-merge-add">添加 pack…</button>
            <button class="btn btn-sm" id="pack-merge-clear" ${st.paths.length ? '' : 'disabled'}>清空</button>
          </div>
        </div>
        <input type="hidden" id="pack-merge-picker-target" value="${esc(st.paths.length ? st.paths[st.paths.length - 1].path : '')}">
        <div id="pack-merge-list">${packListHtml(st)}</div>
        <div class="form-grid" style="margin-top:14px">
          <div class="field wide">
            <label class="field-label" for="pack-merge-output">输出文件名</label>
            <input id="pack-merge-output" class="input mono" value="${esc(st.outputName)}" autocomplete="off">
            <div class="field-hint">输出目录：<span class="code">${esc(cfg.pack_merge_dir || '')}</span>。同名文件会自动追加序号，不覆盖已有文件。</div>
          </div>
        </div>
        <div class="toolbar" style="margin-top:14px;margin-bottom:0">
          <span class="muted small">任意路径均可选择；官方大包会较慢。</span>
          <span class="spacer"></span>
          <button class="btn btn-primary" id="pack-merge-run" ${st.paths.length && !st.busy ? '' : 'disabled'}>${st.busy ? '合并中…' : '开始合并'}</button>
        </div>
      </div>
      <div id="pack-merge-result">${resultHtml(st)}</div>`;

    const outputInput = root.querySelector('#pack-merge-output');
    outputInput.addEventListener('input', () => { st.outputName = outputInput.value; });

    root.querySelector('#pack-merge-add').addEventListener('click', () => {
      if (st.busy) return;
      if (!AP.openPathPicker) {
        AP.toast('路径选择器不可用', 'error');
        return;
      }
      AP.openPathPicker('file', 'pack-merge-picker-target', {
        title: '选择要合并的 pack',
        hint: '点击一个 .pack 文件加入列表；可以重复添加多个，列表顺序就是加载顺序。',
        onSelect: async (path) => {
          if (st.paths.some((item) => item.path.toLowerCase() === String(path).toLowerCase())) {
            AP.toast('这个 pack 已经在列表里', 'error');
            return;
          }
          try {
            const info = await AP.post('/api/pack/inspect', { path });
            st.paths.push(info);
            st.result = null;
            await AP.renderView();
          } catch (e) {
            AP.toast(e.message, 'error');
          }
        },
      });
    });

    root.querySelector('#pack-merge-clear').addEventListener('click', async () => {
      if (st.busy) return;
      st.paths = [];
      st.result = null;
      await AP.renderView();
    });

    root.querySelector('#pack-merge-list').addEventListener('click', async (ev) => {
      if (st.busy) return;
      const btn = ev.target.closest('[data-pm-action]');
      if (!btn) return;
      const action = btn.dataset.pmAction;
      const index = Number(btn.dataset.pmIndex);
      if (!Number.isInteger(index) || index < 0 || index >= st.paths.length) return;
      if (action === 'up' && index > 0) {
        [st.paths[index - 1], st.paths[index]] = [st.paths[index], st.paths[index - 1]];
      } else if (action === 'down' && index < st.paths.length - 1) {
        [st.paths[index], st.paths[index + 1]] = [st.paths[index + 1], st.paths[index]];
      } else if (action === 'remove') {
        st.paths.splice(index, 1);
      } else {
        return;
      }
      st.result = null;
      await AP.renderView();
    });

    root.querySelector('#pack-merge-run').addEventListener('click', async () => {
      if (st.busy) return;
      if (!st.paths.length) {
        AP.toast('请先添加 pack', 'error');
        return;
      }
      st.outputName = outputInput.value.trim();
      st.busy = true;
      st.result = null;
      const btn = root.querySelector('#pack-merge-run');
      btn.disabled = true;
      btn.textContent = '合并中…';
      try {
        const result = await AP.post('/api/pack/merge', {
          paths: st.paths.map((item) => item.path),
          output_name: st.outputName,
        });
        st.result = result;
        AP.toast('pack 合并完成', 'success');
      } catch (e) {
        AP.toast(e.message, 'error');
      } finally {
        st.busy = false;
        if (S.view === 'packmerge') await AP.renderView();
      }
    });
  };
})();
