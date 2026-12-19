(() => {
  'use strict';

  const AP = window.AP = window.AP || {};
  AP.views = AP.views || {};
  AP.state = {
    overview: null,
    config: null,
    rpfm: null,
    session: null,
    job: null,
    view: 'overview',
    tableName: null,
    tableTab: 'rows',
    tableDetail: null,
    rows: { q: '', items: [], total: 0, offset: 0, columns: [], loading: false },
    dictionary: null,
    tables: { q: '', items: [], total: 0, offset: 0, loading: false },
    dictionaryList: { q: '', items: [], total: 0, offset: 0, loading: false },
    relations: { q: '', table: '', kind: '', items: [], total: 0, offset: 0, loading: false },
    loc: { q: '', items: [], total: 0, offset: 0, loading: false },
    resources: { q: '', type: '', items: [], total: 0, offset: 0, loading: false },
    techTree: { campaign: null, faction: null, data: null, campaigns: null, factions: null, loading: false, category: null, nodeDetails: {} },
    snapshots: { items: [], active: null, layers: [] },
    business: { types: null, typeId: null, key: null, q: '', items: [], total: 0, offset: 0, loading: false, detail: null, projectId: null, projects: null, projectInfo: null },
    projects: { items: null, currentId: null, detail: null, loading: false },
    jobs: {},
    modal: null,
  };

  AP.$ = (sel, root = document) => root.querySelector(sel);
  AP.$$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  AP.enc = encodeURIComponent;
  AP.debounce = (fn, ms = 250) => {
    let timer = null;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), ms);
    };
  };
  AP.esc = (value) => String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');

  AP.fmtVal = (value) => {
    if (value === null || value === undefined) return '';
    if (typeof value === 'object') return JSON.stringify(value);
    if (typeof value === 'boolean') return value ? 'true' : 'false';
    return String(value);
  };
  AP.fmtBytes = (n) => {
    if (n === null || n === undefined) return '-';
    const num = Number(n);
    if (!Number.isFinite(num)) return String(n);
    if (num < 1024) return num + ' B';
    if (num < 1024 * 1024) return (num / 1024).toFixed(1) + ' KB';
    if (num < 1024 * 1024 * 1024) return (num / 1024 / 1024).toFixed(1) + ' MB';
    return (num / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  };
  AP.fmtDate = (value) => {
    if (!value) return '-';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return String(value);
    return d.toLocaleString('zh-CN', { hour12: false });
  };
  AP.fmtCount = (n) => {
    const num = Number(n ?? 0);
    return Number.isFinite(num) ? num.toLocaleString('zh-CN') : String(n ?? '');
  };

  AP.packClass = (kind) => {
    if (kind === 'official') return 'pack-official';
    if (kind === 'local') return 'pack-local';
    if (kind === 'workshop') return 'pack-workshop';
    if (kind === 'project') return 'pack-project';
    return 'pack-other';
  };
  AP.packBadge = (pack, kind) => {
    if (!pack) return '<span class="pack-badge pack-other">?</span>';
    return `<span class="pack-badge ${AP.packClass(kind)}" title="${AP.esc(pack)}">${AP.esc(pack)}</span>`;
  };
  AP.DOC_LABEL = {
    official: '官方原文',
    verified: '已人工核对',
    ai_draft: 'AI 初稿待核对',
    todo: '待补充',
  };
  AP.docBadge = (status) => {
    const s = status || 'todo';
    return `<span class="doc-badge doc-${AP.esc(s)}">${AP.esc(AP.DOC_LABEL[s] || s)}</span>`;
  };
  AP.copyDoc = (doc) => ({
    text: doc && doc.text ? String(doc.text) : '',
    status: doc && doc.status ? doc.status : 'todo',
  });
  AP.docMeaningful = (doc) => !!(doc && ((doc.text || '').trim() || (doc.status && doc.status !== 'todo')));
  AP.emptyDoc = () => ({ text: '', status: 'todo' });

  AP.kvHtml = (data) => {
    const entries = Object.entries(data || {});
    if (!entries.length) return '<div class="empty-state">没有字段</div>';
    return entries.map(([key, value]) => {
      const text = AP.fmtVal(value);
      const rendered = value === null || value === undefined
        ? '<span class="null">null</span>'
        : AP.esc(text);
      return `<div class="kv"><div class="kv-key">${AP.esc(key)}</div><div class="kv-val">${rendered}</div></div>`;
    }).join('');
  };
  AP.progressHtml = (pct, cls = '') => {
    const p = Math.max(0, Math.min(100, Number(pct) || 0));
    return `<div class="progress ${cls}"><i style="width:${p}%"></i></div>`;
  };
  AP.coverageHtml = (cov) => {
    if (!cov || !cov.columns) return '<span class="muted small">无字段</span>';
    const pct = Math.round(100 * cov.documented_columns / cov.columns);
    return `<div class="coverage-cell">
      <span class="small">${AP.fmtCount(cov.documented_columns)}/${AP.fmtCount(cov.columns)} 字段有中文说明</span>
      <div class="progress green"><i style="width:${pct}%"></i></div>
      <div class="faint small">已核对 ${cov.verified_columns} · 初稿 ${cov.ai_draft_columns} · 待补 ${cov.todo_columns}</div>
    </div>`;
  };

  AP.toast = (message, type = 'info', options = {}) => {
    const root = AP.$('#toast-root');
    if (!root) return;
    const el = document.createElement('div');
    el.className = 'toast' + (type && type !== 'info' ? ' ' + type : '');
    const text = document.createElement('div');
    text.textContent = String(message);
    el.appendChild(text);
    let timer = null;
    const dismiss = () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      el.remove();
    };
    const arm = () => {
      if (options.sticky === true) return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(dismiss, 3000);
    };
    if (options.action) {
      const btn = document.createElement('button');
      btn.className = 'btn btn-sm';
      btn.textContent = options.action.label;
      btn.addEventListener('click', () => {
        try { options.action.onClick(); } finally { dismiss(); }
      });
      el.appendChild(btn);
    }
    const close = document.createElement('button');
    close.className = 'toast-close';
    close.textContent = '×';
    close.title = '关闭';
    close.addEventListener('click', dismiss);
    el.appendChild(close);
    root.appendChild(el);
    el.addEventListener('mouseenter', () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
    });
    el.addEventListener('mouseleave', arm);
    arm();
  };

  AP.closeModal = () => {
    if (AP.state.modal) {
      try { AP.state.modal.overlay.remove(); } catch (_) {}
      AP.state.modal = null;
    }
  };
  AP.showModal = ({ title, subtitle = '', html = '', wide = false, actions = [] }) => {
    AP.closeModal();
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
      <div class="modal ${wide ? 'wide' : ''}">
        <div class="modal-head">
          <div><h2 class="modal-title">${AP.esc(title)}</h2>${subtitle ? `<div class="modal-sub">${AP.esc(subtitle)}</div>` : ''}</div>
          <button class="btn btn-sm btn-ghost" data-modal-close>关闭</button>
        </div>
        <div class="modal-body">${html}</div>
        ${actions.length ? '<div class="modal-actions"></div>' : ''}
      </div>`;
    const modal = overlay.querySelector('.modal');
    const body = overlay.querySelector('.modal-body');
    const close = () => AP.closeModal();
    overlay.querySelector('[data-modal-close]').addEventListener('click', close);
    if (actions.length) {
      const actionBar = overlay.querySelector('.modal-actions');
      actions.forEach((action) => {
        const btn = document.createElement('button');
        btn.className = 'btn' + (action.primary ? ' btn-primary' : '') + (action.danger ? ' btn-danger' : '');
        btn.textContent = action.label;
        btn.addEventListener('click', async () => {
          if (btn.disabled) return;
          btn.disabled = true;
          try {
            const result = action.onClick ? await action.onClick(close) : undefined;
            if (result !== false) close();
          } catch (e) {
            if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
          } finally {
            btn.disabled = false;
          }
        });
        actionBar.appendChild(btn);
      });
    }
    document.body.appendChild(overlay);
    AP.state.modal = { overlay, body, close };
    return AP.state.modal;
  };

  AP.promptChangeNote = ({ title = '修改说明（可选）', subtitle = '' } = {}) => new Promise((resolve) => {
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.style.zIndex = '60';
    overlay.innerHTML = `
      <div class="modal" style="width:min(620px,100%)">
        <div class="modal-head">
          <div><h2 class="modal-title">${AP.esc(title)}</h2>${subtitle ? `<div class="modal-sub">${AP.esc(subtitle)}</div>` : ''}</div>
          <button class="btn btn-sm btn-ghost" data-note-cancel>取消</button>
        </div>
        <div class="modal-body">
          <div class="field">
            <label class="field-label" for="change-note-input">修改说明</label>
            <textarea id="change-note-input" class="input" rows="3" placeholder="可选：这次改了什么、为什么改"></textarea>
            <div class="field-hint">说明只记录在工程这次操作里，不影响游戏数据；留空直接提交。</div>
          </div>
        </div>
        <div class="modal-actions">
          <button class="btn" data-note-cancel>取消</button>
          <button class="btn btn-primary" data-note-submit>提交</button>
        </div>
      </div>`;
    document.body.appendChild(overlay);
    const input = overlay.querySelector('#change-note-input');
    const finish = (value) => {
      overlay.remove();
      resolve(value);
    };
    overlay.querySelectorAll('[data-note-cancel]').forEach((btn) => {
      btn.addEventListener('click', () => finish(null));
    });
    overlay.querySelector('[data-note-submit]').addEventListener('click', () => finish(input.value.trim()));
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault();
        finish(input.value.trim());
      } else if (ev.key === 'Escape') {
        ev.preventDefault();
        finish(null);
      }
    });
    setTimeout(() => { try { input.focus(); } catch (_) { /* optional */ } }, 0);
  });

  AP.api = async (method, path, body) => {
    const opts = { method, headers: { Accept: 'application/json' } };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw new Error('无法连接本地工作台服务：' + e.message);
    }
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (!res.ok) {
      const err = new Error(data.error || ('HTTP ' + res.status));
      err.status = res.status;
      err.code = data.code || '';
      throw err;
    }
    return data;
  };
  AP.get = (path) => AP.api('GET', path);
  const NOTE_POST_PATHS = new Set([
    '/api/project/changes', '/api/project/file-changes',
    '/api/object/change', '/api/object/section/change',
    '/api/object/advanced-fields',
    '/api/object/row/add', '/api/object/row/clone',
    '/api/object/effect/save', '/api/project/business-operation',
    '/api/model/slot/apply', '/api/model/slots/apply',
    '/api/model/variant/apply', '/api/model/card/apply', '/api/model/rename',
    '/api/unitcard/save',
    '/api/action/unit/apply', '/api/action/table/create',
    '/api/business/faction/add-building-chain', '/api/business/building-chain/add-building',
    '/api/business/building-chain/clone', '/api/business/unit/create',
    '/api/business/faction/clone',
    '/api/startpos/import',
    '/api/ui/save',
  ]);
  const NOTE_POST_LABELS = {
    '/api/project/changes': '写入工程改动',
    '/api/project/file-changes': '写入资源文件改动',
    '/api/object/change': '编辑业务字段',
    '/api/object/section/change': '编辑关联区',
    '/api/object/advanced-fields': '编辑更多字段',
    '/api/object/row/add': '新增业务对象',
    '/api/object/row/clone': '克隆业务对象',
    '/api/object/effect/save': '保存效果语义/数值',
    '/api/project/business-operation': '批量/业务操作',
    '/api/model/slot/apply': '替换模型部件',
    '/api/model/slots/apply': '保存模型部件预览',
    '/api/model/variant/apply': '更换模型 key',
    '/api/model/card/apply': '更换单位卡',
    '/api/unitcard/save': '保存生成单位卡',
    '/api/action/unit/apply': '更换兵种动作',
    '/api/action/table/create': '创建组合动作表',
    '/api/business/faction/add-building-chain': '派系添加建筑链',
    '/api/business/building-chain/add-building': '建筑链添加建筑',
    '/api/business/building-chain/clone': '克隆建筑链',
    '/api/business/unit/create': '从零新建兵种',
    '/api/business/faction/clone': '克隆派系数据',
    '/api/startpos/import': '写入生成的 startpos',
    '/api/model/rename': '重命名模型',
    '/api/ui/save': '保存 UI 布局',
  };
  AP.post = async (path, body = {}) => {
    let payload = body && typeof body === 'object' && !Array.isArray(body) ? body : {};
    if (NOTE_POST_PATHS.has(path) && !Object.prototype.hasOwnProperty.call(payload, 'note')) {
      const note = await AP.promptChangeNote({ subtitle: NOTE_POST_LABELS[path] || '' });
      if (note === null) {
        const err = new Error('已取消提交');
        err.canceled = true;
        throw err;
      }
      payload = Object.assign({}, payload, { note });
    }
    return AP.api('POST', path, payload);
  };
  AP.put = (path, body = {}) => AP.api('PUT', path, body);
  AP.del = (path) => AP.api('DELETE', path);

  AP.download = async (path, body, fallbackName = 'download.bin') => {
    const opts = { method: 'POST', headers: { Accept: '*/*' } };
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      throw new Error('无法连接本地工作台服务：' + e.message);
    }
    if (!res.ok) {
      let data = {};
      try { data = await res.json(); } catch (_) {}
      const err = new Error(data.error || ('HTTP ' + res.status));
      err.status = res.status;
      err.code = data.code || '';
      throw err;
    }
    const disposition = res.headers.get('Content-Disposition') || '';
    let filename = fallbackName;
    const star = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
    const plain = /filename="?([^";]+)"?/i.exec(disposition);
    if (star) {
      try { filename = decodeURIComponent(star[1]); } catch (_) {}
    } else if (plain) {
      filename = plain[1];
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename || fallbackName;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    return { size: blob.size, filename: link.download };
  };

  AP.setHeader = (eyebrow, title, subtitle) => {
    const e = AP.$('#page-eyebrow');
    const t = AP.$('#page-title');
    const s = AP.$('#page-subtitle');
    if (e) e.textContent = eyebrow || '';
    if (t) t.textContent = title || '';
    if (s) s.textContent = subtitle || '';
  };

  AP.query = (params) => {
    const usp = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') usp.set(k, v);
    });
    const s = usp.toString();
    return s ? '?' + s : '';
  };
  AP.bindRootEvent = (root, type, key, handler) => {
    const prop = '_wb_' + key + '_' + type;
    if (root[prop]) root.removeEventListener(type, root[prop]);
    root[prop] = handler;
    root.addEventListener(type, handler);
  };

  AP.renderSource = (source, opts = {}) => {
    if (!source) return '<span class="faint">未知来源</span>';
    const bits = [];
    if (source.kind === 'project') {
      bits.push('<span class="pack-badge pack-project" title="工程文件">工程文件</span>');
      if (source.project_revision) bits.push(`<span class="faint small">修订 ${AP.esc(source.project_revision)}</span>`);
      if (source.layer_name) bits.push(`<span class="faint small">层：${AP.esc(source.layer_name)}</span>`);
      const label = source.source_type_label || source.source_type;
      if (label) bits.push(`<span class="faint small">${AP.esc(label)}</span>`);
      if (source.source_detail) bits.push(`<span class="faint small" title="${AP.esc(source.source_detail)}">来源细节</span>`);
      if (source.base_source) {
        const basePack = source.base_source.pack || source.base_source.file || '?';
        bits.push(`<span class="faint small">原来源：</span>${AP.packBadge(basePack, source.base_source.kind)}`);
      }
      return `<span class="source-line">${bits.join(' ')}</span>`;
    }
    bits.push(AP.packBadge(source.pack, source.kind));
    if (source.file) bits.push(`<span class="file code" title="${AP.esc(source.file)}">${AP.esc(source.file)}</span>`);
    if (source.is_datacore) bits.push('<span class="tag datacore">datacore</span>');
    if (opts.layer) bits.push(`<span class="faint small">第 ${AP.esc(source.layer_id)} 层</span>`);
    return `<span class="source-line">${bits.join('')}</span>`;
  };
  AP.rpfmClass = (state) => {
    if (!state) return 'off';
    if (state.running) return 'ok';
    if (state.state === 'starting') return 'warn';
    if (state.state === 'error') return 'err';
    return 'off';
  };
  AP.rpfmLabel = (state) => {
    const tr = (text) => (AP.i18n ? AP.i18n.t(text) : text);
    if (!state) return tr('RPFM：检查中');
    if (state.running) {
      const owner = state.ownership === 'external' ? tr('外部') : tr('工具启动');
      return `${tr('RPFM：运行中')}${state.version ? ' v' + state.version : ''} · ${owner}`;
    }
    if (state.state === 'starting') return tr('RPFM：启动中');
    if (state.state === 'error') return tr('RPFM：异常');
    return tr('RPFM：未运行');
  };

})();
