(() => {
  'use strict';

  const AP = window.AP;
  const S = AP.state;
  const V = AP.views;
  const esc = AP.esc;
  const CARD_WIDTH = 256;
  const CARD_HEIGHT = 608;
  const CARD_ASPECT = 64 / 152;
  const CARD_FOV = 28;

  function state() {
    if (!S.unitcard) {
      S.unitcard = {
        type: 'units', key: '', rowKey: '', preview: null, error: '',
        loading: false, partVisible: {}, partErrors: {},
        render: null, cardKey: '', token: 0,
        outputSignature: null,
        useMasks: true,
        poseLabel: '',
        poseFrame: null,
        cameraPreset: 'official',
        lightingPreset: 'official',
      };
    }
    return S.unitcard;
  }

  function cardKeyFor(unitKey) {
    const base = String(unitKey || 'unit').replace(/^cj_/i, '')
      .replace(/[^A-Za-z0-9_.-]+/g, '_').slice(0, 90);
    return `cj_card_${base || 'unit'}`;
  }

  function cleanupRender(st) {
    const render = st && st.render;
    st.render = null;
    if (!render) return;
    try { if (render.cleanup) render.cleanup(); } catch (_) {}
  }

  function clearOutputPreview(root, st, statusText) {
    const output = root.querySelector('#unitcard-output');
    if (output) {
      output.removeAttribute('src');
      output.style.display = 'none';
    }
    const empty = root.querySelector('#unitcard-output-empty');
    if (empty) empty.style.display = '';
    const zoom = root.querySelector('#unitcard-output-zoom');
    if (zoom) zoom.disabled = true;
    st.outputSignature = null;
    if (statusText) {
      const status = root.querySelector('#unitcard-render-status');
      if (status) status.textContent = statusText;
    }
  }

  function variantRowLabel(row) {
    const role = row.unit_role_label || row.unit_role || '';
    const parts = [];
    if (role) parts.push(role);
    if (row.variant) parts.push(row.variant);
    if (row.unit_card) parts.push('card: ' + row.unit_card);
    return parts.join(' · ') || row.row_key || '';
  }

  V.unitcard = async (root) => {
    const st = state();
    try { await AP.refreshProjectSession(); } catch (_) {}
    cleanupRender(st);
    if (!st.key) {
      renderEntry(root, st);
      return;
    }
    renderPage(root, st);
    await loadPreview(root, st);
  };

  AP.unitCardViews = {
    open: async (target) => {
      const st = state();
      st.type = 'units';
      st.key = String((target && target.key) || '');
      st.rowKey = String((target && target.rowKey) || '');
      st.preview = null;
      st.error = '';
      st.loading = false;
      st.token += 1;
      st.poseLabel = '';
      st.poseFrame = null;
      AP.pushReturnState();
      await AP.go('unitcard', { keepReturnStack: true });
      if (S.view !== 'unitcard') AP.discardReturnState();
    },
  };

  function renderEntry(root, st) {
    AP.setHeader('单位卡生成', '生成单位卡', '步兵默认游戏 STAND，骑兵默认骑乘姿势，武器使用原生插槽');
    const prefill = S.business && S.business.typeId === 'units' ? (S.business.key || '') : '';
    root.innerHTML = `
      <div class="card panel">
        <div class="section-head">
          <div><h3 class="section-title">生成单位卡</h3>
            <div class="section-sub">独立页面。步兵默认使用游戏 STAND，骑兵默认使用骑乘姿势，也可选择其他游戏动作片段；武器、盾牌和弹药优先按 VMD 的原生 attach_point 挂接。骑乘姿势的坐骑放在骑手下方，非骑乘姿势和战犬/动物仍放在人物旁边。</div></div>
        </div>
        <div class="notice small">
          也可以从兵种详情页点击“生成单位卡”进入，会自动带入当前兵种和当前 variant 行。这里手动输入兵种 key 后加载。
        </div>
        <div class="toolbar" style="margin-top:10px">
          <input id="unitcard-unit-key" class="input" value="${esc(prefill)}" placeholder="输入兵种 key，例如 cj_archer_3_longbow" autocomplete="off">
          <button class="btn btn-sm btn-primary" id="unitcard-load">加载兵种</button>
          <span class="spacer"></span>
          <button class="btn btn-sm" id="unitcard-goto-units">去业务对象 → 兵种</button>
        </div>
      </div>`;
    const input = root.querySelector('#unitcard-unit-key');
    const load = root.querySelector('#unitcard-load');
    if (load) load.addEventListener('click', async () => {
      const key = input ? input.value.trim() : '';
      if (!key) { AP.toast('请输入兵种 key', 'error'); return; }
      try {
        const info = await AP.get('/api/model/info' + AP.query({ type: 'units', key }));
        if (info.system !== 'vmd_variants') throw new Error('该兵种没有可生成的模型');
        st.key = key;
        st.rowKey = info.selected_row_key || '';
        st.preview = null;
        st.error = '';
        st.partVisible = {};
        st.partErrors = {};
        st.poseLabel = '';
        st.poseFrame = null;
        renderPage(root, st);
        await loadPreview(root, st);
      } catch (e) {
        AP.toast(e.message || String(e), 'error');
      }
    });
    const goto = root.querySelector('#unitcard-goto-units');
    if (goto) goto.addEventListener('click', () => AP.go('business'));
    if (input) input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); if (load) load.click(); }
    });
  }

  function renderPage(root, st) {
    cleanupRender(st);
    const preview = st.preview;
    const sessionReady = !!(S.session && S.session.edit_ready);
    AP.setHeader(
      '单位卡生成',
      preview ? `${preview.unit_key || st.key}` : (st.key || '生成单位卡'),
      preview ? `模型姿势 · ${(preview.pose_selected && preview.pose_selected.name) || '默认姿势'} · ${preview.variant || ''}` : '模型姿势渲染',
    );
    if (!preview) {
      root.innerHTML = `
        <div class="toolbar">
          <button class="btn btn-sm" id="unitcard-back">${AP.backLabel('← 返回')}</button>
          <button class="btn btn-sm" id="unitcard-change-unit">更换兵种</button>
        </div>
        <div class="card panel">
          ${st.error
            ? `<div class="notice error">${esc(st.error)}</div>
               <div style="margin-top:10px"><button class="btn btn-sm" id="unitcard-retry">重新加载</button></div>`
            : '<div class="empty-state">加载单位完整兵模…</div>'}
        </div>`;
      bindShellButtons(root, st);
      return;
    }
    const rows = preview.variant_rows || [];
    const parts = preview.parts || [];
    const companions = preview.companions || [];
    const currentCard = preview.card || {};
    const poseSelected = preview.pose_selected || null;
    const poseIsStanding = !!(poseSelected && (poseSelected.standing || poseSelected.label === 'standing'));
    let poseOptions = (preview.pose_options || []).slice();
    if (poseSelected && !poseOptions.some((item) => item.label === poseSelected.label)) {
      poseOptions.unshift({ label: poseSelected.label, name: poseSelected.name || poseSelected.label });
    }
    const poseOptionsHtml = poseOptions.map((item) => (
      `<option value="${esc(item.label || '')}" ${poseSelected && item.label === poseSelected.label ? 'selected' : ''}>${esc(item.name || item.label || '')}</option>`
    )).join('');
    const poseFrameMax = poseSelected ? Math.max(0, Number(poseSelected.frame_count || 1) - 1) : 0;
    const variantOptions = rows.map((row) => (
      `<option value="${esc(row.row_key || '')}" ${row.row_key === preview.row_key ? 'selected' : ''}>${esc(variantRowLabel(row))}</option>`
    )).join('');
    const partsHtml = parts.map((part, index) => {
      const label = (part.slot_path || []).join(' / ') || part.name || part.path || '';
      const hand = part.hand ? ` · ${part.hand}` : '';
      const role = part.role_label ? ` · ${part.role_label}` : '';
      return `<label class="unitcard-part" title="${esc(part.path || '')}">
        <input type="checkbox" data-unitcard-part="${index}" ${st.partVisible[index] === false ? '' : 'checked'}>
        <span class="mono small">${esc(label)}</span>
        <span class="faint small">${esc(part.attach_point || '')}${esc(hand)}${esc(role)}</span>
        <span class="unitcard-part-error tag error" data-unitcard-part-error="${index}" style="display:none">加载失败</span>
      </label>`;
    }).join('');
    root.innerHTML = `
      <div class="toolbar">
        <button class="btn btn-sm" id="unitcard-back">${AP.backLabel('← 返回')}</button>
        <button class="btn btn-sm" id="unitcard-change-unit">更换兵种</button>
        <span class="spacer"></span>
        ${sessionReady
          ? '<span class="faint small">当前有可编辑工程；保存会写入文件 + unit_variants.unit_card</span>'
          : '<span class="notice small">当前没有可编辑工程；可以预览、拍照，但不能保存。</span>'}
      </div>
      <div class="unitcard-layout">
        <div class="card panel unitcard-stage">
          <div class="section-head">
            <div><h3 class="section-title">完整兵模</h3>
              <div class="section-sub">Three.js 交互预览（用于构图和部件显隐）；最终卡面请用 Blender 拍照。默认步兵为游戏 STAND、骑兵为骑乘姿势，可在右侧切换为当前兵种的其他动作并选帧；身体有骨架和权重，武器、盾牌、弹药按原生 attach_point 挂到骨架插槽。官方镜头预设按身体取景，盾牌和长武器可能出框；正面/侧面预设会把盾牌一起纳入取景。滚轮可缩小，鼠标左键旋转、滚轮缩放、右键平移。</div></div>
          </div>
          <div class="unitcard-canvas-wrap" id="unitcard-canvas-wrap">
            <canvas id="unitcard-canvas"></canvas>
            <div class="unitcard-canvas-status" id="unitcard-load-status">准备加载…</div>
          </div>
          <div class="toolbar" style="margin-top:8px">
            <button class="btn btn-sm" id="unitcard-reset-camera">重置相机</button>
            <button class="btn btn-sm" id="unitcard-capture">快速预览</button>
            <button class="btn btn-sm btn-primary" id="unitcard-blender-render" ${preview.blender && preview.blender.available ? '' : 'disabled'} title="${preview.blender && preview.blender.available ? '用 Blender headless 渲染当前视角和部件' : '未找到 Blender；请在设置页配置 blender_path'}">Blender 拍照</button>
            <span class="spacer"></span>
            <span id="unitcard-render-status" class="faint small">${preview.blender && preview.blender.available ? 'Blender 可用' : 'Blender 不可用'}</span>
          </div>
        </div>
        <div class="stack unitcard-controls">
          <div class="card panel">
            <div class="section-head"><div><h3 class="section-title">兵种与卡面</h3></div></div>
            <div class="kv"><div class="kv-key">兵种</div><div class="kv-val"><span class="mono">${esc(preview.unit_key)}</span></div></div>
            <div class="kv"><div class="kv-key">变体行</div><div class="kv-val small">
              <select id="unitcard-variant-row" class="input">${variantOptions}</select>
            </div></div>
            <div class="kv"><div class="kv-key">当前 variant</div><div class="kv-val mono small">${esc(preview.variant || '—')}</div></div>
            <div class="kv"><div class="kv-key">当前卡面</div><div class="kv-val" id="unitcard-current-card">
              ${currentCard.image ? `<img class="unitcard-current-thumb" src="${currentCard.image}" alt="${esc(currentCard.key || '')}"><span class="mono small">${esc(currentCard.key || '')}</span>` : '<span class="faint small">未设置</span>'}
            </div></div>
            <div class="kv"><div class="kv-key">骨架</div><div class="kv-val mono small">${esc(preview.skeleton || '—')}</div></div>
            ${preview.colors && preview.colors.primary
              ? `<div class="kv"><div class="kv-key">阵营染色</div><div class="kv-val small">
                  <span class="unitcard-swatch" style="background:#${esc(preview.colors.primary)}"></span>
                  <span class="unitcard-swatch" style="background:#${esc(preview.colors.secondary || preview.colors.primary)}"></span>
                  <span class="unitcard-swatch" style="background:#${esc(preview.colors.tertiary || preview.colors.primary)}"></span>
                  <span class="faint">${esc(preview.colors.source || '')}</span>
                </div></div>`
              : ''}
            ${companions.length
              ? `<div class="notice small">卡面会一起渲染：${companions.map((item) => `${esc(item.name || item.kind || '')}（${esc(item.variant || item.key || '')}）`).join('、')}。坐骑保持模型静止并放到骑手下方；战犬/动物保持模型静止放在人物旁边，不套用骑手骨架。</div>`
              : ''}
            ${preview.blender && preview.blender.available
              ? '<div class="notice small">Blender headless 可用。点击「Blender 拍照」会用当前视角和部件显隐做最终渲染；导出的 GLB 带骨架和权重，Blender 会以可编辑 Armature 导入；服装/盾牌/头盔/武器会按阵营制服色套用 Mask 染色。</div>'
              : '<div class="notice warn small">未找到 Blender。请在设置页配置 blender_path，或把便携版 Blender 放到 data/tools；当前只能使用 Three.js 快速预览。</div>'}
            ${(preview.warnings || []).length ? `<div class="notice warn small">${esc(preview.warnings[0].message || preview.warnings[0].code || '')}</div>` : ''}
          </div>
          <div class="card panel">
            <div class="section-head"><div><h3 class="section-title">模型部件</h3>
              <div class="section-sub">勾选要出现在卡面中的骑手部件。身体/衣服/头盔/头发按当前游戏姿势随骨架摆放；武器、盾牌、箭袋等优先使用 VMD attach_point 的原生骨架插槽，只有缺少插槽时才回退到手骨偏移。坐骑/战犬来自单独的 mounts/animal VMD，骑乘姿势坐骑放在骑手下方，非骑乘姿势和动物放在人物旁边，不在本列表的骑手部件中。Blender 最终渲染使用带骨架和权重的 GLB。</div></div></div>
            <div class="unitcard-parts">${partsHtml || '<div class="empty-state">没有解析到部件。</div>'}</div>
          </div>
          <div class="card panel">
            <div class="section-head"><div><h3 class="section-title">模型姿势</h3>
              <div class="section-sub">默认步兵使用游戏 STAND，骑兵使用骑乘姿势；需要时从当前兵种的动作片段中选择其他动作并拖动帧。姿势只用于本次静态卡面，不写回游戏动画或动作表。</div></div></div>
            ${poseSelected ? `
              <div class="field">
                <label class="field-label" for="unitcard-pose-label">姿势</label>
                <select id="unitcard-pose-label" class="input">${poseOptionsHtml}</select>
              </div>
              ${poseIsStanding ? `
                <div class="notice small">当前为固定站姿（备用）。选择游戏动作后可拖动帧选择动作时刻。</div>
              ` : `
                <div class="field">
                  <label class="field-label" for="unitcard-pose-frame">帧 <span id="unitcard-pose-frame-value">${Number(poseSelected.frame || 0)}</span> / ${poseFrameMax}</label>
                  <input id="unitcard-pose-frame" type="range" min="0" max="${poseFrameMax}" step="1" value="${Number(poseSelected.frame || 0)}" style="width:100%">
                </div>
                <div class="kv"><div class="kv-key">动作来源</div><div class="kv-val mono small">${esc(poseSelected.anim || '')}</div></div>
                <div class="kv"><div class="kv-key">动作片段</div><div class="kv-val mono small">${esc(poseSelected.fragment || '—')}</div></div>
                <div class="kv"><div class="kv-key">播放信息</div><div class="kv-val small">${Number(poseSelected.fps || 0).toFixed(1)} fps · ${AP.fmtCount(poseSelected.frame_count || 0)} 帧 · ${Number(poseSelected.play_time || 0).toFixed(2)} s</div></div>
              `}
            ` : `<div class="notice warn small">${esc(preview.pose_error || '当前兵种没有可用的动作片段，使用固定站姿。')}</div>`}
            ${preview.pose_error && poseSelected ? `<div class="notice warn small">${esc(preview.pose_error)}</div>` : ''}
          </div>
          <div class="card panel">
            <div class="section-head"><div><h3 class="section-title">镜头与灯光</h3>
              <div class="section-sub">镜头预设影响卡面构图；灯光预设同时影响 Three.js 预览和 Blender 拍照。</div></div></div>
            <div class="field">
              <label class="field-label" for="unitcard-camera-preset">镜头</label>
              <select id="unitcard-camera-preset" class="input">
                <option value="official" ${st.cameraPreset === 'official' ? 'selected' : ''}>官方兵牌（3/4 全身）</option>
                <option value="front" ${st.cameraPreset === 'front' ? 'selected' : ''}>正面（不含主武器取景）</option>
                <option value="side" ${st.cameraPreset === 'side' ? 'selected' : ''}>侧面（3/4 近侧视）</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="unitcard-lighting-preset">灯光</label>
              <select id="unitcard-lighting-preset" class="input">
                <option value="official" ${st.lightingPreset === 'official' ? 'selected' : ''}>官方兵牌（暖主光 + 冷补光）</option>
                <option value="studio" ${st.lightingPreset === 'studio' ? 'selected' : ''}>工作室（中性）</option>
                <option value="sun" ${st.lightingPreset === 'sun' ? 'selected' : ''}>日光（暖色）</option>
              </select>
            </div>
          </div>
          <div class="card panel">
            <div class="section-head"><div><h3 class="section-title">材质加载报告</h3>
              <div class="section-sub">Blender 拍照后显示本次上传的材质贴图通道和缺失文件。</div></div></div>
            <div id="unitcard-material-report"><div class="empty-state small">尚未渲染。Blender 完成后显示实际加载结果。</div></div>
          </div>
          <div class="card panel">
            <div class="section-head"><div><h3 class="section-title">保存单位卡</h3>
              <div class="section-sub">保存上方当前输出预览为 64×152 PNG，写入 ui/units/icons/ 并更新 unit_variants.unit_card。</div></div></div>
            <div class="field">
              <label class="field-label" for="unitcard-card-key">新单位卡 key *</label>
              <input id="unitcard-card-key" class="input mono" value="${esc(st.cardKey || cardKeyFor(preview.unit_key))}" autocomplete="off">
              <div class="field-hint" id="unitcard-card-key-warning"></div>
            </div>
            ${rows.length > 1 ? `<label class="checkbox-row"><input type="checkbox" id="unitcard-apply-all">
              同时应用到该兵种所有 variant 行（${AP.fmtCount(rows.length)} 行）</label>` : ''}
            <label class="checkbox-row"><input type="checkbox" id="unitcard-use-masks" ${st.useMasks !== false ? 'checked' : ''}>
              Blender 拍照时应用阵营 Mask 染色（服装/盾牌/头盔/武器）</label>
            <div class="unitcard-output-row">
              <div class="unitcard-output-box"><span class="faint small">输出预览</span>
                <img id="unitcard-output" alt="生成单位卡预览" title="点击查看大图" style="display:none">
                <span id="unitcard-output-empty" class="faint small">点击 Blender 拍照或快速预览</span>
              </div>
              <div class="unitcard-output-actions">
                <button class="btn btn-sm" id="unitcard-output-zoom" disabled>查看大图</button>
                <button class="btn btn-sm btn-primary" id="unitcard-save" ${sessionReady ? '' : 'disabled'}>保存单位卡</button>
                <button class="btn btn-sm" id="unitcard-capture-2">快速预览</button>
              </div>
            </div>
            <div class="notice small" style="margin-top:8px">
              默认步兵使用游戏 STAND，骑兵使用骑乘姿势；选择其他动作后取自当前兵种的动作片段，切换动作或帧会重新载入场景。武器、盾牌和弹药优先使用原生 attach_point 插槽（VMD weapon_XX 对应骨架 bn_weapon_XX），缺少插槽时才回退到手骨偏移。骑乘姿势的坐骑放在骑手下方，非骑乘姿势的坐骑以及战犬放在人物旁边。Blender 拍照使用当前视角与部件显隐；调整后请重新渲染。建议使用 cj_card_ 前缀；如果 key 已存在，会覆盖该 PNG，可能影响使用同一卡面的其他兵种。
            </div>
          </div>
        </div>
      </div>`;
    bindShellButtons(root, st);
    const variantSelect = root.querySelector('#unitcard-variant-row');
    if (variantSelect) variantSelect.addEventListener('change', async () => {
      st.rowKey = variantSelect.value;
      st.preview = null;
      st.error = '';
      st.partVisible = {};
      st.partErrors = {};
      st.poseLabel = '';
      st.poseFrame = null;
      renderPage(root, st);
      await loadPreview(root, st);
    });
    const poseSelect = root.querySelector('#unitcard-pose-label');
    if (poseSelect) poseSelect.addEventListener('change', async () => {
      st.poseLabel = poseSelect.value;
      st.poseFrame = null;
      await loadPreview(root, st);
    });
    const poseFrame = root.querySelector('#unitcard-pose-frame');
    if (poseFrame) {
      poseFrame.addEventListener('input', () => {
        const value = root.querySelector('#unitcard-pose-frame-value');
        if (value) value.textContent = poseFrame.value;
      });
      poseFrame.addEventListener('change', async () => {
        st.poseLabel = poseSelect ? poseSelect.value : st.poseLabel;
        st.poseFrame = Number(poseFrame.value);
        await loadPreview(root, st);
      });
    }
    root.querySelectorAll('[data-unitcard-part]').forEach((input) => {
      input.addEventListener('change', () => {
        const index = Number(input.dataset.unitcardPart);
        st.partVisible[index] = input.checked;
        const render = st.render;
        if (render && render.partObjects && render.partObjects[index]) {
          render.partObjects[index].visible = input.checked;
        }
      });
    });
    const keyInput = root.querySelector('#unitcard-card-key');
    if (keyInput) keyInput.addEventListener('input', () => updateCardKeyWarning(root, st));
    updateCardKeyWarning(root, st);
    mountUnitRenderer(root, st);
  }

  function bindShellButtons(root, st) {
    const back = root.querySelector('#unitcard-back');
    if (back) back.addEventListener('click', async () => {
      st.token += 1;
      cleanupRender(st);
      if (!(await AP.goBack())) {
        if (st.key) await AP.openBusinessObject('units', st.key);
        else await AP.go('overview');
      }
    });
    const change = root.querySelector('#unitcard-change-unit');
    if (change) change.addEventListener('click', () => {
      st.key = '';
      st.rowKey = '';
      st.preview = null;
      st.error = '';
      st.loading = false;
      st.cardKey = '';
      st.token += 1;
      cleanupRender(st);
      renderEntry(root, st);
    });
    const retry = root.querySelector('#unitcard-retry');
    if (retry) retry.addEventListener('click', async () => {
      await loadPreview(root, st);
    });
  }

  function updateCardKeyWarning(root, st) {
    const input = root.querySelector('#unitcard-card-key');
    const holder = root.querySelector('#unitcard-card-key-warning');
    if (!input || !holder) return;
    const preview = st.preview || {};
    const value = input.value.trim();
    let message = '';
    if (value && value === (preview.card_key || '')) {
      message = '这个 key 是当前卡面，保存会覆盖原 PNG。';
    } else if (value && !value.startsWith('cj_')) {
      message = '建议使用 cj_ 前缀的新 key，避免覆盖原版卡面。';
    }
    holder.textContent = message;
  }

  async function loadPreview(root, st) {
    if (!st.key) return;
    const token = ++st.token;
    st.loading = true;
    st.error = '';
    st.preview = null;
    st.partVisible = {};
    st.partErrors = {};
    st.cardKey = '';
    st.outputSignature = null;
    renderPage(root, st);
    try {
      const data = await AP.get('/api/unitcard/preview' + AP.query({
        type: 'units', key: st.key, row_key: st.rowKey || undefined,
        action: st.poseLabel || undefined,
        frame: st.poseFrame === null || st.poseFrame === undefined ? undefined : st.poseFrame,
      }));
      if (token !== st.token || S.view !== 'unitcard') return;
      st.preview = data;
      st.partVisible = {};
      (data.parts || []).forEach((_part, index) => { st.partVisible[index] = true; });
      st.rowKey = data.row_key || st.rowKey;
      st.cardKey = cardKeyFor(data.unit_key);
      if (data.pose_selected) {
        st.poseLabel = data.pose_selected.label || '';
        st.poseFrame = data.pose_selected.standing
          ? null
          : (Number(data.pose_selected.frame) || 0);
      } else {
        st.poseLabel = data.pose || 'standing';
        st.poseFrame = null;
      }
      st.loading = false;
      renderPage(root, st);
    } catch (e) {
      if (token !== st.token || S.view !== 'unitcard') return;
      st.loading = false;
      st.error = e.message || String(e);
      renderPage(root, st);
    }
  }

  function currentDataUrl(st) {
    const render = st && st.render;
    if (!render) throw new Error('3D 场景还没有加载完成');
    if (render.loading) throw new Error('3D 场景还在加载，请稍等');
    render.controls.update();
    render.renderer.render(render.scene, render.camera);
    return render.renderer.domElement.toDataURL('image/png');
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = '';
    const chunk = 0x8000;
    for (let index = 0; index < bytes.length; index += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(index, index + chunk));
    }
    return btoa(binary);
  }

  function currentPreviewSignature(st) {
    const render = st && st.render;
    const camera = render && render.camera;
    const parts = st.partVisible || {};
    return JSON.stringify({
      camera: camera ? [
        camera.position.toArray().map((value) => Number(value.toFixed(5))),
        camera.quaternion.toArray().map((value) => Number(value.toFixed(5))),
        Number(camera.fov.toFixed(4)),
      ] : null,
      parts: Object.keys(parts).sort().map((key) => [key, !!parts[key]]),
      masks: st.useMasks !== false,
      lighting: st.lightingPreset || 'official',
      cameraPreset: st.cameraPreset || 'official',
      pose: [st.poseLabel || '', st.poseFrame === null || st.poseFrame === undefined ? null : st.poseFrame],
    });
  }

  async function exportUnitCardGlb(st) {
    const THREE = window.THREE;
    const render = st && st.render;
    if (!THREE || !THREE.GLTFExporter) throw new Error('GLTFExporter 没有加载');
    if (!render) throw new Error('3D 场景还没有加载完成');
    if (render.loading) throw new Error('3D 场景还在加载，请稍等');
    render.controls.update();
    const signature = currentPreviewSignature(st);
    let exportScene = typeof render.buildExportScene === 'function'
      ? render.buildExportScene()
      : null;
    if (!exportScene) {
      exportScene = new THREE.Scene();
      exportScene.name = 'unitcard';
      exportScene.add(render.rootGroup.clone(true));
    }
    const camera = new THREE.PerspectiveCamera(
      render.camera.fov, CARD_ASPECT, render.camera.near, render.camera.far,
    );
    camera.name = 'unitcard_camera';
    camera.position.copy(render.camera.position);
    camera.quaternion.copy(render.camera.quaternion);
    camera.updateMatrixWorld(true);
    exportScene.add(camera);
    exportScene.updateMatrixWorld(true);
    const exporter = new THREE.GLTFExporter();
    const buffer = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('GLB 导出超时')), 120000);
      exporter.parse(exportScene, (result) => {
        clearTimeout(timer);
        resolve(result);
      }, { binary: true, onlyVisible: true });
    });
    if (!(buffer instanceof ArrayBuffer) || buffer.byteLength === 0) {
      throw new Error('GLB 导出为空');
    }
    return { base64: arrayBufferToBase64(buffer), signature };
  }

  async function renderUnitCardWithBlender(root, st, button) {
    const preview = st && st.preview;
    if (!preview || !preview.blender || !preview.blender.available) {
      throw new Error('未找到可用的 Blender；请在设置页配置 blender_path');
    }
    if (!st.render) throw new Error('3D 场景还没有加载完成');
    const status = root.querySelector('#unitcard-render-status');
    if (button) button.disabled = true;
    try {
      if (status) status.textContent = '导出 GLB…';
      const exported = await exportUnitCardGlb(st);
      if (status) status.textContent = 'Blender 渲染中…';
      const result = await AP.post('/api/unitcard/render', {
        glb_base64: exported.base64,
        unit_key: st.key,
        row_key: preview.row_key || st.rowKey,
        width: 512,
        samples: 48,
        use_masks: st.useMasks !== false,
        lighting: st.lightingPreset || 'official',
      });
      const dataUrl = 'data:image/png;base64,' + result.png_base64;
      showOutputPreview(root, st, dataUrl, exported.signature);
      renderMaterialReport(root, result.report || result.materials);
      if (status) {
        status.textContent = `Blender 完成 ${result.width}×${result.height} · ${(result.elapsed_ms / 1000).toFixed(1)}s`;
      }
    } catch (e) {
      if (status) status.textContent = 'Blender 失败';
      throw e;
    } finally {
      if (button) button.disabled = false;
    }
  }

  function showOutputPreview(root, st, dataUrl, signature) {
    const image = root.querySelector('#unitcard-output');
    const empty = root.querySelector('#unitcard-output-empty');
    if (image) {
      image.src = dataUrl;
      image.style.display = '';
    }
    if (empty) empty.style.display = 'none';
    st.outputSignature = signature || currentPreviewSignature(st);
    const zoom = root.querySelector('#unitcard-output-zoom');
    if (zoom) zoom.disabled = false;
  }

  function showOutputFullPreview(root, st) {
    const image = root.querySelector('#unitcard-output');
    const src = image && image.src && image.src.startsWith('data:image/') ? image.src : '';
    if (!src) {
      AP.toast('还没有可放大的输出预览', 'error');
      return;
    }
    const width = Number(image.naturalWidth || 0);
    const height = Number(image.naturalHeight || 0);
    const modal = AP.showModal({
      title: '单位卡输出预览',
      subtitle: width && height ? `${width}×${height}` : '',
      wide: true,
      html: '<div class="unitcard-output-full"><img id="unitcard-output-full-image" alt="单位卡大图"></div>',
    });
    const full = modal.body.querySelector('#unitcard-output-full-image');
    if (full) full.src = src;
  }

  function renderMaterialReport(root, report) {
    const holder = root.querySelector('#unitcard-material-report');
    if (!holder) return;
    if (!report) {
      holder.innerHTML = '<div class="empty-state small">尚未渲染。Blender 完成后显示实际加载结果。</div>';
      return;
    }
    const missing = report.missing || [];
    const missingRows = missing.map((item) => (
      `<tr><td class="mono small">${esc(item.material || '')}</td><td class="small">${esc(item.type || '')}</td><td class="mono small">${esc(item.path || '')}</td></tr>`
    )).join('');
    holder.innerHTML = `
      <div class="kv"><div class="kv-key">已加载</div><div class="kv-val small">${AP.fmtCount(report.material_count || 0)} 个材质 · ${AP.fmtCount(report.texture_count || 0)} 张贴图 · 缺失 ${AP.fmtCount(report.missing_count || 0)} 张</div></div>
      <div class="notice small">已应用：Diffuse、Normal、TINT、队伍色 Mask（mask0/1/2 通道重映射）、SkinMask（粗糙度/高光调制）、Specular（高光强度）、GlossMap（粗糙度）、DecalDiffuse（结合 DecalMask）、DecalNormal、DecalDirtmap/DecalDirtmask（法线叠加）。全部使用 UV0（RPFM glTF 的 TEXCOORD_1 是退化数据，不能作为贴图 UV）。皮肤、头发、胡须、眼睛和牙齿不套队伍色 Mask。</div>
      ${missing.length ? `<details style="margin-top:8px"><summary>缺失贴图（显示前 ${missing.length} 条）</summary><div style="overflow:auto"><table class="table"><thead><tr><th>材质</th><th>类型</th><th>路径</th></tr></thead><tbody>${missingRows}</tbody></table></div></details>` : ''}
    `;
  }

  function mountUnitRenderer(root, st) {
    if (S.view !== 'unitcard') return;
    const THREE = window.THREE;
    const wrap = root.querySelector('#unitcard-canvas-wrap');
    const canvas = root.querySelector('#unitcard-canvas');
    const status = root.querySelector('#unitcard-load-status');
    if (!wrap || !canvas) return;
    if (!THREE || !THREE.GLTFLoader || !THREE.OrbitControls) {
      if (status) status.innerHTML = '<span class="danger">3D 渲染组件没有加载成功。</span>';
      return;
    }
    let alive = true;
    const renderer = new THREE.WebGLRenderer({
      canvas, antialias: true, alpha: true, preserveDrawingBuffer: true,
    });
    renderer.setPixelRatio(1);
    renderer.setSize(CARD_WIDTH, CARD_HEIGHT, false);
    renderer.outputEncoding = THREE.sRGBEncoding;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.0;
    renderer.setClearColor(0x000000, 0);
    const scene = new THREE.Scene();
    scene.background = null;
    const camera = new THREE.PerspectiveCamera(CARD_FOV, CARD_ASPECT, 0.01, 1000);
    const controls = new THREE.OrbitControls(camera, canvas);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.screenSpacePanning = true;
    const hemisphere = new THREE.HemisphereLight(0xffffff, 0x273142, 1.0);
    scene.add(hemisphere);
    const key = new THREE.DirectionalLight(0xffffff, 1.15);
    key.position.set(4, 8, 6);
    scene.add(key);
    const fill = new THREE.DirectionalLight(0x8eb7ff, 0.5);
    fill.position.set(-5, 3, -4);
    scene.add(fill);
    const applyLighting = () => {
      const preset = st.lightingPreset || 'official';
      if (preset === 'studio') {
        hemisphere.color.setHex(0xffffff);
        hemisphere.groundColor.setHex(0x273142);
        hemisphere.intensity = 1.0;
        key.color.setHex(0xffffff);
        key.intensity = 1.15;
        key.position.set(4, 8, 6);
        fill.color.setHex(0x8eb7ff);
        fill.intensity = 0.5;
        fill.position.set(-5, 3, -4);
      } else if (preset === 'sun') {
        hemisphere.color.setHex(0xfff0d0);
        hemisphere.groundColor.setHex(0x2b3340);
        hemisphere.intensity = 0.9;
        key.color.setHex(0xffd6a8);
        key.intensity = 1.8;
        key.position.set(6, 10, 5);
        fill.color.setHex(0x8fb6ff);
        fill.intensity = 0.4;
        fill.position.set(-5, 3, -4);
      } else {
        hemisphere.color.setHex(0xffffff);
        hemisphere.groundColor.setHex(0x273142);
        hemisphere.intensity = 0.95;
        key.color.setHex(0xfff1df);
        key.intensity = 1.6;
        key.position.set(5, 9, 6);
        fill.color.setHex(0x7faeff);
        fill.intensity = 0.7;
        fill.position.set(-5, 3, -4);
      }
    };
    applyLighting();
    const rootGroup = new THREE.Group();
    scene.add(rootGroup);
    const skeletonFrame = buildSkeletonFrame(
      (st.preview && st.preview.skeleton_bones) || [],
    );
    const boneWorld = {};
    const boneDefs = {};
    if (skeletonFrame) {
      for (const bone of skeletonFrame.bones) boneWorld[bone.name] = bone;
    }
    for (const def of ((st.preview && st.preview.skeleton_bones) || [])) {
      if (def && def.name) boneDefs[def.name] = def;
    }
    function handDeltaQuaternion(name) {
      const def = boneDefs[name];
      if (!def || !def.stand_world || !def.pose_world
          || def.stand_world.length < 16 || def.pose_world.length < 16) {
        return new THREE.Quaternion();
      }
      const stand = new THREE.Matrix4().set(...def.stand_world);
      const pose = new THREE.Matrix4().set(...def.pose_world);
      const from = new THREE.Quaternion().setFromRotationMatrix(stand);
      const to = new THREE.Quaternion().setFromRotationMatrix(pose);
      return to.multiply(from.invert());
    }
    const partObjects = [];
    const rigParts = [];
    const partErrors = {};
    const companionObjects = [];
    let companionMaterialSeed = 10000;
    const gltfCache = new Map();
    const loader = new THREE.GLTFLoader();

    function resolveAttachmentPoint(part, partIndex) {
      const name = String(part.attach_point || '');
      if (!name) return null;
      const selectedPose = (st.preview && st.preview.pose_selected) || null;
      const standingPose = !!(selectedPose
        && (selectedPose.standing || selectedPose.label === 'standing'));
      const weaponLike = !!(part.role || part.weapon_kind || /^weapon_/i.test(name));
      // 固定站姿不驱动 bn_weapon_* 骨骼；只有游戏动作姿势才走原生武器插槽。
      if (standingPose && weaponLike) return null;
      const slot = part.slot_path || [];
      const parentSlot = slot.slice(0, -1);
      const parentKey = parentSlot.join('/');
      // First prefer the parent slot (the usual helmet → crest relation); only
      // fall back to any loaded part when a VMD points at a shared attachment.
      for (let pass = 0; pass < 2; pass++) {
        for (let index = 0; index < partIndex; index++) {
          const other = rigParts[index];
          if (!other) continue;
          const otherSlot = other.part.slot_path || [];
          if (pass === 0
              && (!parentSlot.length
                  || otherSlot.length !== parentSlot.length
                  || otherSlot.join('/') !== parentKey)) {
            continue;
          }
          const found = (other.attachments || []).find(
            (item) => item && item.name === name && (item.matrix || []).length >= 16,
          );
          if (!found) continue;
          const def = ((st.preview && st.preview.skeleton_bones) || [])[Number(found.bone_index)];
          const bone = def ? boneWorld[def.name] : null;
          if (!bone) continue;
          const local = new THREE.Matrix4().set(...found.matrix);
          return {
            attachment: found,
            bone,
            boneName: def.name,
            local,
            world: new THREE.Matrix4().multiplyMatrices(bone.matrixWorld, local),
          };
        }
      }
      // 有些插槽只存在于骨架侧（例如 VMD 的 weapon_01..05）。源模型没有
      // 对应附件点时，按骨架同名骨骼直接连接，避免回退到手骨硬编码偏移。
      const directName = name.startsWith('bn_') ? name : 'bn_' + name;
      const directBone = boneWorld[directName];
      if (directBone) {
        return {
          attachment: null,
          bone: directBone,
          boneName: directName,
          local: new THREE.Matrix4(),
          world: new THREE.Matrix4().copy(directBone.matrixWorld),
        };
      }
      return null;
    }

    function buildSkeletonFrame(defs, targetScene) {
      if (!defs.length) return null;
      const bones = [];
      const root = new THREE.Group();
      root.name = 'unitcard-skeleton';
      for (let index = 0; index < defs.length; index++) {
        const def = defs[index];
        const bone = new THREE.Bone();
        bone.name = def.name || ('bone_' + index);
        const matrix = new THREE.Matrix4();
        if (def.rest_local && def.rest_local.length >= 16) matrix.set(...def.rest_local);
        matrix.decompose(bone.position, bone.quaternion, bone.scale);
        bone.userData.boneIndex = index;
        bones.push(bone);
      }
      for (let index = 0; index < defs.length; index++) {
        const def = defs[index];
        const parent = Number(def.parent);
        if (Number.isFinite(parent) && parent >= 0 && bones[parent]) bones[parent].add(bones[index]);
        else root.add(bones[index]);
      }
      (targetScene || scene).add(root);
      root.updateMatrixWorld(true);
      const skeleton = new THREE.Skeleton(bones);
      let posed = false;
      for (let index = 0; index < defs.length; index++) {
        const def = defs[index];
        if (!def.pose_local || def.pose_local.length < 16) continue;
        const matrix = new THREE.Matrix4().set(...def.pose_local);
        matrix.decompose(bones[index].position, bones[index].quaternion, bones[index].scale);
        posed = true;
      }
      if (posed) {
        root.updateMatrixWorld(true);
        skeleton.update();
      }
      const skinMatrices = bones.map((bone, index) => (
        new THREE.Matrix4().multiplyMatrices(bone.matrixWorld, skeleton.boneInverses[index])
      ));
      return { root, skeleton, bones, skinMatrices };
    }

    function cpuSkinnedGeometry(geometry, block, skinMatrices) {
      const sourcePosition = geometry.attributes.position;
      if (!sourcePosition) return geometry;
      const sourceNormal = geometry.attributes.normal;
      const joints = block.joints || [];
      const weights = block.weights || [];
      const count = sourcePosition.count;
      const output = geometry.clone();
      const position = output.attributes.position;
      const normal = output.attributes.normal;
      if (!position || block.vertex_count !== count) return geometry;
      const point = new THREE.Vector3();
      const normalVector = new THREE.Vector3();
      const temp = new THREE.Vector3();
      for (let vertexIndex = 0; vertexIndex < count; vertexIndex++) {
        const offset = vertexIndex * 4;
        const indices = [
          joints[offset] || 0, joints[offset + 1] || 0,
          joints[offset + 2] || 0, joints[offset + 3] || 0,
        ];
        const values = [
          weights[offset] || 0, weights[offset + 1] || 0,
          weights[offset + 2] || 0, weights[offset + 3] || 0,
        ];
        const sum = values[0] + values[1] + values[2] + values[3];
        if (sum <= 1e-7) continue;
        point.fromBufferAttribute(sourcePosition, vertexIndex);
        if (sourceNormal) normalVector.fromBufferAttribute(sourceNormal, vertexIndex);
        let px = 0;
        let py = 0;
        let pz = 0;
        let nx = 0;
        let ny = 0;
        let nz = 0;
        for (let influence = 0; influence < 4; influence++) {
          const weight = values[influence] / sum;
          if (weight <= 0) continue;
          const matrix = skinMatrices[indices[influence]];
          if (!matrix) continue;
          temp.copy(point).applyMatrix4(matrix);
          px += temp.x * weight;
          py += temp.y * weight;
          pz += temp.z * weight;
          if (sourceNormal) {
            temp.copy(normalVector).transformDirection(matrix);
            nx += temp.x * weight;
            ny += temp.y * weight;
            nz += temp.z * weight;
          }
        }
        position.setXYZ(vertexIndex, px, py, pz);
        if (sourceNormal && normal) {
          temp.set(nx, ny, nz);
          if (temp.lengthSq() > 1e-10) temp.normalize();
          normal.setXYZ(vertexIndex, temp.x, temp.y, temp.z);
        }
      }
      position.needsUpdate = true;
      if (normal) normal.needsUpdate = true;
      output.computeBoundingBox();
      output.computeBoundingSphere();
      return output;
    }

    function namedMaterialClone(material, partIndex, meshIndex) {
      const originals = Array.isArray(material) ? material : [material];
      const copies = originals.map((item, materialIndex) => {
        const copy = item && item.clone ? item.clone() : item;
        if (copy) {
          copy.name = `uc_${partIndex}_${meshIndex}` + (originals.length > 1 ? `_${materialIndex}` : '');
          // RPFM 导出的 glTF 把 baseColor 标成 texCoord=1，但 RigidModel 的
          // TEXCOORD_1 是退化数据；显式指定 UV0，避免支持 texture.channel 的
          // Three.js 版本把贴图采到第二套 UV。
          for (const key of ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'aoMap', 'emissiveMap', 'alphaMap']) {
            const texture = copy[key];
            if (texture && 'channel' in texture) texture.channel = 0;
          }
        }
        return copy;
      });
      return Array.isArray(material) ? copies : copies[0];
    }

    function weaponDisplayBasis(part) {
      const text = String(part && (part.weapon_type || part.path) || '').toLowerCase();
      if (text === 'bow' || text.includes('bow')) {
        return [
          new THREE.Vector3(0, -1, 0),
          new THREE.Vector3(0, 0, 1),
          new THREE.Vector3(1, 0, 0),
        ];
      }
      return [
        new THREE.Vector3(0, -1, 0),
        new THREE.Vector3(1, 0, 0),
        new THREE.Vector3(0, 0, 1),
      ];
    }

    function lod0MeshEntries(model, skin) {
      const meshes = [];
      model.updateMatrixWorld(true);
      model.traverse((node) => {
        if (node.isMesh && node.geometry) meshes.push(node);
      });
      let limit = meshes.length;
      if (skin && Number.isFinite(skin.lod0_mesh_count)) {
        limit = Math.max(0, Math.min(meshes.length, skin.lod0_mesh_count));
      }
      // GLTFLoader 的遍历顺序不保证等于 glTF mesh 下标；皮肤块按 mesh 下标排列。
      // 优先用 mesh_<N> 名称还原下标，避免把手臂/裙甲等网格配到错误的骨骼权重。
      const indexed = meshes.map((node) => {
        const match = /^mesh_(\d+)$/.exec(String(node.name || ''));
        return { node, index: match ? Number(match[1]) : -1 };
      });
      if (indexed.length && indexed.every((item) => item.index >= 0)) {
        const selected = indexed
          .filter((item) => item.index < limit)
          .sort((a, b) => a.index - b.index);
        if (selected.length === limit) {
          return selected.map((item) => ({ node: item.node, blockIndex: item.index }));
        }
      }
      return meshes.slice(0, limit).map((node, index) => ({ node, blockIndex: index }));
    }

    function buildLodGroup(model, skin, applySkin, partIndex) {
      const entries = lod0MeshEntries(model, skin);
      const group = new THREE.Group();
      const blocks = (skin && skin.mesh_blocks) || [];
      for (const entry of entries) {
        let node = entry.node;
        const blockIndex = entry.blockIndex;
        let geometry = node.geometry;
        if (applySkin && blocks[blockIndex] && skeletonFrame && skeletonFrame.skinMatrices) {
          geometry = cpuSkinnedGeometry(geometry, blocks[blockIndex], skeletonFrame.skinMatrices);
        }
        node = node.clone(false);
        node.geometry = geometry;
        node.material = namedMaterialClone(node.material, partIndex, blockIndex);
        group.add(node);
      }
      return group.children.length ? group : null;
    }

    function buildSkinnedLodGroup(partIndex, model, skin, targetSkeleton) {
      const entries = lod0MeshEntries(model, skin);
      const blocks = (skin && skin.mesh_blocks) || [];
      const group = new THREE.Group();
      for (const entry of entries) {
        const source = entry.node;
        const blockIndex = entry.blockIndex;
        const block = blocks[blockIndex];
        if (!block) continue;
        const geometry = source.geometry.clone();
        const position = geometry.attributes.position;
        if (!position || Number(block.vertex_count) !== position.count) continue;
        const skinIndices = new Uint16Array(position.count * 4);
        const skinWeights = new Float32Array(position.count * 4);
        const joints = block.joints || [];
        const weights = block.weights || [];
        for (let vertex = 0; vertex < position.count; vertex++) {
          const offset = vertex * 4;
          const sum = (weights[offset] || 0) + (weights[offset + 1] || 0)
            + (weights[offset + 2] || 0) + (weights[offset + 3] || 0);
          for (let influence = 0; influence < 4; influence++) {
            skinIndices[offset + influence] = joints[offset + influence] || 0;
            skinWeights[offset + influence] = sum > 1e-7
              ? (weights[offset + influence] || 0) / sum
              : 0;
          }
        }
        geometry.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(skinIndices, 4));
        geometry.setAttribute('skinWeight', new THREE.Float32BufferAttribute(skinWeights, 4));
        const skinned = new THREE.SkinnedMesh(
          geometry, namedMaterialClone(source.material, partIndex, blockIndex),
        );
        skinned.name = `uc_skinned_${partIndex}_${blockIndex}`;
        skinned.frustumCulled = false;
        skinned.matrixAutoUpdate = false;
        skinned.matrix.identity();
        skinned.bind(targetSkeleton, new THREE.Matrix4());
        group.add(skinned);
      }
      return group;
    }

    function buildExportScene() {
      const defs = (st.preview && st.preview.skeleton_bones) || [];
      if (!defs.length) return null;
      const exportScene = new THREE.Scene();
      exportScene.name = 'unitcard_rig';
      const exportSkeleton = buildSkeletonFrame(defs, exportScene);
      if (!exportSkeleton) return null;
      exportSkeleton.root.updateMatrixWorld(true);
      const exportBones = {};
      for (const bone of exportSkeleton.bones) exportBones[bone.name] = bone;
      let added = 0;
      for (let index = 0; index < rigParts.length; index++) {
        const rig = rigParts[index];
        if (!rig) continue;
        if (st.partVisible[index] === false) continue;
        const part = rig.part || {};
        const bodyPart = !part.attach_point;
        if (bodyPart) {
          if (!rig.skin) continue;
          const group = buildSkinnedLodGroup(
            index, rig.model, rig.skin, exportSkeleton.skeleton,
          );
          if (!group || !group.children.length) continue;
          const holder = new THREE.Group();
          holder.name = `uc_part_${index}`;
          holder.add(group);
          exportScene.add(holder);
          added += 1;
        } else {
          const group = buildLodGroup(rig.model, rig.skin, false, index);
          if (!group || !group.children.length) continue;
          const holder = new THREE.Group();
          holder.name = `uc_part_${index}`;
          holder.matrixAutoUpdate = false;
          const previewHolder = partObjects[index];
          const boneName = part.attach_bone || part.hand || '';
          const bone = boneName ? exportBones[boneName] : null;
          if (bone && previewHolder) {
            const local = new THREE.Matrix4().copy(bone.matrixWorld)
              .invert().multiply(previewHolder.matrix);
            holder.matrix.copy(local);
            bone.add(holder);
          } else if (previewHolder) {
            holder.matrix.copy(previewHolder.matrix);
            exportScene.add(holder);
          } else {
            continue;
          }
          holder.add(group);
          added += 1;
        }
      }
      for (const item of companionObjects) {
        if (!item || !item.group) continue;
        const clone = item.group.clone(true);
        clone.name = `uc_companion_${item.companion.kind || 'companion'}`;
        clone.updateMatrixWorld(true);
        exportScene.add(clone);
        added += 1;
      }
      exportScene.updateMatrixWorld(true);
      return added ? exportScene : null;
    }

    const cleanup = () => {
      if (!alive) return;
      alive = false;
      try { renderer.setAnimationLoop(null); } catch (_) {}
      try { controls.dispose(); } catch (_) {}
      try { renderer.dispose(); } catch (_) {}
      scene.traverse((node) => {
        if (!node.isMesh) return;
        const materials = Array.isArray(node.material) ? node.material : [node.material];
        for (const material of materials) {
          if (!material) continue;
          for (const map of [material.map, material.normalMap, material.roughnessMap, material.metalnessMap]) {
            if (map && map.dispose) try { map.dispose(); } catch (_) {}
          }
          if (material.dispose) try { material.dispose(); } catch (_) {}
        }
      });
    };
    const fitCamera = () => {
      if (!alive) return;
      rootGroup.updateMatrixWorld(true);
      const box = new THREE.Box3();
      const cameraPreset = st.cameraPreset || 'official';
      for (const holder of rootGroup.children) {
        if (!holder.visible) continue;
        if (holder.userData && ['main', 'back'].includes(holder.userData.partRole)) continue;
        if (cameraPreset === 'official' && holder.userData && holder.userData.partRole === 'shield') continue;
        const holderBox = new THREE.Box3().setFromObject(holder);
        if (!holderBox.isEmpty()) box.union(holderBox);
      }
      if (box.isEmpty() && skeletonFrame) {
        skeletonFrame.root.updateMatrixWorld(true);
        for (const bone of skeletonFrame.bones) {
          box.expandByPoint(new THREE.Vector3().setFromMatrixPosition(bone.matrixWorld));
        }
        box.expandByScalar(0.16);
      }
      if (box.isEmpty()) box.setFromObject(rootGroup);
      if (box.isEmpty()) return;
      const size = box.getSize(new THREE.Vector3());
      const center = box.getCenter(new THREE.Vector3());
      const fov = camera.fov * Math.PI / 180;
      const fitHeight = size.y / (2 * Math.tan(fov / 2));
      const fitWidth = size.x / (2 * Math.tan(fov / 2) * CARD_ASPECT);
      const margin = cameraPreset === 'official' ? 1.25 : (cameraPreset === 'side' ? 1.18 : 1.12);
      const distance = Math.max(fitHeight, fitWidth) * margin;
      const dir = cameraPreset === 'side'
        ? new THREE.Vector3(0.95, 0.18, 0.55).normalize()
        : (cameraPreset === 'front'
          ? new THREE.Vector3(0.38, 0.12, 1).normalize()
          : new THREE.Vector3(0.5, 0.16, 1).normalize());
      camera.position.copy(center).addScaledVector(dir, distance);
      camera.near = Math.max(0.001, distance / 200);
      camera.far = Math.max(100, distance * 200);
      camera.updateProjectionMatrix();
      controls.target.copy(center);
      controls.update();
    };
    st.render = {
      renderer, scene, camera, controls, rootGroup, partObjects, cleanup, fitCamera,
      loading: true, rigParts, buildExportScene, applyLighting,
    };

    async function loadOne(path) {
      if (gltfCache.has(path)) return gltfCache.get(path);
      const promise = (async () => {
        const data = await AP.get('/api/model/preview' + AP.query({ path, kind: 'rigid', skin: 1 }));
        const loaded = await new Promise((resolve, reject) => {
          loader.parse(JSON.stringify(data.gltf), '', resolve, reject);
        });
        const model = loaded.scene || (loaded.scenes && loaded.scenes[0]);
        if (!model) throw new Error('glTF 没有可用场景：' + path);
        model.traverse((node) => {
          if (!node.isMesh || !node.material) return;
          const materials = Array.isArray(node.material) ? node.material : [node.material];
          for (const material of materials) {
            if (!material || !material.isMeshStandardMaterial) continue;
            if (!material.metalnessMap) material.metalness = Math.min(material.metalness || 0, 0.1);
            if (!material.roughnessMap) material.roughness = 0.72;
            material.needsUpdate = true;
          }
        });
        return {
          model,
          skin: data.skin || null,
          attachments: data.attachments || [],
        };
      })();
      gltfCache.set(path, promise);
      return promise;
    }

    function riderReferenceBox() {
      const box = new THREE.Box3();
      if (skeletonFrame) {
        skeletonFrame.root.updateMatrixWorld(true);
        for (const bone of skeletonFrame.bones) {
          box.expandByPoint(new THREE.Vector3().setFromMatrixPosition(bone.matrixWorld));
        }
        box.expandByScalar(0.16);
      }
      for (const holder of rootGroup.children) {
        if (holder.userData && holder.userData.skinnedBody) continue;
        if (holder.userData && holder.userData.partRole === 'main') continue;
        if (holder.userData && holder.userData.companion) continue;
        const itemBox = new THREE.Box3().setFromObject(holder);
        if (!itemBox.isEmpty()) box.union(itemBox);
      }
      return box;
    }

    async function loadCompanions() {
      const companions = (st.preview && st.preview.companions) || [];
      if (!companions.length) return;
      const poseLabel = String(
        (st.preview && st.preview.pose_selected && st.preview.pose_selected.label)
        || (st.preview && st.preview.pose)
        || st.poseLabel
        || '',
      ).toUpperCase();
      const mountedPose = poseLabel.startsWith('RIDER_');
      const riderBox = riderReferenceBox();
      const groundY = riderBox.isEmpty() ? 0 : riderBox.min.y;
      const riderHalf = riderBox.isEmpty()
        ? 0.35
        : Math.max(0.35, (riderBox.max.x - riderBox.min.x) / 2);
      for (let companionIndex = 0; companionIndex < companions.length; companionIndex++) {
        const companion = companions[companionIndex] || {};
        const group = new THREE.Group();
        group.name = `companion_${companion.kind || 'companion'}`;
        group.userData.companion = true;
        let built = 0;
        for (let partIndex = 0; partIndex < (companion.parts || []).length; partIndex++) {
          const part = companion.parts[partIndex];
          try {
            const loaded = await loadOne(part.path);
            const lod = buildLodGroup(
              loaded.model, loaded.skin, false, companionMaterialSeed++,
            );
            if (lod) {
              group.add(lod);
              built += 1;
            }
          } catch (e) {
            partErrors[`companion:${companionIndex}:${partIndex}`] = e.message || String(e);
          }
        }
        if (!built) continue;
        group.updateMatrixWorld(true);
        let box = new THREE.Box3().setFromObject(group);
        let size = box.getSize(new THREE.Vector3());
        // 非骑乘布局时把长轴转到景深方向，避免把 64×152 的卡面撑得过宽。
        // 骑乘姿势下坐骑不能单独旋转，否则会与骑手的朝向错开。
        if ((!mountedPose || companion.kind !== 'mount') && size.x > size.z * 1.2) {
          group.rotation.y = -Math.PI / 2;
          group.updateMatrixWorld(true);
          box = new THREE.Box3().setFromObject(group);
          size = box.getSize(new THREE.Vector3());
        }
        const side = companion.kind === 'animal' ? -1 : 1;
        if (companion.kind === 'mount' && mountedPose) {
          // 骑乘动作里的骨架已经按坐骑高度摆好；坐骑落地并放到骑手正下方。
          group.position.y += -box.min.y;
          group.position.x += 0;
          group.position.z += 0;
          // 坐骑自身的 IDLE 动画根骨与绑定姿势可能不在同一位置；不补这段
          // 位移时马会整体偏后，骑手看起来坐在马颈上。
          const rootOffset = companion.pose_root_offset || null;
          if (rootOffset) {
            group.position.x += Number(rootOffset.x) || 0;
            group.position.y += Number(rootOffset.y) || 0;
            group.position.z += Number(rootOffset.z) || 0;
          }
        } else {
          group.position.y += groundY - box.min.y;
          group.position.x += side * (riderHalf + 0.12 + size.x / 2);
          group.position.z += companion.kind === 'animal' ? 0.10 : -0.18;
        }
        rootGroup.add(group);
        companionObjects.push({ group, companion, side });
      }
      rootGroup.updateMatrixWorld(true);
    }

    async function loadParts() {
      const parts = (st.preview && st.preview.parts) || [];
      if (!parts.length) {
        if (status) status.innerHTML = '<span class="danger">没有可渲染的模型部件。</span>';
        return;
      }
      let loadedCount = 0;
      for (let index = 0; index < parts.length; index++) {
        const part = parts[index];
        if (status) status.textContent = `加载部件 ${index + 1}/${parts.length}：${part.name || part.path}`;
        try {
          const loaded = await loadOne(part.path);
          const model = loaded.model;
          const skin = loaded.skin;
          if (!alive) return;
          rigParts[index] = { part, model, skin, attachments: loaded.attachments || [] };
          const holder = new THREE.Group();
          const bodyPart = skeletonFrame && !part.attach_point;
          const attachment = bodyPart ? null : resolveAttachmentPoint(part, index);
          if (attachment) {
            part.attach_bone = attachment.boneName;
            part.attach_mode = 'point';
          }
          if (bodyPart) {
            const group = buildLodGroup(model, skin, !!skin, index);
            if (group) {
              holder.add(group);
              holder.userData.skinnedBody = true;
            } else {
              holder.matrixAutoUpdate = false;
              holder.add(model.clone(true));
            }
          } else {
            holder.matrixAutoUpdate = false;
            const attachBone = part.attach_bone || part.hand || '';
            const handBone = attachBone ? boneWorld[attachBone] : null;
            if (attachment) {
              holder.matrix.copy(attachment.world);
              holder.userData.attachBone = attachment.boneName;
            } else if (handBone) {
              const position = new THREE.Vector3().setFromMatrixPosition(handBone.matrixWorld);
              const matrix = new THREE.Matrix4();
              const role = part.role || '';
              if (role !== 'back') {
                position.copy(new THREE.Vector3(0.06, 0.0, 0.01).applyMatrix4(handBone.matrixWorld));
              }
              if (role === 'back') {
                const slot = Number.isFinite(Number(part.back_index)) ? Number(part.back_index) : 0;
                const shifts = [
                  [-0.11, 0.03, -0.19, 0.38],
                  [0.11, 0.03, -0.19, -0.38],
                  [0.0, -0.16, -0.19, 0.0],
                  [0.0, 0.18, -0.19, 0.0],
                ];
                const shift = shifts[slot % shifts.length];
                position.x += shift[0];
                position.y += shift[1];
                position.z += shift[2];
                matrix.makeBasis(...weaponDisplayBasis(part));
                matrix.multiply(new THREE.Matrix4().makeRotationZ(shift[3]));
                matrix.setPosition(position);
              } else if (role === 'shield' || String(part.path || '').toLowerCase().includes('shield')) {
                matrix.makeBasis(
                  new THREE.Vector3(1, 0, 0),
                  new THREE.Vector3(0, 1, 0),
                  new THREE.Vector3(0, 0, 1),
                );
                position.z += 0.11;
              } else {
                matrix.makeBasis(...weaponDisplayBasis(part));
              }
              const delta = handDeltaQuaternion(attachBone);
              if (delta.lengthSq() > 1e-10) {
                const current = new THREE.Quaternion().setFromRotationMatrix(matrix);
                current.premultiply(delta);
                matrix.makeRotationFromQuaternion(current);
              }
              matrix.setPosition(position);
              holder.matrix.copy(matrix);
              holder.userData.attachBone = attachBone;
            } else {
              holder.matrix.set(...(part.matrix || [
                1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1,
              ]));
            }
            const group = buildLodGroup(model, skin, false, index);
            holder.add(group || model.clone(true));
          }
          holder.visible = st.partVisible[index] !== false;
          holder.userData.partRole = part.role || '';
          rootGroup.add(holder);
          partObjects[index] = holder;
          loadedCount += 1;
        } catch (e) {
          partErrors[index] = e.message || String(e);
          st.partErrors[index] = partErrors[index];
          const errorTag = root.querySelector(`[data-unitcard-part-error="${index}"]`);
          if (errorTag) errorTag.style.display = '';
          const input = root.querySelector(`[data-unitcard-part="${index}"]`);
          if (input) input.checked = false;
          st.partVisible[index] = false;
        }
      }
      if (!alive) return;
      if (status) status.textContent = '加载坐骑/动物…';
      await loadCompanions();
      if (!alive) return;
      st.render.loading = false;
      fitCamera();
      const failures = Object.keys(partErrors).length;
      if (status) {
        status.innerHTML = failures
          ? `<span class="danger">${failures} 个部件加载失败；其余 ${loadedCount} 个已加载。</span>`
          : `已加载 ${loadedCount} 个部件`;
      }
      renderer.setAnimationLoop(() => {
        if (!alive) return;
        if (S.view !== 'unitcard') { cleanup(); return; }
        if (skeletonFrame && skeletonFrame.skeleton) skeletonFrame.skeleton.update();
        controls.update();
        renderer.render(scene, camera);
      });
    }
    mountUnitRenderer.last = st.render;
    root.querySelectorAll('[data-unitcard-part]').forEach((input) => {
      input.checked = st.partVisible[Number(input.dataset.unitcardPart)] !== false;
    });
    const useMasks = root.querySelector('#unitcard-use-masks');
    if (useMasks) useMasks.addEventListener('change', () => {
      st.useMasks = useMasks.checked;
      clearOutputPreview(root, st, 'Blender 可用');
    });
    const cameraPreset = root.querySelector('#unitcard-camera-preset');
    if (cameraPreset) cameraPreset.addEventListener('change', () => {
      st.cameraPreset = cameraPreset.value;
      if (st.render && st.render.fitCamera) st.render.fitCamera();
      clearOutputPreview(root, st, 'Blender 可用');
    });
    const lightingPreset = root.querySelector('#unitcard-lighting-preset');
    if (lightingPreset) lightingPreset.addEventListener('change', () => {
      st.lightingPreset = lightingPreset.value;
      if (st.render && st.render.applyLighting) st.render.applyLighting();
      clearOutputPreview(root, st, 'Blender 可用');
    });
    const reset = root.querySelector('#unitcard-reset-camera');
    if (reset) reset.addEventListener('click', () => fitCamera());
    const capture = root.querySelector('#unitcard-capture');
    if (capture) capture.addEventListener('click', () => {
      try {
        const dataUrl = currentDataUrl(st);
        showOutputPreview(root, st, dataUrl, currentPreviewSignature(st));
      }
      catch (e) { AP.toast(e.message || String(e), 'error'); }
    });
    const capture2 = root.querySelector('#unitcard-capture-2');
    if (capture2) capture2.addEventListener('click', () => {
      try {
        const dataUrl = currentDataUrl(st);
        showOutputPreview(root, st, dataUrl, currentPreviewSignature(st));
      }
      catch (e) { AP.toast(e.message || String(e), 'error'); }
    });
    const outputZoom = root.querySelector('#unitcard-output-zoom');
    if (outputZoom) outputZoom.addEventListener('click', () => showOutputFullPreview(root, st));
    const outputImage = root.querySelector('#unitcard-output');
    if (outputImage) outputImage.addEventListener('click', () => {
      if (outputImage.src && outputImage.src.startsWith('data:image/')) showOutputFullPreview(root, st);
    });
    const blenderRender = root.querySelector('#unitcard-blender-render');
    if (blenderRender) blenderRender.addEventListener('click', async () => {
      try {
        await renderUnitCardWithBlender(root, st, blenderRender);
      } catch (e) {
        if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
      }
    });
    const save = root.querySelector('#unitcard-save');
    if (save) save.addEventListener('click', async () => {
      if (!(S.session && S.session.edit_ready)) {
        AP.toast('请先在工程页打开工程并选择当前编辑层', 'error');
        return;
      }
      const keyInput = root.querySelector('#unitcard-card-key');
      const cardKey = keyInput ? keyInput.value.trim() : '';
      if (!cardKey) { AP.toast('请输入新单位卡 key', 'error'); return; }
      if (!partObjects.some((item) => item && item.visible)) {
        AP.toast('至少显示一个模型部件', 'error');
        return;
      }
      const output = root.querySelector('#unitcard-output');
      const dataUrl = output && output.src && output.src.startsWith('data:image/') ? output.src : '';
      if (!dataUrl) {
        AP.toast('请先点击「Blender 拍照」或「快速预览」生成输出预览', 'error');
        return;
      }
      if (st.outputSignature && st.outputSignature !== currentPreviewSignature(st)) {
        AP.toast('视角或部件已变化，请重新 Blender 拍照或快速预览', 'error');
        return;
      }
      const allBox = root.querySelector('#unitcard-apply-all');
      save.disabled = true;
      try {
        const result = await AP.post('/api/unitcard/save', {
          type: 'units', key: st.key, row_key: st.preview.row_key || st.rowKey,
          card_key: cardKey, png_base64: dataUrl,
          apply_all: !!(allBox && allBox.checked),
        });
        st.preview.card_key = result.card_key;
        st.preview.card = st.preview.card || {};
        st.preview.card.key = result.card_key;
        st.preview.card.image = '/api/resource/raw?path=' + encodeURIComponent(result.path) + '&t=' + Date.now();
        const currentHolder = root.querySelector('#unitcard-current-card');
        if (currentHolder) {
          currentHolder.innerHTML = `<img class="unitcard-current-thumb" src="${st.preview.card.image}" alt="${esc(result.card_key)}"><span class="mono small">${esc(result.card_key)}</span>`;
        }
        await AP.refreshProjectSession().catch(() => {});
        AP.toast(`已保存单位卡：${result.card_key}`, 'success');
      } catch (e) {
        if (!(e && e.canceled)) AP.toast(e.message || String(e), 'error');
      } finally {
        save.disabled = false;
      }
    });
    loadParts().catch((e) => {
      if (status) status.innerHTML = `<span class="danger">${esc(e.message || String(e))}</span>`;
      AP.toast(e.message || String(e), 'error');
    });
  }
})();
