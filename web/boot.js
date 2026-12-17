(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const $ = AP.$;
  const esc = AP.esc;

  let pollTimer = null;
  const navStack = [];
  const MAX_NAV_STACK = 50;

  function shortId(id) {
    if (!id) return '';
    return id.length > 26 ? id.slice(0, 26) + '…' : id;
  }

  function updateNavActive() {
    const navView = S.view === 'table' ? 'tables' : S.view;
    AP.$$('.nav [data-view]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.view === navView);
    });
  }

  function updateShell() {
    const ov = S.overview;
    const snap = ov && ov.snapshot;
    const eff = ov && ov.effective && !ov.effective.error ? ov.effective : null;
    const busy = !!(S.job && (S.job.state === 'queued' || S.job.state === 'running'));
    const setText = (sel, text) => { const el = $(sel); if (el) el.textContent = text; };
    setText('#nav-tables', snap ? AP.fmtCount(snap.tables) : '');
    setText('#nav-dict', snap && ov.coverage ? `${AP.fmtCount(ov.coverage.documented_columns)}/${AP.fmtCount(ov.coverage.columns)}` : '');
    setText('#nav-loc', snap ? AP.fmtCount(eff ? eff.loc_keys : snap.loc_keys) : '');
    setText('#nav-snapshots', ov && ov.snapshots ? String(ov.snapshots.length) : '');
    setText('#nav-projects', S.projects && S.projects.items ? String(S.projects.items.length) : '');
    setText('#chip-snapshot', snap ? '快照已加载' : '未导入');

    const side = $('#sidebar-snapshot');
    if (side) {
      side.innerHTML = snap
        ? `<div>${esc(snap.id)}</div><div>${AP.fmtCount(snap.tables)} 表 · ${AP.fmtCount(eff ? eff.rows : snap.rows)} 行 · ${AP.fmtCount(eff ? eff.loc_keys : snap.loc_keys)} loc</div><div>${esc(AP.fmtDate(snap.created_at))}${eff ? ' · 工程叠加' : ''}</div>`
        : '尚未导入数据快照';
    }
    const importBtn = $('#sidebar-import');
    if (importBtn) {
      importBtn.disabled = busy;
      importBtn.textContent = busy ? '正在导入…' : '导入游戏数据快照';
    }
    const rpfmPill = $('#rpfm-pill');
    if (rpfmPill) {
      rpfmPill.className = 'status-pill ' + AP.rpfmClass(S.rpfm);
      rpfmPill.innerHTML = `<span class="pill-dot"></span>${esc(AP.rpfmLabel(S.rpfm))}`;
      rpfmPill.title = '打开 RPFM 设置';
    }
    const snapPill = $('#snapshot-pill');
    if (snapPill) {
      snapPill.textContent = snap ? '快照 ' + shortId(snap.id) : '无快照';
      snapPill.title = snap ? snap.id : '还没有导入快照';
    }
    const projectPill = $('#project-pill');
    if (projectPill) {
      const session = S.session;
      if (session && session.open_project_id && session.project) {
        const name = session.project.name || session.open_project_id;
        const layer = (session.layers || []).find((item) => item.id === session.current_layer_id);
        const rev = session.project.revision != null ? ' · 修订 ' + session.project.revision : '';
        projectPill.textContent = session.edit_ready
          ? '工程：' + name + rev + ' · 层：' + (layer ? layer.name : '未选择')
          : '工程：' + name + rev + '（未就绪）';
        projectPill.className = 'status-pill ' + (session.edit_ready ? 'ok' : 'warn');
        projectPill.title = session.edit_ready
          ? '当前数据 = 快照 + 工程数据；当前编辑层：' + (layer ? layer.name : '未选择')
          : (session.blocking_reasons || []).join('；');
      } else {
        projectPill.textContent = '工程：未打开';
        projectPill.className = 'status-pill off';
        projectPill.title = '打开工程页选择要开启的工程';
      }
    }
    updateNavActive();
  }

  AP.refreshOverview = async () => {
    S.overview = await AP.get('/api/overview');
    updateShell();
    return S.overview;
  };
  AP.refreshProjectSession = async () => {
    S.session = await AP.get('/api/project/session');
    if (S.session && S.session.cleared_stale) {
      AP.toast('之前打开的工程文件不可用，已清除打开状态', 'error', { ms: 8000 });
    }
    updateShell();
    return S.session;
  };
  AP.updateShell = updateShell;

  function confirmLeaveDictionary() {
    if (S.view === 'table' && S.tableTab === 'dictionary' && S.dictionary && S.dictionary.dirty) {
      if (!window.confirm('数据字典有未保存的修改，确定离开？')) return false;
      S.dictionary = null;
    }
    return true;
  }

  async function renderView() {
    const root = $('#view');
    if (!root) return;
    updateNavActive();
    const fn = AP.views[S.view] || AP.views.overview;
    try {
      await fn(root);
    } catch (e) {
      root.innerHTML = `<div class="notice error">页面渲染失败：${esc(e.message)}</div>`;
      console.error(e);
    }
  }
  AP.renderView = renderView;

  AP.canGoBack = () => navStack.length > 0;
  AP.backLabel = (fallback) => (navStack.length ? '← 返回上一页' : fallback);

  function captureReturnState() {
    const view = S.view;
    if (view === 'business') {
      const b = S.business || {};
      return {
        view,
        business: {
          typeId: b.typeId || null, key: b.key || null, q: b.q || '',
          campaign: b.campaign || null, campaigns: b.campaigns || null,
        },
      };
    }
    if (view === 'techtree') {
      const t = S.techTree || {};
      return {
        view,
        techTree: {
          campaign: t.campaign || null, faction: t.faction || null,
          campaigns: t.campaigns || null, factions: t.factions || null,
          category: t.category || null,
        },
      };
    }
    if (view === 'table') {
      return {
        view, tableName: S.tableName || null, tableTab: S.tableTab || 'rows',
        rowsQ: (S.rows && S.rows.q) || '',
      };
    }
    if (view === 'tables') {
      return { view, tablesQ: (S.tables && S.tables.q) || '' };
    }
    if (view === 'projects') {
      const p = S.projects || {};
      return { view, projects: { currentId: p.currentId || null } };
    }
    return { view };
  }

  AP.pushReturnState = () => {
    navStack.push(captureReturnState());
    if (navStack.length > MAX_NAV_STACK) navStack.shift();
  };

  AP.discardReturnState = () => {
    navStack.pop();
  };

  function restoreReturnState(state) {
    const view = state && state.view ? state.view : 'overview';
    S.view = AP.views[view] ? view : 'overview';
    if (S.view === 'business') {
      const snap = state.business || {};
      if (!S.business) {
        S.business = {
          types: null, typeId: null, key: null, q: '', items: [], total: 0,
          offset: 0, loading: false, detail: null, projectId: null, projects: null,
          projectInfo: null, campaign: null, campaigns: null,
        };
      }
      Object.assign(S.business, {
        typeId: snap.typeId || null, key: snap.key || null, q: snap.q || '',
        campaign: snap.campaign || null, campaigns: snap.campaigns || null,
        detail: null, items: [], total: 0, offset: 0, loading: false,
      });
    } else if (S.view === 'techtree') {
      if (!S.techTree) {
        S.techTree = {
          campaign: null, faction: null, data: null, campaigns: null, factions: null,
          loading: false, category: null, nodeDetails: {},
        };
      }
      Object.assign(S.techTree, state.techTree || {}, { data: null, loading: false });
    } else if (S.view === 'table') {
      S.tableName = state.tableName || null;
      S.tableTab = state.tableTab || 'rows';
      S.tableDetail = null;
      S.dictionary = null;
      S.rows = {
        q: state.rowsQ || '', items: [], total: 0, offset: 0,
        columns: [], loading: false,
      };
    } else if (S.view === 'tables') {
      if (!S.tables) S.tables = { q: '', items: [], total: 0, offset: 0, loading: false };
      S.tables.q = state.tablesQ || '';
      S.tables.items = [];
      S.tables.total = 0;
      S.tables.offset = 0;
      S.tables.loading = false;
    } else if (S.view === 'projects') {
      if (!S.projects) S.projects = { items: null, currentId: null, detail: null, loading: false };
      S.projects.currentId = state.projects && state.projects.currentId ? state.projects.currentId : null;
      S.projects.detail = null;
      S.projects.items = null;
    }
  }

  AP.goBack = async () => {
    if (!navStack.length) return false;
    if (!confirmLeaveDictionary()) return true;
    const state = navStack.pop();
    AP.closeModal();
    restoreReturnState(state);
    window.scrollTo(0, 0);
    await renderView();
    return true;
  };

  AP.go = async (view, options = {}) => {
    if (!view) view = 'overview';
    if (!AP.views[view]) view = 'overview';
    if (!confirmLeaveDictionary()) return;
    if (!(options && options.keepReturnStack)) navStack.length = 0;
    AP.closeModal();
    S.view = view;
    if (view === 'business' && S.business) {
      S.business.typeId = null;
      S.business.key = null;
      S.business.q = '';
      S.business.items = [];
      S.business.total = 0;
      S.business.offset = 0;
      S.business.detail = null;
    }
    if (view === 'projects' && S.projects) {
      S.projects.currentId = null;
      S.projects.detail = null;
      S.projects.items = null;
    }
    if (view !== 'table') {
      S.tableName = null;
      S.tableDetail = null;
      S.dictionary = null;
    }
    window.scrollTo(0, 0);
    await renderView();
  };

  AP.openTable = async (name, tab) => {
    if (!name) return;
    if (!confirmLeaveDictionary()) return;
    AP.pushReturnState();
    AP.closeModal();
    S.view = 'table';
    S.tableName = name;
    S.tableTab = tab || 'rows';
    S.tableDetail = null;
    S.dictionary = null;
    S.rows = { q: '', items: [], total: 0, offset: 0, columns: [], loading: false };
    window.scrollTo(0, 0);
    await renderView();
  };

  // ---------- 导入与任务 ----------

  function packMetaText(item) {
    const meta = [];
    if (item.resource_only) meta.push('纯资源，只登记');
    else meta.push(`DB ${AP.fmtCount(item.db_file_count || 0)}`);
    if (item.loc_file_count) meta.push(`loc ${AP.fmtCount(item.loc_file_count)}`);
    if (item.size) meta.push(AP.fmtBytes(item.size));
    return esc(meta.join(' · '));
  }

  function importOfficialRowHtml(item) {
    return `<label class="pack-pick-row">
      <input type="checkbox" data-import-official="${esc(item.name)}" ${item.default_checked !== false ? 'checked' : ''} ${item.mandatory ? 'disabled' : ''}>
      <span class="faint small mono" style="min-width:22px">${esc(item.order || '')}</span>
      ${AP.packBadge(item.name, item.kind)}
      <span class="tag">官方</span>
      ${item.mandatory ? '<span class="tag">必需</span>' : ''}
      <span class="faint small">${packMetaText(item)}</span>
      ${item.error ? `<span class="small danger">索引解析失败：${esc(item.error)}</span>` : ''}
    </label>`;
  }

  function importModRowHtml(item) {
    const missing = item.exists === false;
    return `<label class="pack-pick-row">
      <input type="checkbox" data-import-mod="${esc(item.path || '')}" ${missing ? 'disabled' : 'checked'}>
      <span class="faint small mono" style="min-width:22px">${esc(item.order || '')}</span>
      ${AP.packBadge(item.name, item.kind)}
      <span class="tag">${esc(item.source_label || '工作区 Mod')}</span>
      <span class="faint small">${packMetaText(item)}</span>
      ${missing ? '<span class="tag error">文件不存在</span>' : ''}
      ${item.error ? `<span class="small danger">索引解析失败：${esc(item.error)}</span>` : ''}
    </label>`;
  }

  async function startImportWithSelection(selection) {
    const data = await AP.post('/api/snapshots/import', {
      official_packs: selection.official,
      mod_paths: selection.mods,
    });
    if (S._jobDoneTimer) { clearTimeout(S._jobDoneTimer); S._jobDoneTimer = null; }
    S.job = data.job || { id: data.id, state: 'queued', progress: 0, message: '排队中', logs: [], label: '导入游戏数据快照' };
    S._jobId = S.job.id || data.id;
    S._jobState = S.job.state || 'queued';
    S._jobHandled = false;
    S._dismissedJobs = S._dismissedJobs || new Set();
    S._dismissedJobs.delete(S._jobId);
    updateShell();
    renderJobDock();
    AP.toast(`已开始导入，本次加载 ${selection.official.length + selection.mods.length} 个 pack。`);
    schedulePoll(500);
  }

  AP.startImport = async () => {
    if (S.job && (S.job.state === 'queued' || S.job.state === 'running')) {
      AP.toast('已有导入任务正在运行');
      return;
    }
    let options;
    try {
      options = await AP.get('/api/snapshots/import-options');
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    const official = options.official || [];
    const mods = (options.mods || []).slice().sort((a, b) => (a.order || 0) - (b.order || 0));
    if (!official.length) {
      AP.toast('当前没有可加载的官方包', 'error');
      return;
    }
    const warnings = options.warnings || [];
    const html = `
      <div class="notice" style="margin-bottom:12px">只生成新的工作区快照，不会修改游戏目录、mod 文件或已有 pack。官方包和 Mod 的勾选只影响本次快照；<span class="code">data.pack</span> 是必需的基础包。Mod 的顺序来自工作区自己的加载清单，不使用也不修改游戏 <span class="code">used_mods.txt</span>。</div>
      ${warnings.length ? `<div class="notice warn" style="margin-bottom:12px">${warnings.map((text) => `<div>${esc(text)}</div>`).join('')}</div>` : ''}
      <div class="toolbar" style="margin-bottom:8px">
        <button class="btn btn-sm" id="import-select-all">全选</button>
        <button class="btn btn-sm" id="import-select-none">取消可选项</button>
        <span class="spacer"></span>
        <span id="import-selected-count" class="muted small"></span>
      </div>
      <div class="pack-pick-group"><div class="section-sub">官方包 <span class="muted">${AP.fmtCount(official.length)}</span></div><div class="pack-pick-list">${official.map(importOfficialRowHtml).join('')}</div></div>
      <div class="pack-pick-group">
        <div class="section-sub">工作区 Mod 清单 <span class="muted">${AP.fmtCount(mods.length)}</span> · 顺序即加载顺序，越靠后越优先</div>
        <div class="pack-pick-list">${mods.length ? mods.map(importModRowHtml).join('') : '<div class="empty-state">工作区 Mod 清单为空。请在「快照与图层」页点击「管理 Mod 清单」添加并排序。</div>'}</div>
      </div>`;
    const modal = AP.showModal({
      title: '生成快照：选择要加载的 pack',
      subtitle: '加载顺序：官方包按白名单顺序，随后按工作区 Mod 加载清单顺序。Mod 清单可在「快照与图层」页管理，勾选只影响本次新快照。',
      wide: true,
      html,
      actions: [
        { label: '取消' },
        {
          label: '开始生成快照', primary: true,
          onClick: async () => {
            const officialSelected = new Set(
              officialBoxes().filter((el) => el.checked).map((el) => el.dataset.importOfficial),
            );
            for (const name of options.mandatory || []) officialSelected.add(name);
            const modSelected = modBoxes().filter((el) => el.checked).map((el) => el.dataset.importMod);
            if (!officialSelected.size) throw new Error('至少选择一个官方包');
            await startImportWithSelection({
              official: Array.from(officialSelected),
              mods: modSelected,
            });
          },
        },
      ],
    });
    const body = modal.body;
    const officialBoxes = () => AP.$$('[data-import-official]', body);
    const modBoxes = () => AP.$$('[data-import-mod]', body);
    const updateCount = () => {
      const officialChecked = officialBoxes().filter((el) => el.checked).length;
      const modChecked = modBoxes().filter((el) => el.checked).length;
      const label = body.querySelector('#import-selected-count');
      if (label) label.textContent = `已选 ${AP.fmtCount(officialChecked)} 个官方包 · ${AP.fmtCount(modChecked)} 个 Mod`;
    };
    officialBoxes().forEach((el) => el.addEventListener('change', updateCount));
    modBoxes().forEach((el) => el.addEventListener('change', updateCount));
    const selectAll = body.querySelector('#import-select-all');
    if (selectAll) {
      selectAll.addEventListener('click', () => {
        officialBoxes().forEach((el) => { if (!el.disabled) el.checked = true; });
        modBoxes().forEach((el) => { if (!el.disabled) el.checked = true; });
        updateCount();
      });
    }
    const selectNone = body.querySelector('#import-select-none');
    if (selectNone) {
      selectNone.addEventListener('click', () => {
        officialBoxes().forEach((el) => { if (!el.disabled) el.checked = false; });
        modBoxes().forEach((el) => { if (!el.disabled) el.checked = false; });
        updateCount();
      });
    }
    updateCount();
  };

  AP.manageMods = async () => {
    let data;
    try {
      data = await AP.get('/api/mods');
    } catch (e) {
      AP.toast(e.message, 'error');
      return;
    }
    let managed = (data.managed || []).map((item) => ({ ...item }));
    const available = (data.available || []).map((item) => ({ ...item }));
    const warnings = data.warnings || [];
    const html = `
      <div class="notice" style="margin-bottom:12px">工作区 Mod 加载清单由工具自己维护，不使用也不修改游戏 <span class="code">used_mods.txt</span>。可添加来自游戏 data 目录、创意工坊、工作区 <span class="code">mod/pack</span> 和工作区导出的 pack。顺序从上到下即快照中的加载顺序，越靠后越优先。</div>
      ${warnings.length ? `<div class="notice warn" style="margin-bottom:12px">${warnings.map((text) => `<div>${esc(text)}</div>`).join('')}</div>` : ''}
      <div class="section-sub">已加载 Mod <span class="muted" id="mod-managed-count"></span></div>
      <div class="pack-pick-list" id="mod-managed-list"></div>
      <div class="section-sub" style="margin-top:14px">可添加的 Mod <span class="muted" id="mod-available-count"></span></div>
      <div class="pack-pick-list" id="mod-available-list"></div>`;
    const modal = AP.showModal({
      title: '管理 Mod 加载清单',
      subtitle: '顺序由工作区保存；生成快照时按这个顺序叠加，勾选只决定本次快照包含哪些 Mod。',
      wide: true,
      html,
      actions: [
        { label: '取消' },
        {
          label: '保存清单', primary: true,
          onClick: async () => {
            const missing = managed.find((item) => item.exists === false);
            if (missing) throw new Error('有 Mod 文件不存在，请先移除：' + missing.name);
            const saved = await AP.post('/api/mods', { paths: managed.map((item) => item.path) });
            AP.toast(`Mod 清单已保存（${(saved.managed || []).length} 个）`, 'success');
          },
        },
      ],
    });
    const body = modal.body;
    const renderMods = () => {
      const managedNames = new Set(managed.map((item) => String(item.name || '').toLowerCase()));
      const managedPaths = new Set(managed.map((item) => item.path));
      const addable = available.filter((item) =>
        !managedPaths.has(item.path) && !managedNames.has(String(item.name || '').toLowerCase()));
      const managedEl = body.querySelector('#mod-managed-list');
      const availableEl = body.querySelector('#mod-available-list');
      const managedCount = body.querySelector('#mod-managed-count');
      const availableCount = body.querySelector('#mod-available-count');
      if (managedCount) managedCount.textContent = `${AP.fmtCount(managed.length)} 个`;
      if (availableCount) availableCount.textContent = `${AP.fmtCount(addable.length)} 个`;
      if (managedEl) {
        managedEl.innerHTML = managed.length ? managed.map((item, idx) => `<div class="pack-pick-row mod-manage-row">
          <span class="faint small mono" style="min-width:22px">${idx + 1}</span>
          ${AP.packBadge(item.name, item.kind)}
          <span class="tag">${esc(item.source_label || '自定义路径')}</span>
          <span class="faint small">${packMetaText(item)}</span>
          ${item.exists === false ? '<span class="tag error">文件不存在</span>' : ''}
          ${item.error ? `<span class="small danger">索引解析失败：${esc(item.error)}</span>` : ''}
          <span class="spacer"></span>
          <button class="btn btn-sm" data-mod-act="up" data-mod-path="${esc(item.path)}" ${idx === 0 ? 'disabled' : ''}>↑</button>
          <button class="btn btn-sm" data-mod-act="down" data-mod-path="${esc(item.path)}" ${idx === managed.length - 1 ? 'disabled' : ''}>↓</button>
          <button class="btn btn-sm btn-danger" data-mod-act="remove" data-mod-path="${esc(item.path)}">移除</button>
          <span class="faint small mono mod-path">${esc(item.path)}</span>
        </div>`).join('') : '<div class="empty-state">还没有加载任何 Mod。请从下方可添加的 Mod 中选择。</div>';
      }
      if (availableEl) {
        availableEl.innerHTML = addable.length ? addable.map((item) => `<div class="pack-pick-row mod-manage-row">
          ${AP.packBadge(item.name, item.kind)}
          <span class="tag">${esc(item.source_label || '自定义路径')}</span>
          <span class="faint small">${packMetaText(item)}</span>
          <span class="spacer"></span>
          <button class="btn btn-sm" data-mod-add="${esc(item.path)}">添加</button>
          <span class="faint small mono mod-path">${esc(item.path)}</span>
        </div>`).join('') : '<div class="empty-state">没有发现更多可添加的 Mod。</div>';
      }
    };
    body.addEventListener('click', (ev) => {
      const action = ev.target.closest('[data-mod-act]');
      if (action) {
        const index = managed.findIndex((item) => item.path === action.dataset.modPath);
        if (index < 0) return;
        if (action.dataset.modAct === 'up' && index > 0) {
          [managed[index - 1], managed[index]] = [managed[index], managed[index - 1]];
        } else if (action.dataset.modAct === 'down' && index < managed.length - 1) {
          [managed[index + 1], managed[index]] = [managed[index], managed[index + 1]];
        } else if (action.dataset.modAct === 'remove') {
          const [removed] = managed.splice(index, 1);
          if (removed && removed.exists !== false && !available.some((item) => item.path === removed.path)) {
            available.push(removed);
          }
        }
        renderMods();
        return;
      }
      const add = ev.target.closest('[data-mod-add]');
      if (add) {
        const index = available.findIndex((item) => item.path === add.dataset.modAdd);
        if (index < 0) return;
        const [item] = available.splice(index, 1);
        managed.push(item);
        renderMods();
      }
    });
    renderMods();
  };

  function jobLogsHtml(logs) {
    const tail = (logs || []).slice(-8);
    return tail.length ? `<div class="job-log">${esc(tail.join('\n'))}</div>` : '';
  }

  function renderJobDock() {
    const root = $('#job-dock');
    if (!root) return;
    const job = S.job;
    if (!job || (S._dismissedJobs && S._dismissedJobs.has(job.id))) {
      root.innerHTML = '';
      return;
    }
    const running = job.state === 'queued' || job.state === 'running';
    const stateLabel = running ? '进行中' : job.state === 'done' ? '已完成' : '失败';
    const cls = job.state === 'error' ? ' error' : '';
    const summary = job.state === 'done' && job.result
      ? `${job.result.layers ? job.result.layers + ' 个 pack，' : ''}${job.result.tables ? job.result.tables + ' 张表，' : ''}${job.result.rows ? job.result.rows + ' 行，' : ''}${job.result.loc_keys ? job.result.loc_keys + ' loc，' : ''}${job.result.elapsed_seconds ? '用时 ' + job.result.elapsed_seconds + 's' : ''}`
      : '';
    root.innerHTML = `<div class="job-card">
      <div class="job-head">
        <strong>${esc(job.label || '后台任务')} · ${esc(stateLabel)}</strong>
        ${running ? '' : '<button class="btn btn-sm btn-ghost" id="job-close">关闭</button>'}
      </div>
      <div class="job-bar">${AP.progressHtml(job.progress || 0, job.state === 'error' ? 'red' : '')}</div>
      <div class="small muted">${esc(job.message || '')}${summary ? ' · ' + esc(summary) : ''}</div>
      ${job.error ? `<div class="job-error small">${esc(job.error)}</div>` : ''}
      ${jobLogsHtml(job.logs)}
    </div>`;
    const close = root.querySelector('#job-close');
    if (close) {
      close.addEventListener('click', () => {
        S._dismissedJobs = S._dismissedJobs || new Set();
        S._dismissedJobs.add(job.id);
        renderJobDock();
      });
    }
  }

  async function whenJobFinished(job) {
    let overviewError = null;
    try {
      await AP.refreshOverview();
    } catch (e) {
      overviewError = e;
    }
    if (job.state === 'done') {
      const sid = job.result && job.result.snapshot_id ? job.result.snapshot_id : '';
      if (S.view === 'overview' || S.view === 'snapshots') {
        await renderView();
        AP.toast(`新快照已生效${sid ? '：' + sid : ''}`, 'success');
      } else {
        AP.toast(`新快照已生效${sid ? '：' + sid : ''}`, 'success', {
          action: { label: '刷新当前视图', onClick: () => { renderView(); } },
          ms: 9000,
        });
      }
      if (S._jobDoneTimer) clearTimeout(S._jobDoneTimer);
      S._jobDoneTimer = setTimeout(() => {
        if (S.job && S.job.id === job.id) {
          S._dismissedJobs = S._dismissedJobs || new Set();
          S._dismissedJobs.add(job.id);
          renderJobDock();
          updateShell();
        }
      }, 8000);
    } else if (job.state === 'error') {
      AP.toast('导入失败：' + (job.error || '未知错误'), 'error');
      if (S.view === 'snapshots') {
        try { await renderView(); } catch (_) {}
      }
    }
    if (overviewError) {
      console.error('overview refresh failed', overviewError);
    }
  }

  async function handleJobSnapshot(job) {
    if (!job) {
      S.job = null;
      S._jobId = null;
      S._jobState = null;
      S._jobHandled = true;
      renderJobDock();
      return;
    }
    const isNew = job.id !== S._jobId;
    if (isNew) {
      if (S._jobDoneTimer) { clearTimeout(S._jobDoneTimer); S._jobDoneTimer = null; }
      S._jobId = job.id;
      S._jobState = null;
      S._jobHandled = false;
      S._dismissedJobs = S._dismissedJobs || new Set();
      S._dismissedJobs.delete(job.id);
    }
    S.job = job;
    const running = job.state === 'queued' || job.state === 'running';
    if (running) {
      S._jobState = job.state;
      renderJobDock();
      return;
    }
    if (!S._jobHandled) {
      S._jobHandled = true;
      S._jobState = job.state;
      renderJobDock();
      await whenJobFinished(job);
    } else {
      S._jobState = job.state;
      renderJobDock();
    }
  }

  function schedulePoll(delay) {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = setTimeout(pollStatus, delay);
  }

  async function pollStatus() {
    if (S._polling) return;
    S._polling = true;
    try {
      const [rpfmRes, jobRes] = await Promise.allSettled([
        AP.get('/api/rpfm/status'), AP.get('/api/jobs/latest'),
      ]);
      if (rpfmRes.status === 'fulfilled') S.rpfm = rpfmRes.value;
      if (jobRes.status === 'fulfilled') {
        await handleJobSnapshot(jobRes.value.job || null);
      }
      updateShell();
      if (S.view === 'settings' && AP.updateSettingsRpfmDom) AP.updateSettingsRpfmDom();
    } catch (e) {
      console.error(e);
    } finally {
      S._polling = false;
      const busy = S.job && (S.job.state === 'queued' || S.job.state === 'running');
      schedulePoll(busy ? 1200 : 3500);
    }
  }

  // ---------- 启动 ----------

  function bindShell() {
    AP.$$('.nav [data-view]').forEach((btn) => {
      btn.addEventListener('click', () => AP.go(btn.dataset.view));
    });
    const importBtn = $('#sidebar-import');
    if (importBtn) importBtn.addEventListener('click', () => AP.startImport());
    const rpfmPill = $('#rpfm-pill');
    if (rpfmPill) rpfmPill.dataset.nav = 'settings';
    const snapPill = $('#snapshot-pill');
    if (snapPill) snapPill.dataset.nav = 'snapshots';
    const projectPill = $('#project-pill');
    if (projectPill) projectPill.dataset.nav = 'projects';
    document.addEventListener('click', (ev) => {
      const nav = ev.target.closest('[data-nav]');
      if (nav) {
        ev.preventDefault();
        AP.go(nav.dataset.nav);
        return;
      }
      const manageMods = ev.target.closest('[data-action="manage-mods"]');
      if (manageMods) {
        if (manageMods.disabled) return;
        ev.preventDefault();
        AP.manageMods();
        return;
      }
      const imp = ev.target.closest('[data-action="import"]');
      if (imp) {
        if (imp.disabled) return;
        ev.preventDefault();
        AP.startImport();
        return;
      }
      const open = ev.target.closest('[data-open-table]');
      if (open) {
        if (open.disabled) return;
        ev.preventDefault();
        AP.openTable(open.dataset.openTable, open.dataset.openTab || 'rows');
      }
    });
    window.addEventListener('beforeunload', (ev) => {
      if (S.view === 'table' && S.tableTab === 'dictionary' && S.dictionary && S.dictionary.dirty) {
        ev.preventDefault();
        ev.returnValue = '';
      }
    });
  }

  async function init() {
    S._dismissedJobs = new Set();
    S._jobHandled = true;
    S._jobId = null;
    S._jobState = null;
    bindShell();
    const initial = (location.hash || '').replace(/^#/, '');
    S.view = (initial && AP.views[initial]) ? initial : 'overview';
    updateNavActive();
    const results = await Promise.allSettled([
      AP.get('/api/overview'),
      AP.get('/api/config'),
      AP.get('/api/rpfm/status'),
      AP.get('/api/jobs/latest'),
      AP.get('/api/project/session'),
    ]);
    if (results[0].status === 'fulfilled') S.overview = results[0].value;
    else AP.toast('读取概览失败：' + (results[0].reason && results[0].reason.message), 'error');
    if (results[1].status === 'fulfilled') S.config = results[1].value;
    if (results[2].status === 'fulfilled') S.rpfm = results[2].value;
    if (results[3].status === 'fulfilled') {
      const job = results[3].value.job || null;
      S.job = job;
      if (job) {
        S._jobId = job.id;
        S._jobState = job.state;
        S._jobHandled = !(job.state === 'queued' || job.state === 'running');
        if (!(job.state === 'queued' || job.state === 'running')) {
          S._dismissedJobs.add(job.id);
        }
      }
    }
    if (results[4].status === 'fulfilled') {
      S.session = results[4].value;
    }
    updateShell();
    renderJobDock();
    await renderView();
    schedulePoll(1200);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
