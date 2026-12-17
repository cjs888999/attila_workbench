(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  const NODE_W = 196;
  const NODE_H = 58;
  const COL_GAP = 28;
  const ROW_H = 94;
  const PAD_X = 24;
  const PAD_Y = 18;

  function state() {
    if (!S.techTree) {
      S.techTree = {
        campaign: null, faction: null, data: null,
        campaigns: null, factions: null, loading: false, category: null, nodeDetails: {},
      };
    }
    return S.techTree;
  }

  function sortedFactions(items) {
    return (items || []).slice().sort((a, b) => (
      String(a.display || a.key).localeCompare(String(b.display || b.key), 'zh-Hans-CN')
      || String(a.key).localeCompare(String(b.key))
    ));
  }

  function campaignOptions(st) {
    return (st.campaigns || []).map((item) => (
      `<option value="${esc(item.key)}" ${item.key === st.campaign ? 'selected' : ''}>${esc(item.display || item.key)} · ${esc(item.key)}</option>`
    )).join('');
  }

  function factionOptions(st) {
    const options = ['<option value="">请选择派系</option>'];
    for (const item of st.factions || []) {
      options.push(`<option value="${esc(item.key)}" ${item.key === st.faction ? 'selected' : ''}>${esc(item.display || item.key)} · ${esc(item.key)}</option>`);
    }
    return options.join('');
  }

  function shellHtml(st) {
    const session = S.session || {};
    const projectNote = session.open_project_id && session.project
      ? `当前工程视角：${session.project.name}（修订 ${session.project.revision}）`
      : '快照视角';
    return `
      <div class="toolbar tech-tree-toolbar">
        <label class="small muted" for="tt-campaign">战役</label>
        <select id="tt-campaign" class="input" style="max-width:230px">${campaignOptions(st)}</select>
        <label class="small muted" for="tt-faction">派系</label>
        <select id="tt-faction" class="input" style="max-width:330px">${factionOptions(st)}</select>
        <span class="spacer"></span>
        <span class="faint small">${esc(projectNote)}</span>
      </div>
      <div class="faint small" style="margin-bottom:10px">科技树按 campaign + 派系/文化/子文化选择节点集，节点依赖来自 technology_node_links。点击节点可打开科技对象编辑节点效果、解锁兵种/建筑；分类按钮可打开节点集对象编辑科技分类和 tier 效果包。</div>
      <div id="tt-body"></div>`;
  }

  V.techtree = async (root) => {
    if (!S.overview || !S.overview.snapshot) {
      AP.setHeader('科技树', '科技树', '');
      const noSnapshot = AP.dataViews && AP.dataViews.noSnapshotHtml
        ? AP.dataViews.noSnapshotHtml()
        : '<div class="empty-state">还没有数据快照，请先导入快照。</div>';
      root.innerHTML = noSnapshot;
      return;
    }
    const st = state();
    try { await AP.refreshProjectSession(); } catch (_) { /* optional */ }
    AP.setHeader('科技树', '按派系查看科技层级与依赖', '');
    root.innerHTML = '<div class="empty-state">加载战役与派系列表…</div>';
    try {
      if (!st.campaigns) {
        const campaigns = await AP.get('/api/campaigns');
        st.campaigns = campaigns.items || [];
      }
      if (!st.factions) {
        const factions = await AP.get('/api/objects' + AP.query({ type: 'factions', limit: 500 }));
        st.factions = sortedFactions(factions.items || []);
      }
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
      return;
    }
    if (!st.campaign && st.campaigns && st.campaigns.length) {
      st.campaign = (st.campaigns.find((item) => item.key === 'main_attila') || st.campaigns[0]).key;
    }
    if (st.campaign && !st.campaigns.some((item) => item.key === st.campaign)) {
      st.campaign = (st.campaigns.find((item) => item.key === 'main_attila') || st.campaigns[0] || {}).key || '';
    }
    root.innerHTML = shellHtml(st);
    root.querySelector('#tt-campaign').addEventListener('change', async (ev) => {
      st.campaign = ev.target.value;
      st.data = null;
      await loadTree(root);
    });
    root.querySelector('#tt-faction').addEventListener('change', async (ev) => {
      st.faction = ev.target.value;
      st.data = null;
      st.category = null;
      await loadTree(root);
    });
    if (st.faction) await loadTree(root);
    else renderEmptyTree(root);
  };

  function renderEmptyTree(root) {
    const body = root.querySelector('#tt-body');
    if (body) body.innerHTML = '<div class="empty-state">请选择战役和派系，或从派系详情点击「打开科技树」。</div>';
  }

  async function loadTree(root) {
    const st = state();
    if (!st.faction) {
      st.data = null;
      renderEmptyTree(root);
      return;
    }
    const seq = (st.seq || 0) + 1;
    st.seq = seq;
    st.loading = true;
    const body = root.querySelector('#tt-body');
    if (body) body.innerHTML = '<div class="empty-state">加载科技树…</div>';
    try {
      const data = await AP.get('/api/technology/tree' + AP.query({
        campaign: st.campaign || '', faction: st.faction,
      }));
      if (seq !== st.seq) return;
      st.data = data;
      if (!data.categories.some((item) => item.category_key === st.category)) {
        st.category = data.categories.length ? data.categories[0].category_key : null;
      }
      renderTreeBody(root);
    } catch (e) {
      if (seq !== st.seq) return;
      if (body) body.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    } finally {
      if (seq === st.seq) st.loading = false;
    }
  }

  function renderTreeBody(root) {
    const st = state();
    const body = root.querySelector('#tt-body');
    const data = st.data;
    if (!body) return;
    if (!data) {
      renderEmptyTree(root);
      return;
    }
    if (!data.categories.length) {
      body.innerHTML = '<div class="notice warn">当前战役/派系下没有匹配到科技节点集。可以检查派系文化和 technology_node_sets。</div>';
      return;
    }
    const active = data.categories.find((item) => item.category_key === st.category) || data.categories[0];
    const tabs = data.categories.map((item) => (
      `<button class="btn btn-sm ${item.category_key === active.category_key ? 'btn-primary' : ''}" data-tt-category="${esc(item.category_key)}">${esc(item.category_label || item.category_key)} <span class="muted">${AP.fmtCount((item.nodes || []).length)}</span></button>`
    )).join('');
    const modules = (active.modules || []).map((item) => (
      `<span class="tag">T${esc(item.min_tier)}–${esc(item.max_tier)} · ${esc(item.effect_bundle_title || item.effect_bundle || '')}</span>`
    )).join('');
    const warnings = (data.warnings || []).length
      ? `<div class="notice warn" style="margin-bottom:8px">${data.warnings.map(esc).join('；')}</div>` : '';
    body.innerHTML = `
      ${warnings}
      <div class="card panel tech-tree-summary" style="margin-bottom:10px">
        <div class="relation-head">
          <div>
            <div><b>${esc(data.faction_display || data.faction)}</b> <span class="faint small">${esc(data.campaign_display || data.campaign)}</span></div>
            <div class="faint small">文化：${esc(data.culture || '—')} · 子文化：${esc(data.subculture || '—')}</div>
          </div>
          <div class="faint small">${AP.fmtCount((active.nodes || []).length)} 个节点 · ${AP.fmtCount((active.links || []).length)} 条依赖</div>
        </div>
      </div>
      <div class="tech-tabs" style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">${tabs}</div>
      <div class="card panel" style="margin-bottom:10px">
        <div class="relation-head">
          <div>
            <div><b>${esc(active.category_label || active.category_key)}</b> <span class="faint small mono">${esc(active.node_set_key || '')}</span></div>
            <div class="faint small">分类 tier 效果包</div>
          </div>
          <button class="btn btn-sm" data-tt-edit-set="${esc(active.node_set_key || '')}">编辑分类 / 效果包</button>
        </div>
        <div class="tech-modules" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">${modules || '<span class="faint small">没有 category modules。</span>'}</div>
      </div>
      <div id="tt-canvas-wrap" class="tech-tree-wrap"></div>`;
    body.querySelectorAll('[data-tt-category]').forEach((btn) => {
      btn.addEventListener('click', () => {
        st.category = btn.dataset.ttCategory;
        renderTreeBody(root);
      });
    });
    const editSetBtn = body.querySelector('[data-tt-edit-set]');
    if (editSetBtn) {
      editSetBtn.addEventListener('click', async () => {
        await AP.openBusinessObject('technology_node_sets', editSetBtn.dataset.ttEditSet, st.campaign);
      });
    }
    renderTreeCanvas(body.querySelector('#tt-canvas-wrap'), active);
  }

  function buildLayout(category) {
    const nodes = category.nodes || [];
    const byTier = new Map();
    for (const node of nodes) {
      const tier = Number(node.tier || 0);
      if (!byTier.has(tier)) byTier.set(tier, []);
      byTier.get(tier).push(node);
    }
    const tiers = Array.from(byTier.keys()).sort((a, b) => a - b);
    let maxCount = 1;
    for (const list of byTier.values()) maxCount = Math.max(maxCount, list.length);
    const width = Math.max(820, PAD_X * 2 + maxCount * NODE_W + Math.max(0, maxCount - 1) * COL_GAP);
    const positions = new Map();
    const tierIndex = new Map(tiers.map((tier, index) => [tier, index]));
    for (const tier of tiers) {
      const list = byTier.get(tier).slice();
      const desired = new Map();
      for (const node of list) {
        const parentPositions = (category.links || [])
          .filter((link) => link.child_key === node.key)
          .map((link) => positions.get(link.parent_key))
          .filter(Boolean);
        if (parentPositions.length) {
          desired.set(node.key, parentPositions.reduce((sum, pos) => sum + pos.x + NODE_W / 2, 0) / parentPositions.length);
        } else {
          desired.set(node.key, (Number(node.indent || 0) + 0.5) * NODE_W);
        }
      }
      list.sort((a, b) => (
        (desired.get(a.key) - desired.get(b.key))
        || (Number(a.indent || 0) - Number(b.indent || 0))
        || String(a.key).localeCompare(String(b.key))
      ));
      const rowWidth = list.length * NODE_W + Math.max(0, list.length - 1) * COL_GAP;
      const startX = (width - rowWidth) / 2;
      const y = PAD_Y + tierIndex.get(tier) * ROW_H;
      list.forEach((node, index) => {
        positions.set(node.key, { x: startX + index * (NODE_W + COL_GAP), y });
      });
    }
    const maxY = positions.size ? Math.max(...Array.from(positions.values()).map((pos) => pos.y)) : 0;
    return { width, height: maxY + NODE_H + PAD_Y, positions };
  }

  function renderTreeCanvas(holder, category) {
    if (!holder) return;
    if (!(category.nodes || []).length) {
      holder.innerHTML = '<div class="empty-state">没有匹配到可见科技节点。</div>';
      return;
    }
    const layout = buildLayout(category);
    const edges = (category.links || []).map((link) => {
      const parent = layout.positions.get(link.parent_key);
      const child = layout.positions.get(link.child_key);
      if (!parent || !child) return '';
      const x1 = parent.x + NODE_W / 2;
      const y1 = parent.y + NODE_H;
      const x2 = child.x + NODE_W / 2;
      const y2 = child.y;
      const mid = (y1 + y2) / 2;
      return `<path d="M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2}"></path>`;
    }).join('');
    const cards = (category.nodes || []).map((node) => {
      const pos = layout.positions.get(node.key);
      if (!pos) return '';
      const title = node.display || node.technology_key || node.key;
      return `<button type="button" class="tech-node" data-tt-node="${esc(node.key)}" data-tt-tech="${esc(node.technology_key || '')}" style="left:${pos.x}px;top:${pos.y}px;width:${NODE_W}px;height:${NODE_H}px" title="${esc(title)} · ${esc(node.key)}">
        <span class="tech-node-title">${esc(title)}</span>
        <span class="tech-node-meta">T${esc(node.tier)} · ${esc(AP.fmtCount(node.research_points_required || 0))} 研究点</span>
      </button>`;
    }).join('');
    holder.innerHTML = `<div class="tech-tree-scroll"><div class="tech-tree-canvas" style="width:${layout.width}px;height:${layout.height}px">
      <svg class="tech-tree-edges" width="${layout.width}" height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}" aria-hidden="true">${edges}</svg>
      ${cards}
    </div></div>`;
    holder.querySelectorAll('[data-tt-node]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const node = (category.nodes || []).find((item) => item.key === btn.dataset.ttNode);
        if (node) openNodeModal(node, category);
      });
    });
  }

  async function openNodeModal(node, category) {
    const st = state();
    const modal = AP.showModal({
      title: node.display || node.technology_key || node.key,
      subtitle: `${node.key} · T${node.tier}`,
      wide: true,
      html: '<div class="empty-state">读取科技对象…</div>',
    });
    try {
      const data = await AP.get('/api/object?type=technologies&key=' + AP.enc(node.technology_key));
      const sections = {};
      for (const section of data.sections || []) sections[section.id] = section;
      const summary = (id, title) => {
        const section = sections[id] || { items: [], total: 0 };
        const items = (section.items || []).slice(0, 6).map((item) => (
          `<div class="diff-line"><span class="mono">${esc(item.display || item.key)}</span></div>`
        )).join('');
        return `<div class="tech-detail-section">
          <div class="section-title" style="margin-bottom:6px">${esc(title)} <span class="faint small">${AP.fmtCount(section.total || 0)} 条</span></div>
          ${items || '<div class="faint small">没有记录</div>'}
          ${(section.total || 0) > 6 ? `<div class="faint small">…其余 ${AP.fmtCount(section.total - 6)} 条在科技对象中查看</div>` : ''}
        </div>`;
      };
      modal.body.innerHTML = `
        <div class="card panel" style="margin-bottom:10px">
          <div class="kv"><div class="kv-key">科技</div><div class="kv-val">${esc(data.display || node.technology_key)}</div></div>
          <div class="kv"><div class="kv-key">科技 key</div><div class="kv-val mono">${esc(node.technology_key)}</div></div>
          <div class="kv"><div class="kv-key">节点</div><div class="kv-val mono">${esc(node.key)}</div></div>
          <div class="kv"><div class="kv-key">节点集 / 分类</div><div class="kv-val">${esc(category.node_set_key || '')} · ${esc(category.category_label || category.category_key)}</div></div>
          <div class="kv"><div class="kv-key">tier / 研究点 / 每回合花费</div><div class="kv-val">T${esc(node.tier)} · ${esc(AP.fmtCount(node.research_points_required || 0))} · ${esc(AP.fmtCount(node.cost_per_round || 0))}</div></div>
        </div>
        ${summary('effects', '节点效果')}
        ${summary('unit_upgrades', '解锁/升级兵种')}
        ${summary('building_requirements', '解锁/需要建筑等级')}
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
          <button class="btn btn-primary" id="tt-open-tech">打开科技对象（编辑效果/解锁）</button>
          <button class="btn" id="tt-open-set">编辑分类 / tier 效果包</button>
        </div>`;
      modal.body.querySelector('#tt-open-tech').addEventListener('click', async () => {
        modal.close();
        await AP.openBusinessObject('technologies', node.technology_key, st.campaign);
      });
      modal.body.querySelector('#tt-open-set').addEventListener('click', async () => {
        modal.close();
        await AP.openBusinessObject('technology_node_sets', category.node_set_key, st.campaign);
      });
    } catch (e) {
      modal.body.innerHTML = `<div class="notice error">${esc(e.message)}</div>`;
    }
  }

  AP.techTreeViews = { state, loadTree };
})();
