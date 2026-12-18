(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  const TAG_LABELS = {
    spear: '矛', sword: '剑', axe: '斧', lance: '骑枪', pike: '长枪', falx: '弯刀',
    bow: '弓', longbow: '长弓', reflex_bow: '反曲弓', composite_bow: '复合弓',
    crossbow: '弩', javelin: '标枪', sling: '投石索', shield: '盾',
    horse: '马', camel: '骆驼', elephant: '象', unarmed: '徒手',
  };

  function state() {
    if (!S.actions) {
      S.actions = {
        q: '', items: [], total: 0, offset: 0, loading: false,
        name: null, detail: null,
      };
    }
    return S.actions;
  }

  function tagHtml(tag) {
    const value = String(tag || '');
    return `<span class="tag" title="${esc(value)}">${esc(TAG_LABELS[value] || value)}</span>`;
  }

  function tagsHtml(tags) {
    const list = tags || [];
    if (!list.length) return '<span class="faint">—</span>';
    return list.map(tagHtml).join(' ');
  }

  function listRowsHtml(st) {
    const rows = (st.items || []).map((item) => (
      `<tr class="clickable" data-action-name="${esc(item.name || '')}">
        <td class="mono small">${esc(item.name || '')}</td>
        <td class="mono small">${esc(item.skeleton_type || '')}</td>
        <td>${tagsHtml(item.fragment_tags)}</td>
        <td class="num">${esc(AP.fmtCount(item.fragment_count || 0))}</td>
        <td class="num">${esc(AP.fmtCount(item.unit_count || 0))}</td>
        <td class="mono small">${esc(item.mount_table || '')}</td>
      </tr>`
    )).join('');
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>动作 key</th><th>骨架</th><th>片段</th><th>片段数</th><th>使用兵种</th><th>坐骑表</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" class="muted">没有匹配的动作。</td></tr>'}</tbody>
    </table></div>`;
  }

  async function loadList(root, st) {
    if (st.loading) return;
    st.loading = true;
    const holder = root.querySelector('#action-list');
    if (holder) holder.innerHTML = '<div class="empty-state">读取动作表…</div>';
    try {
      const data = await AP.get('/api/actions' + AP.query({
        q: st.q || '', limit: 500, offset: 0,
      }));
      st.items = data.items || [];
      st.total = data.total || 0;
      st.offset = st.items.length;
      st.source = data.source;
      st.operation = data.operation;
      st.path = data.path;
      if (holder) holder.innerHTML = listRowsHtml(st);
      const totalEl = root.querySelector('#action-list-total');
      if (totalEl) totalEl.textContent = `${AP.fmtCount(st.total)} 个动作表`;
    } catch (e) {
      if (holder) holder.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
    } finally {
      st.loading = false;
    }
  }

  async function renderList(root, st) {
    st.name = null;
    st.detail = null;
    AP.setHeader('动作', '动作表', 'man_animation 动作表、动画片段和使用兵种；动作独立于模型。');
    root.innerHTML = `
      <div class="toolbar">
        <input id="action-list-search" class="input" placeholder="按动作名、片段、骨架或兵种 key 搜索…" autocomplete="off">
        <span class="spacer"></span>
        <span id="action-list-total" class="faint small"></span>
      </div>
      <div class="faint small" style="margin-bottom:8px">动作表来自当前快照/工程中的 <span class="mono">animations/animation_tables/animation_tables.txt</span>；使用兵种来自 <span class="mono">land_units.man_animation</span>。</div>
      <div id="action-list"></div>`;
    const search = root.querySelector('#action-list-search');
    search.value = st.q || '';
    search.addEventListener('input', AP.debounce(() => {
      st.q = search.value.trim();
      loadList(root, st);
    }, 250));
    root.querySelector('#action-list').addEventListener('click', (ev) => {
      const row = ev.target.closest('tr[data-action-name]');
      if (row) openAction(row.dataset.actionName);
    });
    await loadList(root, st);
  }

  function fragmentListHtml(detail) {
    const fragments = detail.fragments || [];
    if (!fragments.length) return '<div class="muted small">这个动作表没有 fragment。</div>';
    return `<div class="action-fragment-list">${fragments.map((fragment) => (
      `<div class="action-fragment-item"><span class="tag mono">${esc(fragment)}</span></div>`
    )).join('')}</div>`;
  }

  function unitsHtml(detail) {
    const units = detail.units || [];
    if (!units.length) return '<div class="muted small">当前没有 land_units 使用这个动作。</div>';
    const rows = units.map((unit) => {
      const unitValue = unit.unit_key
        ? `<button class="btn btn-sm btn-ghost" data-action-unit="${esc(unit.unit_key)}">${esc(unit.unit_key)}</button>`
        : '<span class="faint small">—</span>';
      const melee = unit.primary_melee_weapon
        ? `<span class="mono small">${esc(unit.primary_melee_weapon)}</span>${unit.melee_type_label ? `<div class="faint small">类型：${esc(unit.melee_type_label)}</div>` : ''}`
        : '<span class="faint">—</span>';
      const missile = unit.primary_missile_weapon
        ? `<span class="mono small">${esc(unit.primary_missile_weapon)}</span>${unit.missile_type_label ? `<div class="faint small">类型：${esc(unit.missile_type_label)}</div>` : ''}`
        : '<span class="faint">—</span>';
      return `<tr>
        <td>${unitValue}</td>
        <td class="mono small">${esc(unit.land_unit || '')}</td>
        <td class="small">${esc(unit.class || '')}${unit.category ? ' / ' + esc(unit.category) : ''}</td>
        <td>${melee}</td>
        <td>${missile}</td>
        <td class="mono small">${esc(unit.man_entity || '')}</td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>兵种</th><th>land_units key</th><th>分类 / 类别</th><th>主近战武器</th><th>主远程武器</th><th>实体</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  async function renderDetail(root, st) {
    AP.setHeader('动作', '加载动作…', st.name || '');
    root.innerHTML = '<div class="empty-state">读取动作表…</div>';
    let detail;
    try {
      detail = await AP.get('/api/action' + AP.query({ name: st.name }));
      st.detail = detail;
    } catch (e) {
      root.innerHTML = `<button class="btn btn-sm" id="action-detail-back">← 返回动作列表</button>
        <div class="notice error" style="margin-top:10px">${esc(e.message || String(e))}</div>`;
      const back = root.querySelector('#action-detail-back');
      if (back) back.addEventListener('click', async () => {
        st.name = null;
        st.detail = null;
        await AP.renderView();
      });
      return;
    }
    AP.setHeader('动作', detail.name || st.name, `${detail.path || ''}${detail.operation ? ' · ' + detail.operation : ''}`);
    root.innerHTML = `
      <button class="btn btn-sm" id="action-detail-back">← 返回动作列表</button>
      <div class="toolbar" style="margin-top:10px">
        <span class="tag">动作</span>
        <span class="mono small">${esc(detail.name || '')}</span>
        <span class="spacer"></span>
        <button class="btn btn-sm" id="action-open-resource">原始动作表</button>
      </div>
      <div class="card panel" style="margin-bottom:12px">
        <div class="kv"><div class="kv-key">动作 key</div><div class="kv-val mono">${esc(detail.name || '')}</div></div>
        <div class="kv"><div class="kv-key">骨架</div><div class="kv-val mono">${esc(detail.skeleton_type || '')}${detail.skeleton_type_cinematic ? ` <span class="faint">/ 过场：${esc(detail.skeleton_type_cinematic)}</span>` : ''}</div></div>
        <div class="kv"><div class="kv-key">坐骑表</div><div class="kv-val mono">${esc(detail.mount_table || '—')}</div></div>
        <div class="kv"><div class="kv-key">使用兵种</div><div class="kv-val">${esc(AP.fmtCount(detail.unit_count || 0))}</div></div>
        <div class="kv"><div class="kv-key">来源</div><div class="kv-val">${AP.renderSource(detail.source)}${detail.operation ? ` <span class="tag modified">${esc(detail.operation)}</span>` : ''}</div></div>
      </div>
      <div class="card panel" style="margin-bottom:12px">
        <div class="section-head">
          <div><h3 class="section-title">动作片段</h3>
            <div class="section-sub">动作表引用的 animation fragment；武器片段决定该动作能否播放对应武器的攻击/射击动作。</div></div>
        </div>
        <div class="action-tag-line">${tagsHtml(detail.fragment_tags)}</div>
        ${fragmentListHtml(detail)}
      </div>
      <div class="card panel">
        <div class="section-head">
          <div><h3 class="section-title">使用此动作的兵种</h3>
            <div class="section-sub">按当前快照/工程视角的 land_units.man_animation 反查；多个兵种共用同一个 land_unit 时都会列出。</div></div>
        </div>
        ${unitsHtml(detail)}
      </div>`;
    const back = root.querySelector('#action-detail-back');
    if (back) back.addEventListener('click', async () => {
      st.name = null;
      st.detail = null;
      await AP.renderView();
    });
    const openResource = root.querySelector('#action-open-resource');
    if (openResource) openResource.addEventListener('click', () => {
      if (AP.resourceViews && AP.resourceViews.openResourceModal) {
        AP.resourceViews.openResourceModal(detail.path);
      }
    });
    root.querySelectorAll('[data-action-unit]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.openBusinessObject) AP.openBusinessObject('units', btn.dataset.actionUnit);
      });
    });
  }

  async function renderActions(root) {
    try { await AP.refreshProjectSession(); } catch (_) { /* 页面仍可读取当前快照 */ }
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('动作', '动作表', '');
      root.innerHTML = AP.dataViews && AP.dataViews.noSnapshotHtml
        ? AP.dataViews.noSnapshotHtml()
        : '<div class="empty-state">还没有数据快照，请先导入。</div>';
      return;
    }
    const st = state();
    if (st.name) await renderDetail(root, st);
    else await renderList(root, st);
  }

  async function openAction(name) {
    if (!name) return;
    const st = state();
    st.name = String(name);
    st.detail = null;
    if (S.view === 'actions') {
      await AP.renderView();
    } else {
      await AP.go('actions');
    }
  }

  V.actions = renderActions;
  AP.actionViews = { openAction, state };
})();
