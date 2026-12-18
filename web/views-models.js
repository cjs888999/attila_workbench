(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  const KIND_LABELS = {
    all: '全部模型',
    variant: '变体 VMD',
    component: '部件 VMD',
    rigid: 'RigidModel',
  };

  function state() {
    if (!S.models) {
      S.models = {
        q: '', kind: 'all', items: [], total: 0, offset: 0, loading: false,
        kindCounts: {}, path: null, detail: null,
      };
    }
    return S.models;
  }

  function kindLabel(kind) {
    return KIND_LABELS[kind] || kind || '模型';
  }

  function renderListKindOptions(root, counts, total) {
    const select = root.querySelector('#model-list-kind');
    if (!select) return;
    const sum = Object.values(counts || {}).reduce((a, b) => a + (b || 0), 0);
    for (const option of Array.from(select.options)) {
      const key = option.value;
      const count = key === 'all' ? sum : (counts[key] || 0);
      option.textContent = `${KIND_LABELS[key] || key}${count ? '（' + AP.fmtCount(count) + '）' : ''}`;
    }
  }

  function listRowsHtml(st) {
    const rows = (st.items || []).map((item) => (
      `<tr class="clickable" data-model-path="${esc(item.path)}">
        <td class="mono small">${esc(item.name || '')}</td>
        <td><span class="tag">${esc(kindLabel(item.kind))}</span></td>
        <td class="mono small" style="max-width:700px;word-break:break-all">${esc(item.path || '')}</td>
        <td class="num">${esc(AP.fmtBytes(item.size || 0))}</td>
        <td>${AP.renderSource(item.source)}</td>
      </tr>`
    )).join('');
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>名称</th><th>类型</th><th>路径</th><th>大小</th><th>来源</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="muted">没有匹配的模型对象。</td></tr>'}</tbody>
    </table></div>
    ${st.items.length < st.total ? '<div style="margin-top:12px"><button class="btn" id="model-load-more">加载更多</button></div>' : ''}`;
  }

  async function loadModelList(root, st, reset) {
    if (st.loading) return;
    st.loading = true;
    if (reset) {
      st.offset = 0;
      st.items = [];
    }
    const holder = root.querySelector('#model-list');
    if (reset && holder) holder.innerHTML = '<div class="empty-state">加载模型对象…</div>';
    try {
      const data = await AP.get('/api/models' + AP.query({
        q: st.q, kind: st.kind || 'all', limit: 100, offset: st.offset,
      }));
      st.total = data.total || 0;
      st.kindCounts = data.kind_counts || {};
      st.items = st.items.concat(data.items || []);
      st.offset = st.items.length;
      if (holder) holder.innerHTML = listRowsHtml(st);
      const totalEl = root.querySelector('#model-list-total');
      if (totalEl) totalEl.textContent = `${AP.fmtCount(st.total)} 个模型对象`;
      renderListKindOptions(root, st.kindCounts, st.total);
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
    } finally {
      st.loading = false;
    }
  }

  async function renderList(root, st) {
    st.path = null;
    st.detail = null;
    AP.setHeader('模型', '模型对象', 'VMD 变体、部件 VMD 和 RigidModel；可从模型对象查看引用和重命名。');
    const kindOptions = Object.entries(KIND_LABELS).map(([key, label]) => (
      `<option value="${key}" ${key === (st.kind || 'all') ? 'selected' : ''}>${esc(label)}</option>`
    )).join('');
    root.innerHTML = `
      <div class="toolbar">
        <input id="model-list-search" class="input" placeholder="按名称或路径搜索模型…" autocomplete="off">
        <select id="model-list-kind" class="input" style="max-width:220px">${kindOptions}</select>
        <span class="spacer"></span>
        <span id="model-list-total" class="faint small"></span>
      </div>
      <div class="faint small" style="margin-bottom:8px">模型对象以当前快照和当前工程视角读取。编译后的 VMD 文本、引用和重命名操作都会写入当前工程；模型对象页不直接修改游戏文件。</div>
      <div id="model-list"></div>`;
    const search = root.querySelector('#model-list-search');
    const kindSelect = root.querySelector('#model-list-kind');
    search.value = st.q || '';
    search.addEventListener('input', AP.debounce(() => {
      st.q = search.value.trim();
      loadModelList(root, st, true);
    }, 250));
    kindSelect.addEventListener('change', () => {
      st.kind = kindSelect.value;
      loadModelList(root, st, true);
    });
    root.querySelector('#model-list').addEventListener('click', (ev) => {
      const more = ev.target.closest('#model-load-more');
      if (more) { loadModelList(root, st, false); return; }
      const row = ev.target.closest('tr[data-model-path]');
      if (row) openAsset(row.dataset.modelPath);
    });
    renderListKindOptions(root, st.kindCounts, st.total);
    await loadModelList(root, st, true);
  }

  function slotPanelHtml(detail) {
    const slots = detail.slots || [];
    if (!slots.length) return '<div class="muted small">没有解析到 VMD 部件。</div>';
    const rows = slots.map((group) => {
      const weapon = group.weapon || {};
      const weaponText = weapon.type_key
        ? `${weapon.type_label || weapon.type_key}${weapon.weapon_name ? '（' + weapon.weapon_name + '）' : ''}`
        : '';
      return `<tr>
        <td class="mono small">${esc((group.slot_path || []).join(' / ') || group.slot || '')}${group.attach_point ? `<div class="faint small">挂点：${esc(group.attach_point)}</div>` : ''}</td>
        <td>${esc(group.part_type || '—')}</td>
        <td>${esc(group.kind === 'rigid' ? 'RigidModel' : 'VMD')}</td>
        <td class="mono small">${esc(group.name || '')}</td>
        <td>${esc(group.occurrences || 1)}</td>
        <td class="small">${weaponText ? esc(weaponText) : '<span class="faint">—</span>'}</td>
        <td><button class="btn btn-sm btn-ghost"
          data-model-detail-preview
          data-model-preview-path="${esc(group.path || '')}"
          data-model-preview-kind="${esc(group.kind || '')}"
          data-model-preview-title="${esc(((group.slot_path || []).join(' / ') || '') + ' · ' + (group.name || ''))}">3D</button></td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap model-slots-wrap"><table class="sys-table model-slot-table">
      <thead><tr><th>槽位路径</th><th>部件类型</th><th>载体</th><th>部件名称</th><th>次数</th><th>武器类型</th><th>操作</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  function usedByHtml(detail) {
    const used = detail.used_by || { items: [] };
    if (!used.items || !used.items.length) return '<div class="muted small">没有业务对象引用这个模型。</div>';
    const rows = used.items.map((ref) => {
      const object = ref.object_type && ref.object_key
        ? `<button class="btn btn-sm btn-ghost" data-model-ref-object="${esc(ref.object_type)}" data-model-ref-key="${esc(ref.object_key)}">${esc(ref.label || '打开对象')}</button>`
        : `<span>${esc(ref.label || ref.row_key || '')}</span>`;
      return `<tr>
        <td class="mono small">${esc(ref.table || '')}.${esc(ref.column || '')}</td>
        <td>${object}</td>
        <td class="mono small">${esc(ref.row_key || '')}</td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>引用表.列</th><th>业务对象</th><th>行 key</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    ${used.truncated ? `<div class="faint small" style="margin-top:6px">只显示前 ${AP.fmtCount(used.items.length)} 行，共 ${AP.fmtCount(used.total || 0)} 行。</div>` : ''}`;
  }

  function parentsHtml(detail) {
    const parents = detail.parents || [];
    if (!parents.length) return '<div class="muted small">没有被其他 VMD 引用。</div>';
    return `<div class="model-related">${parents.map((path) => (
      `<div class="model-related-item"><button class="btn btn-sm btn-ghost mono" data-model-parent="${esc(path)}">${esc(path)}</button></div>`
    )).join('')}</div>`;
  }

  function openRenameModal(st, detail) {
    let modal;
    const usedCount = (detail.used_by && detail.used_by.total) || 0;
    const parentCount = (detail.parents || []).length;
    modal = AP.showModal({
      title: '重命名模型',
      subtitle: detail.path,
      html: `<div class="stack" style="gap:10px">
        <div class="field">
          <label class="field-label" for="model-rename-name">新名称 *</label>
          <input id="model-rename-name" class="input mono" value="${esc(detail.name || '')}" autocomplete="off">
          <div class="field-hint">只改名称，不改变模型内容。文件名和所有引用会一起更新。</div>
        </div>
        <div class="notice small">当前引用：${AP.fmtCount(usedCount)} 行业务数据${parentCount ? ` · ${AP.fmtCount(parentCount)} 个父 VMD` : ''}。基础包旧文件不会删除；工程新增的旧文件会随重命名移除。</div>
      </div>`,
      actions: [
        { label: '取消' },
        {
          label: '重命名',
          primary: true,
          onClick: async () => {
            const input = modal.body.querySelector('#model-rename-name');
            const value = input ? input.value.trim() : '';
            if (!value) throw new Error('请输入新名称');
            const result = await AP.post('/api/model/rename', { path: detail.path, new_name: value });
            st.path = result.new_path || st.path;
            st.detail = null;
            AP.toast(`模型已重命名：${result.new_name || value}`, 'success', { ms: 7000 });
            await AP.refreshProjectSession().catch(() => {});
            await AP.renderView();
            return true;
          },
        },
      ],
    });
    const input = modal.body.querySelector('#model-rename-name');
    if (input) {
      input.focus();
      input.select();
    }
  }

  async function renderDetail(root, st) {
    AP.setHeader('模型对象', '加载模型…', st.path || '');
    root.innerHTML = '<div class="empty-state">读取模型对象…</div>';
    let detail;
    try {
      detail = await AP.get('/api/model' + AP.query({ path: st.path }));
      st.detail = detail;
    } catch (e) {
      root.innerHTML = `<button class="btn btn-sm" id="model-detail-back">← 返回模型列表</button>
        <div class="notice error" style="margin-top:10px">${esc(e.message || String(e))}</div>`;
      const back = root.querySelector('#model-detail-back');
      if (back) back.addEventListener('click', async () => { st.path = null; st.detail = null; await AP.renderView(); });
      return;
    }
    const kind = detail.kind || '';
    AP.setHeader('模型对象', detail.name || st.path, `${kindLabel(kind)} · ${st.path}`);
    const session = S.session || {};
    const editReady = !!(session.edit_ready);
    const actions = [];
    if (kind === 'variant' || kind === 'component') {
      actions.push(`<button class="btn btn-sm btn-primary" id="model-rename" ${editReady ? '' : 'disabled'} title="${editReady ? '重命名模型并同步引用' : '请先在工程页打开工程并选择当前编辑层'}">重命名</button>`);
      actions.push('<button class="btn btn-sm" id="model-open-resource">原始 XML / 资源页</button>');
    } else if (kind === 'rigid') {
      actions.push(`<button class="btn btn-sm btn-primary" id="model-rename" ${editReady ? '' : 'disabled'} title="${editReady ? '重命名模型并同步引用' : '请先在工程页打开工程并选择当前编辑层'}">重命名</button>`);
      actions.push('<button class="btn btn-sm" id="model-open-resource">资源页</button>');
    }
    if (kind === 'component' || kind === 'rigid') {
      actions.push(`<button class="btn btn-sm" id="model-preview-open">3D 预览</button>`);
    }
    const weaponHtml = (detail.weapon_summary || []).length
      ? (detail.weapon_summary || []).map((item) => `<span class="tag">${esc(item.type_label || item.type_key || '')}${item.names && item.names.length ? '：' + esc(item.names.join('、')) : ''}</span>`).join(' ')
      : '<span class="faint small">未识别到武器部件。</span>';
    const body = kind === 'variant' || kind === 'component'
      ? `<div class="card panel">
          <div class="section-head"><div><h3 class="section-title">VMD 结构</h3><div class="section-sub">${esc(detail.path || '')}</div></div></div>
          ${detail.parse_error ? `<div class="notice warn">${esc(detail.parse_error)}</div>` : slotPanelHtml(detail)}
          <div class="model-weapon-summary" style="margin-top:10px"><span class="faint small">模型武器：</span>${weaponHtml}</div>
        </div>
        <div class="card panel" style="margin-top:12px">
          <div class="section-head"><div><h3 class="section-title">被谁引用（业务数据）</h3><div class="section-sub">扫描当前快照与工程视角中引用这个 variant 名的表行。</div></div></div>
          ${usedByHtml(detail)}
        </div>
        <div class="card panel" style="margin-top:12px">
          <div class="section-head"><div><h3 class="section-title">父 VMD 引用</h3><div class="section-sub">哪些 VMD 文件把当前 VMD 作为部件引用。</div></div></div>
          ${parentsHtml(detail)}
        </div>`
      : `<div class="card panel">
          <div class="notice">RigidModel 二进制模型文件。可使用上方「3D 预览」查看当前 RigidModel；完整单位拼装预览为后续阶段。</div>
          <div class="kv" style="margin-top:10px"><div class="kv-key">模型名称</div><div class="kv-val mono">${esc(detail.name || '')}</div></div>
          <div class="kv"><div class="kv-key">路径</div><div class="kv-val mono" style="word-break:break-all">${esc(detail.path || '')}</div></div>
        </div>
        <div class="card panel" style="margin-top:12px">
          <div class="section-head"><div><h3 class="section-title">父 VMD 引用</h3><div class="section-sub">哪些 VMD 文件直接引用这个 RigidModel。</div></div></div>
          ${parentsHtml(detail)}
        </div>
        <div class="card panel" style="margin-top:12px">
          <div class="section-head"><div><h3 class="section-title">被谁引用（业务数据）</h3><div class="section-sub">RigidModel 通常由 VMD 间接引用，直接业务引用为空。</div></div></div>
          ${usedByHtml(detail)}
        </div>`;
    root.innerHTML = `
      <button class="btn btn-sm" id="model-detail-back">← 返回模型列表</button>
      <div class="toolbar" style="margin-top:10px">
        <span class="tag">${esc(kindLabel(kind))}</span>
        <span class="mono small">${esc(detail.path || '')}</span>
        <span class="spacer"></span>
        ${actions.join('')}
      </div>
      <div class="card panel" style="margin-bottom:12px">
        <div class="kv"><div class="kv-key">名称</div><div class="kv-val mono">${esc(detail.name || '')}</div></div>
        <div class="kv"><div class="kv-key">大小</div><div class="kv-val">${esc(AP.fmtBytes(detail.size || 0))}</div></div>
        <div class="kv"><div class="kv-key">来源</div><div class="kv-val">${AP.renderSource(detail.source)}${detail.operation ? ` <span class="tag modified">${esc(detail.operation)}</span>` : ''}</div></div>
        ${detail.variant ? `<div class="kv"><div class="kv-key">variant</div><div class="kv-val mono">${esc(detail.variant)}</div></div>` : ''}
      </div>
      ${body}`;
    const back = root.querySelector('#model-detail-back');
    if (back) back.addEventListener('click', async () => {
      st.path = null;
      st.detail = null;
      await AP.renderView();
    });
    const rename = root.querySelector('#model-rename');
    if (rename) rename.addEventListener('click', () => openRenameModal(st, detail));
    const openResource = root.querySelector('#model-open-resource');
    if (openResource) openResource.addEventListener('click', () => {
      if (AP.resourceViews && AP.resourceViews.openResourceModal) AP.resourceViews.openResourceModal(detail.path);
    });
    const previewOpen = root.querySelector('#model-preview-open');
    if (previewOpen) previewOpen.addEventListener('click', () => {
      if (AP.modelPreview && AP.modelPreview.open) AP.modelPreview.open(detail.path, kind, detail.name || detail.path);
    });
    root.querySelectorAll('[data-model-detail-preview]').forEach((btn) => {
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
    root.querySelectorAll('[data-model-ref-object]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.openBusinessObject) AP.openBusinessObject(btn.dataset.modelRefObject, btn.dataset.modelRefKey);
      });
    });
    root.querySelectorAll('[data-model-parent]').forEach((btn) => {
      btn.addEventListener('click', () => openAsset(btn.dataset.modelParent));
    });
  }

  function renderPreview(container, gltf) {
    const THREE = window.THREE;
    if (!THREE || !THREE.GLTFLoader || !THREE.OrbitControls) {
      const status = container.parentElement && container.parentElement.querySelector('#model-preview-status');
      if (status) status.innerHTML = '<span class="danger">3D 预览组件没有加载成功。</span>';
      return;
    }
    container.innerHTML = '';
    const width = container.clientWidth || 760;
    const height = container.clientHeight || 480;
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height, false);
    renderer.outputEncoding = THREE.sRGBEncoding;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.15;
    container.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x141c26);
    const camera = new THREE.PerspectiveCamera(42, width / height, 0.01, 100000);
    const controls = new THREE.OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.screenSpacePanning = true;
    scene.add(new THREE.HemisphereLight(0xffffff, 0x273142, 1.25));
    const key = new THREE.DirectionalLight(0xffffff, 1.5);
    key.position.set(4, 8, 6);
    scene.add(key);
    const fill = new THREE.DirectionalLight(0x8eb7ff, 0.8);
    fill.position.set(-5, 3, -4);
    scene.add(fill);
    let alive = true;
    const cleanup = () => {
      if (!alive) return;
      alive = false;
      try { renderer.dispose(); } catch (_) {}
      try { controls.dispose(); } catch (_) {}
    };
    const loader = new THREE.GLTFLoader();
    loader.parse(JSON.stringify(gltf), '', (loaded) => {
      if (!alive) return;
      const model = loaded.scene || (loaded.scenes && loaded.scenes[0]);
      const status = container.parentElement && container.parentElement.querySelector('#model-preview-status');
      if (!model) {
        if (status) status.innerHTML = '<span class="danger">glTF 没有可用场景。</span>';
        return;
      }
      // RPFM 导出的 glTF 没有 metallicRoughness 贴图，默认 metalness=1 会让金属部件在
      // 没有环境贴图时发黑；预览时把缺少贴图的材质降到非金属，保留 baseColor/normal。
      model.traverse((node) => {
        if (!node.isMesh || !node.material) return;
        const materials = Array.isArray(node.material) ? node.material : [node.material];
        for (const mat of materials) {
          if (!mat || !mat.isMeshStandardMaterial) continue;
          if (!mat.metalnessMap) mat.metalness = Math.min(mat.metalness || 0, 0.1);
          if (!mat.roughnessMap) mat.roughness = 0.72;
          mat.needsUpdate = true;
        }
      });
      scene.add(model);
      const box = new THREE.Box3().setFromObject(model);
      if (box.isEmpty()) {
        if (status) status.innerHTML = '<span class="danger">模型包围盒为空。</span>';
        return;
      }
      const size = box.getSize(new THREE.Vector3());
      const center = box.getCenter(new THREE.Vector3());
      const maxDim = Math.max(size.x, size.y, size.z, 0.001);
      const dist = maxDim / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2)) * 1.7;
      let dir = new THREE.Vector3(0.9, 0.7, 1.2);
      if (size.x >= size.y * 1.6 && size.x >= size.z * 1.6) {
        dir = new THREE.Vector3(0.25, 0.75, 1.25);
      } else if (size.y >= size.x * 1.6 && size.y >= size.z * 1.6) {
        dir = new THREE.Vector3(1.1, 0.25, 1.1);
      } else if (size.z >= size.x * 1.6 && size.z >= size.y * 1.6) {
        dir = new THREE.Vector3(1.25, 0.75, 0.25);
      }
      dir.normalize();
      camera.position.copy(center).addScaledVector(dir, dist);
      camera.near = Math.max(0.0001, maxDim / 1000);
      camera.far = Math.max(1000, maxDim * 1000);
      camera.updateProjectionMatrix();
      controls.target.copy(center);
      controls.update();
    }, (err) => {
      const status = container.parentElement && container.parentElement.querySelector('#model-preview-status');
      if (status) status.innerHTML = `<span class="danger">glTF 加载失败：${esc(err && err.message ? err.message : String(err))}</span>`;
    });
    const animate = () => {
      if (!alive || !document.body.contains(container)) {
        cleanup();
        return;
      }
      controls.update();
      renderer.render(scene, camera);
      requestAnimationFrame(animate);
    };
    requestAnimationFrame(animate);
  }

  async function openPreview(path, kind, title) {
    let modal;
    modal = AP.showModal({
      title: '3D 预览（部件级）',
      subtitle: title || path,
      wide: true,
      html: `<div class="model-preview-wrap">
        <div id="model-preview-canvas" class="model-preview-canvas"></div>
        <div id="model-preview-status" class="faint small">加载 RigidModel 并导出 glTF…</div>
      </div>`,
    });
    const container = modal.body.querySelector('#model-preview-canvas');
    const status = modal.body.querySelector('#model-preview-status');
    try {
      const data = await AP.get('/api/model/preview' + AP.query({ path, kind: kind || '' }));
      if (status) {
        const extra = data.rigid_count > 1
          ? `；该部件包含 ${AP.fmtCount(data.rigid_count)} 个 RigidModel，当前显示第 1 个`
          : '';
        status.textContent = `部件：${data.rigid_path}${extra}`;
      }
      renderPreview(container, data.gltf);
    } catch (e) {
      if (status) status.innerHTML = `<span class="danger">${esc(e.message || String(e))}</span>`;
    }
  }

  async function renderModels(root) {
    try { await AP.refreshProjectSession(); } catch (_) { /* keep view read-only */ }
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('模型', '模型对象', '');
      root.innerHTML = AP.dataViews && AP.dataViews.noSnapshotHtml
        ? AP.dataViews.noSnapshotHtml()
        : '<div class="empty-state">还没有数据快照，请先导入。</div>';
      return;
    }
    const st = state();
    if (st.path) {
      await renderDetail(root, st);
    } else {
      await renderList(root, st);
    }
  }

  async function openAsset(path) {
    const st = state();
    st.path = String(path || '');
    st.detail = null;
    if (S.view === 'models') {
      await AP.renderView();
    } else {
      await AP.go('models');
    }
  }

  V.models = renderModels;
  AP.modelViews = { openAsset, state };
  AP.modelPreview = { open: openPreview, render: renderPreview };
})();
