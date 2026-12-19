(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;

  const CAMPAIGN_LABELS = {
    main_attila: 'main_attila（大战役）',
    bel_attila: 'bel_attila',
    cha_attila: 'cha_attila',
    pro_attila: 'pro_attila',
  };

  function state() {
    if (!S.startpos) {
      S.startpos = {
        campaign: 'main_attila', packPath: '', validation: null,
        status: null, busy: false,
      };
    }
    return S.startpos;
  }

  function campaignLabel(id) {
    return CAMPAIGN_LABELS[id] || id || '';
  }

  function normalizePath(path) {
    return String(path || '').trim().replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();
  }

  function pathInside(path, dir) {
    if (!path || !dir) return false;
    const p = normalizePath(path);
    const d = normalizePath(dir);
    return p === d || p.startsWith(d + '\\');
  }

  function issueText(issue) {
    if (typeof issue === 'string') return issue;
    if (!issue || typeof issue !== 'object') return String(issue || '');
    if (issue.message) return String(issue.message);
    if (issue.text) return String(issue.text);
    if (issue.detail) return String(issue.detail);
    return JSON.stringify(issue);
  }

  function validationHtml(validation) {
    if (!validation) return '';
    const issues = Array.isArray(validation.issues) ? validation.issues : [];
    if (validation.state && validation.state !== 'finished') {
      return `<div class="notice warn small">校验作业尚未完成（状态：${esc(validation.state)}）。稍后可以点「刷新状态」再校验一次。</div>`;
    }
    if (!issues.length) {
      return `<div class="notice success small">校验完成，没有发现问题。</div>`;
    }
    return `<div class="notice warn small">
      <div><b>校验发现 ${AP.fmtCount(issues.length)} 条问题：</b></div>
      <div class="startpos-issue-list">${issues.slice(0, 30).map((issue) => `<div>${esc(issueText(issue))}</div>`).join('')}${issues.length > 30 ? `<div class="faint">还有 ${AP.fmtCount(issues.length - 30)} 条未显示。</div>` : ''}</div>
    </div>`;
  }

  function currentFilesHtml(status) {
    const files = status.startpos_files || [];
    const rows = files.map((file) => `<tr>
      <td class="mono small">${esc(file.campaign || '')}</td>
      <td class="mono small" style="word-break:break-all">${esc(file.path || '')}</td>
      <td class="num">${esc(AP.fmtBytes(file.size || 0))}</td>
      <td>${file.operation ? `<span class="tag modified">${esc(file.operation)}</span>` : '<span class="faint">原版/基线</span>'}</td>
      <td>${AP.renderSource(file.source)}</td>
      <td><button class="btn btn-sm" data-startpos-open-resource="${esc(file.path || '')}">查看/下载</button></td>
    </tr>`).join('');
    return `<div class="table-wrap"><table class="sys-table">
      <thead><tr><th>战役</th><th>路径</th><th>大小</th><th>操作</th><th>来源</th><th></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" class="muted">当前工程/快照中还没有 startpos.esf。</td></tr>'}</tbody>
    </table></div>`;
  }

  function cleanupHtml(status, st, inGameData) {
    const items = (status.cleanup || []).map((item) => `<div class="startpos-cleanup-item">
      <span class="tag ${item.exists ? 'warning' : ''}">${item.exists ? '存在' : '不存在'}</span>
      <div><div class="small">${esc(item.label || '')}</div>
        <div class="mono small faint" style="word-break:break-all">${esc(item.path || '')}</div></div>
    </div>`).join('');
    const packLine = inGameData
      ? `<div class="startpos-cleanup-item">
          <span class="tag warning">生成源包</span>
          <div><div class="small">生成源包（使用后可手动移走或禁用）</div>
            <div class="mono small faint" style="word-break:break-all">${esc(st.packPath || '')}</div></div>
        </div>`
      : '';
    return `<div class="startpos-cleanup-list">
      ${items || '<div class="faint small">没有可显示的清理路径。</div>'}
      ${packLine}
    </div>`;
  }

  function sessionSummary() {
    const session = S.session || {};
    if (!session.open_project_id) {
      return '<span class="faint">当前没有打开工程；校验和生成仍可用，但收集结果后需先打开工程才能写入。</span>';
    }
    const layer = (session.layers || []).find((item) => item.id === session.current_layer_id);
    const ready = !!session.edit_ready;
    return `当前工程：<b>${esc((session.project && session.project.name) || session.open_project_id)}</b>
      · 当前编辑层：<b>${esc((layer && layer.name) || '—')}</b>
      ${ready ? '<span class="tag info">可写入</span>' : '<span class="tag warning">当前不可编辑</span>'}`;
  }

  function activeHtml(status) {
    const active = status.state;
    if (!active) return '';
    return `<div class="notice warn small">
      <div><b>startpos 生成任务已启动：${esc(campaignLabel(active.campaign))}</b>
        ${active.job !== undefined && active.job !== null ? `<span class="faint"> · 作业 #${esc(active.job)}</span>` : ''}</div>
      <div class="startpos-state-line">生成源包：<span class="mono">${esc(active.pack_path || '')}</span></div>
      <div class="startpos-state-line">开始时间：${esc(active.started_at || '')}</div>
      <div class="startpos-state-line">生成包必须在游戏 data 下并已启用；工作台不会替你复制或启动游戏。请手动启动 Attila（如果它没有自动启动），等生成结束并完全退出游戏后，再点「收集结果」。</div>
      <div class="startpos-state-line">等待期间尽量不要在其它页面执行会重开 RPFM pack 的操作。若 RPFM finish 失败，收集时会直接读取 AppData 里的 startpos.esf。</div>
      <div class="toolbar" style="margin-top:8px">
        <button class="btn btn-primary" data-startpos-collect>收集结果</button>
        <button class="btn" data-startpos-cancel>取消生成</button>
      </div>
    </div>`;
  }

  function resultHtml(status, st, importReady) {
    const result = status.result;
    if (!result || result.campaign !== st.campaign) return '';
    const warning = result.warning ? `<div class="notice warn small" style="margin-top:8px">${esc(result.warning)}</div>` : '';
    const finishFailed = result.finish && result.finish.ok === false
      ? '<div class="faint small" style="margin-top:4px">RPFM finish 没有成功；已直接读取 AppData 生成的 startpos.esf。</div>'
      : '';
    const imported = !!result.imported;
    const buttonTitle = imported
      ? '这个结果已加入过工程；如需再次加入，请重新生成'
      : (importReady ? '写入当前工程当前编辑层' : '请先在工程页打开工程并选择当前编辑层');
    return `<div class="notice success small">
      <div><b>已收集 startpos：${esc(campaignLabel(result.campaign))}</b>
        ${imported ? '<span class="tag info">已加入工程</span>' : '<span class="tag warning">未加入工程</span>'}</div>
      <div class="startpos-state-line">大小：${esc(AP.fmtBytes(result.size || 0))} · SHA256：<span class="mono">${esc(result.sha256 || '')}</span></div>
      <div class="startpos-state-line">缓存文件：<span class="mono">${esc(result.cache_path || '')}</span></div>
      <div class="startpos-state-line">来源：<span class="mono">${esc(result.source_path || '')}</span></div>
      ${warning}${finishFailed}
      <div class="toolbar" style="margin-top:8px">
        <button class="btn btn-primary" data-startpos-import
          ${(!importReady || imported) ? 'disabled' : ''}
          title="${esc(buttonTitle)}">加入当前工程当前编辑层</button>
        <span class="faint small">${importReady ? '只写入 campaigns/&lt;campaign&gt;/startpos.esf；不会写入 start_pos_* 源表。' : '当前工程不可写入。'}</span>
      </div>
    </div>`;
  }

  function sourceInspectionHtml(result) {
    const factions = (result.factions || []).filter((item) => item.playable);
    const regions = result.unowned_regions || [];
    const factionRows = factions.map((item) => `<tr>
      <td class="mono small">${esc(item.key)}</td>
      <td class="mono small">${esc(item.id)}</td>
      <td class="mono small">${esc(item.leader_id || '')}</td>
      <td class="num">${esc(item.character_count)}</td>
      <td class="num">${esc(item.region_count)}</td>
      <td class="num">${esc(item.army_unit_count)}</td>
    </tr>`).join('');
    const regionRows = regions.map((item) => `<tr>
      <td class="mono small">${esc(item.region || '')}</td>
      <td class="mono small">${esc(item.id || '')}</td>
      <td class="mono small">${esc(item.settlement_id || '')}</td>
      <td class="mono small">${esc(item.settlement_key || '')}</td>
      <td class="mono small">${esc(item.cultural_originator || '')}</td>
    </tr>`).join('');
    return `<div class="stack" style="gap:12px;max-height:70vh;overflow:auto">
      <div class="notice small">源表包 <span class="mono">${esc(result.pack_path || '')}</span> · 战役 <span class="mono">${esc(result.campaign || '')}</span>。这里只检查 startpos 源表；当前工程里尚未生成进游戏的派系不会出现在源表包里。</div>
      <div><h3 class="section-title">可作为模板的可玩派系（${AP.fmtCount(factions.length)}）</h3>
        <div class="table-wrap" style="max-height:340px;overflow:auto"><table class="sys-table">
          <thead><tr><th>派系 key</th><th>ID</th><th>领袖 ID</th><th>角色数</th><th>控制地区</th><th>陆军单位</th></tr></thead>
          <tbody>${factionRows || '<tr><td colspan="6" class="muted">没有可玩派系。</td></tr>'}</tbody>
        </table></div>
      </div>
      <div><h3 class="section-title">当前无主地区（${AP.fmtCount(regions.length)}）</h3>
        <div class="table-wrap" style="max-height:260px;overflow:auto"><table class="sys-table">
          <thead><tr><th>地区 key</th><th>地区 ID</th><th>定居点 ID</th><th>定居点 key</th><th>文化源</th></tr></thead>
          <tbody>${regionRows || '<tr><td colspan="5" class="muted">没有无主地区。</td></tr>'}</tbody>
        </table></div>
      </div>
    </div>`;
  }

  function sourceTemplateHtml(source) {
    if (!source) {
      return '<div class="faint small">还没有抽取源表包。抽取后会得到一个包含 db/start_pos_* 和 victory_objectives.txt 的模板源包；它来自游戏当前 startpos，不能反推当前工程里的新增派系。</div>';
    }
    const files = Array.isArray(source.files) ? source.files : [];
    return `<div class="notice success small">
      <div><b>最近抽取的 startpos 源表包</b> <span class="tag info">${esc(source.campaign || '')}</span></div>
      <div class="startpos-state-line">路径：<span class="mono">${esc(source.path || '')}</span></div>
      <div class="startpos-state-line">文件数：${esc(AP.fmtCount(source.file_count || 0))} · 大小：${esc(AP.fmtBytes(source.size || 0))} · 抽取时间：${esc(source.extracted_at || '')}</div>
      ${source.warning ? `<div class="notice warn small" style="margin-top:6px">${esc(source.warning)}</div>` : ''}
      <div class="toolbar" style="margin-top:8px">
        <button class="btn btn-sm" data-startpos-use-source="${esc(source.path || '')}">把此路径填入源包输入框</button>
        <button class="btn btn-sm" data-startpos-inspect-source="${esc(source.path || '')}">检查可玩派系 / 无主地区</button>
        <span class="faint small">开始生成前仍需手动复制到游戏 data 目录。</span>
      </div>
      ${files.length ? `<details style="margin-top:6px"><summary class="small">查看源表文件（${AP.fmtCount(files.length)}）</summary>
        <div class="mono small faint" style="word-break:break-all;margin-top:4px">${files.slice(0, 40).map((f) => esc(f)).join('<br>')}${files.length > 40 ? `<br>…还有 ${AP.fmtCount(files.length - 40)} 个` : ''}</div>
      </details>` : ''}
    </div>`;
  }

  async function renderStartpos(root) {
    try { await AP.refreshProjectSession(); } catch (_) { /* 页面仍可用于校验和生成 */ }
    const st = state();
    AP.setHeader('Startpos', '生成与写入', '选择已有生成源包，走游戏本体生成 startpos.esf，再把结果写入当前工程；不在这里编辑 start_pos_* 源表。');
    let status;
    try {
      status = await AP.get('/api/startpos' + AP.query({ campaign: st.campaign }));
    } catch (e) {
      root.innerHTML = `<div class="notice error">${esc(e.message || String(e))}</div>`;
      return;
    }
    st.status = status;
    const campaigns = status.campaigns || Object.keys(CAMPAIGN_LABELS);
    if (status.state && status.state.campaign) {
      st.campaign = status.state.campaign;
      if (status.state.pack_path) st.packPath = status.state.pack_path;
    } else if (!campaigns.includes(st.campaign)) {
      st.campaign = campaigns[0] || 'main_attila';
    }
    if (status.campaign !== st.campaign) {
      try {
        status = await AP.get('/api/startpos' + AP.query({ campaign: st.campaign }));
        st.status = status;
      } catch (_) { /* 保留上一份状态 */ }
    }
    const active = status.state;
    const gameRunning = !!status.game_running;
    const inGameData = pathInside(st.packPath, status.game_data_path);
    const session = S.session || {};
    const importReady = !!(session.edit_ready && session.open_project_id && session.current_layer_id !== null);
    const campaignOptions = campaigns.map((id) => (
      `<option value="${esc(id)}" ${id === st.campaign ? 'selected' : ''}>${esc(campaignLabel(id))}</option>`
    )).join('');
    const resultOtherCampaign = status.result && status.result.campaign !== st.campaign
      ? `<div class="faint small" style="margin-top:6px">最近收集结果属于 ${esc(campaignLabel(status.result.campaign))}；切换到那个战役可查看并加入工程。</div>`
      : '';
    const startDisabled = !!active || gameRunning || st.busy;
    const startTitle = active
      ? '已有正在等待收集的 startpos 生成任务'
      : (gameRunning ? 'Attila 正在运行，请先退出游戏再开始生成' : '');
    root.innerHTML = `
      <div class="notice small">
        这里处理 <span class="mono">startpos.esf</span> 的生成与写入。第一版使用已有生成源包，不编辑 <span class="mono">start_pos_*</span> 源表；修改 startpos 只对新战役生效。
        <strong>startpos 不是工作台直接生成的：</strong>开始生成后必须启动一次 Attila，让游戏本体完成生成并完全退出，之后才能收集结果。
        工作台不会写或删游戏目录，生成源包复制、游戏启动和临时文件清理都需要你手动完成。
      </div>
      <div class="startpos-project-line small">${sessionSummary()}</div>

      <div class="card panel" style="margin-top:12px">
        <div class="section-head">
          <div><h3 class="section-title">当前 startpos 文件</h3>
            <div class="section-sub">当前工程/快照视角里的 startpos.esf。工程里只有最终 ESF，不包含生成源表。</div></div>
          <div class="toolbar"><button class="btn btn-sm" data-startpos-refresh>刷新状态</button></div>
        </div>
        ${currentFilesHtml(status)}
      </div>

      <div class="card panel" style="margin-top:12px">
        <div class="section-head">
          <div><h3 class="section-title">startpos 源表包抽取</h3>
            <div class="section-sub">从游戏当前 startpos 抽取 start_pos_* 源表和 victory_objectives.txt，作为模板派生/重新生成的起点。</div></div>
          <div class="toolbar">
            <button class="btn btn-sm" data-startpos-extract-source ${active || st.busy ? 'disabled' : ''}>抽取源表包</button>
          </div>
        </div>
        <div class="notice small">
          抽取结果保存在工作台缓存目录，不会写入游戏 data，也不会修改当前工程。抽取内容取决于游戏当前加载的 startpos/mod；如果游戏当前 startpos 里没有某个派系，源表里也不会有。
        </div>
        <div style="margin-top:10px">${sourceTemplateHtml(status.source_template)}</div>
      </div>

      ${status.derived_faction ? `<div class="card panel" style="margin-top:12px">
        <div class="section-head">
          <div><h3 class="section-title">新派系 startpos 源表包</h3>
            <div class="section-sub">由「克隆为可玩新派系」生成；内含新派系 startpos 源表和必要的 DB 源文件。</div></div>
        </div>
        <div class="notice success small">
          <div><b>最近生成：</b><span class="mono">${esc(status.derived_faction.faction || '')}</span>
            · ID <span class="mono">${esc(status.derived_faction.faction_id || '')}</span>
            · 目标地区 <span class="mono">${esc(status.derived_faction.target_region || '')}</span></div>
          <div class="startpos-state-line">源表包：<span class="mono" style="word-break:break-all">${esc(status.derived_faction.pack_path || '')}</span></div>
          <div class="startpos-state-line">角色 ${esc(status.derived_faction.characters || 0)} · 陆军单位 ${esc(status.derived_faction.land_units || 0)} · 科技 ${esc(status.derived_faction.technologies || 0)} · 校验问题 ${esc((status.derived_faction.validation_issues || []).length)}</div>
          <div class="toolbar" style="margin-top:8px">
            <button class="btn btn-sm" data-startpos-use-source="${esc(status.derived_faction.pack_path || '')}">把此路径填入源包输入框</button>
            <span class="faint small">先手动复制到游戏 data 目录；源包生成后必须启动一次 Attila 完成 startpos 生成，再收集结果。章节任务/派系脚本已写入当前工程。</span>
          </div>
        </div>
      </div>` : ''}

      <div class="card panel" style="margin-top:12px">
        <div class="section-head">
          <div><h3 class="section-title">生成源包</h3>
            <div class="section-sub">需要的源包一般包含 db/start_pos_*、victory_objectives.txt、campaigns 行，以及这些表引用的 DB。当前工程里的最终 ESF 不能反推源表。</div></div>
        </div>
        <div class="startpos-form">
          <div class="field">
            <label class="field-label" for="startpos-pack-path">生成源包（.pack，需在游戏 data 目录下）</label>
            <div class="toolbar">
              <input id="startpos-pack-path" class="input mono" value="${esc(st.packPath || '')}" placeholder="选择游戏 data 下的 startpos 生成源包…" autocomplete="off" ${active ? 'disabled' : ''}>
              <button class="btn" id="startpos-pick-pack" ${active ? 'disabled' : ''}>选择 pack…</button>
            </div>
            <div class="field-hint">工作台不会把源包复制进游戏目录；请先手动复制并确认它在启动器/加载列表中启用，再选择游戏 data 里的那一份。</div>
            ${st.packPath && !inGameData ? `<div class="notice warn small" style="margin-top:8px">当前路径不在游戏 data 下。校验可以执行，但「开始生成」前需要先手动复制到 <span class="mono">${esc(status.game_data_path || '')}</span> 并选择那份文件。</div>` : ''}
            ${inGameData ? `<div class="field-hint">当前源包位于游戏 data。<span class="mono">${esc(status.game_data_path || '')}</span></div>` : ''}
          </div>
          <div class="field">
            <label class="field-label" for="startpos-campaign">战役</label>
            <select id="startpos-campaign" class="input" style="max-width:320px" ${active ? 'disabled' : ''}>${campaignOptions}</select>
            <div class="field-hint">startpos 只对新开战役生效；当前工程/快照里的 startpos 文件可在上方查看。</div>
          </div>
        </div>
        <div class="toolbar" style="margin-top:10px">
          <button class="btn" data-startpos-validate ${active || st.busy ? 'disabled' : ''}>校验生成源</button>
          <button class="btn btn-primary" data-startpos-start ${startDisabled ? 'disabled' : ''} title="${esc(startTitle)}">开始生成</button>
          ${active ? '<button class="btn" data-startpos-refresh>刷新状态</button>' : ''}
          ${gameRunning ? '<span class="tag warning">Attila 正在运行</span>' : ''}
        </div>
        <div class="startpos-flow-note faint small">
          <b>流程：</b>校验 → 开始生成 → 手动启动游戏（如果未自动启动）→ 游戏结束并完全退出 → 收集结果 → 加入当前工程当前编辑层。
          生成期间不要执行其它会重开 RPFM pack 的操作；RPFM 的 finish_startpos 失败时，工作台会直接读取 AppData 里的生成文件。
        </div>
        <div style="margin-top:10px">${validationHtml(st.validation)}</div>
        ${active ? activeHtml(status) : resultHtml(status, st, importReady)}
        ${resultOtherCampaign}
      </div>

      <div class="card panel" style="margin-top:12px">
        <div class="section-head">
          <div><h3 class="section-title">清理提醒</h3>
            <div class="section-sub">以下文件由游戏/RPFM/生成回调产生；工作台不会自动删除，需要你在生成完成后手动清理或移走。</div></div>
        </div>
        ${cleanupHtml(status, st, inGameData)}
        <div class="notice warn small" style="margin-top:10px">
          尤其要清理 <span class="mono">user.script.txt</span>。它如果残留，可能导致后续启动自动关闭游戏。清理后再启动游戏验证。
        </div>
      </div>`;
    bindStartpos(root, st);
  }

  function bindStartpos(root, st) {
    const packInput = root.querySelector('#startpos-pack-path');
    if (packInput) {
      packInput.addEventListener('input', () => {
        st.packPath = packInput.value.trim();
      });
    }
    root.querySelectorAll('[data-startpos-refresh]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (st.busy) return;
        await renderStartpos(root);
      });
    });
    root.querySelectorAll('[data-startpos-open-resource]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (AP.resourceViews && AP.resourceViews.openResourceModal) {
          AP.resourceViews.openResourceModal(btn.dataset.startposOpenResource);
        }
      });
    });
    const pick = root.querySelector('#startpos-pick-pack');
    if (pick) {
      pick.addEventListener('click', () => {
        if (!AP.openPathPicker) {
          AP.toast('路径选择器不可用', 'error');
          return;
        }
        AP.openPathPicker('file', 'startpos-pack-path', {
          title: '选择 startpos 生成源包',
          hint: '在实际生成前，请把这个 .pack 手动复制到游戏 data 目录并在加载器中启用，然后选择游戏 data 里的那一份。',
          onSelect: async (path) => {
            st.packPath = path;
            try { await renderStartpos(root); } catch (_) {}
          },
        });
      });
    }
    const campaignSelect = root.querySelector('#startpos-campaign');
    if (campaignSelect) {
      campaignSelect.addEventListener('change', async () => {
        st.campaign = campaignSelect.value;
        st.validation = null;
        try { await renderStartpos(root); } catch (_) {}
      });
    }
    const runAction = async (btn, work) => {
      if (st.busy) return;
      st.busy = true;
      btn.disabled = true;
      try {
        await work();
      } catch (e) {
        if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
      } finally {
        st.busy = false;
        if (S.view === 'startpos') {
          try { await renderStartpos(root); } catch (_) {}
        }
      }
    };
    const extractSourceBtn = root.querySelector('[data-startpos-extract-source]');
    if (extractSourceBtn) {
      extractSourceBtn.addEventListener('click', () => runAction(extractSourceBtn, async () => {
        const result = await AP.post('/api/startpos/extract-source', { campaign: st.campaign });
        AP.toast(`已抽取 startpos 源表包（${AP.fmtCount(result.file_count || 0)} 个文件）`, 'success', { ms: 6000 });
      }));
    }
    root.querySelectorAll('[data-startpos-use-source]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        st.packPath = btn.dataset.startposUseSource || '';
        try { await renderStartpos(root); } catch (_) {}
      });
    });
    root.querySelectorAll('[data-startpos-inspect-source]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (st.busy) return;
        btn.disabled = true;
        try {
          const result = await AP.post('/api/startpos/inspect-source', {
            pack_path: btn.dataset.startposInspectSource || '', campaign: st.campaign,
          });
          AP.showModal({
            title: 'startpos 源表包检查',
            subtitle: '可选模板派系与无主地区',
            wide: true,
            html: sourceInspectionHtml(result),
            actions: [{ label: '关闭' }],
          });
        } catch (e) {
          AP.toast(e.message || String(e), 'error');
        } finally {
          btn.disabled = false;
        }
      });
    });
    const validateBtn = root.querySelector('[data-startpos-validate]');
    if (validateBtn) {
      validateBtn.addEventListener('click', () => runAction(validateBtn, async () => {
        st.packPath = (root.querySelector('#startpos-pack-path') || {}).value
          ? root.querySelector('#startpos-pack-path').value.trim() : st.packPath;
        if (!st.packPath) throw new Error('请先选择 startpos 生成源包');
        st.validation = await AP.post('/api/startpos/validate', {
          pack_path: st.packPath, campaign: st.campaign,
        });
      }));
    }
    const startBtn = root.querySelector('[data-startpos-start]');
    if (startBtn) {
      startBtn.addEventListener('click', () => runAction(startBtn, async () => {
        st.packPath = (root.querySelector('#startpos-pack-path') || {}).value
          ? root.querySelector('#startpos-pack-path').value.trim() : st.packPath;
        if (!st.packPath) throw new Error('请先选择 startpos 生成源包');
        const started = await AP.post('/api/startpos/start', {
          pack_path: st.packPath, campaign: st.campaign,
        });
        st.validation = null;
        AP.toast(`startpos 生成已启动${started.job !== undefined && started.job !== null ? `（作业 #${started.job}）` : ''}`, 'success', { ms: 7000 });
      }));
    }
    root.querySelectorAll('[data-startpos-collect]').forEach((btn) => {
      btn.addEventListener('click', () => runAction(btn, async () => {
        const result = await AP.post('/api/startpos/collect', { campaign: st.campaign });
        AP.toast(`已收集 startpos：${AP.fmtBytes(result.size || 0)}`, 'success', { ms: 7000 });
      }));
    });
    root.querySelectorAll('[data-startpos-cancel]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (!window.confirm('取消当前 startpos 生成任务？')) return;
        runAction(btn, async () => {
          await AP.post('/api/startpos/cancel', {});
          AP.toast('已取消 startpos 生成任务', 'success');
        });
      });
    });
    const importBtn = root.querySelector('[data-startpos-import]');
    if (importBtn) {
      importBtn.addEventListener('click', () => runAction(importBtn, async () => {
        await AP.post('/api/startpos/import', { campaign: st.campaign });
        await AP.refreshProjectSession();
        AP.toast('已把生成的 startpos.esf 写入当前工程当前编辑层', 'success', { ms: 7000 });
      }));
    }
  }

  V.startpos = renderStartpos;
})();
