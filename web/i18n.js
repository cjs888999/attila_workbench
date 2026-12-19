(() => {
  const STORAGE_KEY = 'attilaWorkbenchUiLang';
  const SUPPORTED = ['zh', 'en'];
  const DICT = window.AP_I18N_EN || {};
  const SKIP_SELECTOR = [
    'script', 'style', 'noscript', 'pre', 'code', 'textarea',
    '.code', '.code-block', '.mono', '.cell', '.object-field-value',
    '#ui-language', '[data-i18n-ignore]', '.i18n-ignore',
  ].join(',');
  const ATTRS = ['title', 'placeholder', 'aria-label', 'alt'];
  const CJK = /[\u3400-\u9fff]/;
  const exactMap = new Map();
  const phraseKeys = [];

  function normalize(text) {
    return String(text || '').replace(/\s+/g, ' ').trim();
  }
  function tidy(text) {
    return String(text || '').replace(/[ \t]{2,}/g, ' ');
  }

  for (const [source, target] of Object.entries(DICT)) {
    if (!source || !target || source === target) continue;
    const key = normalize(source);
    if (key && !exactMap.has(key)) exactMap.set(key, target);
    if (key && key.length >= 3) phraseKeys.push(key);
  }
  phraseKeys.sort((a, b) => b.length - a.length);
  const escapeRegExp = (text) => String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const phraseRegex = phraseKeys.length
    ? new RegExp(phraseKeys.map(escapeRegExp).join('|'), 'g')
    : null;
  const countRules = [
    [/共\s*(\d[\d,.]*)\s*个快照/g, 'Total $1 snapshots'],
    [/(\d[\d,.]*)\s*个启用层/g, '$1 enabled layers'],
    [/(\d[\d,.]*)\s*个快照/g, '$1 snapshots'],
    [/(\d[\d,.]*)\s*个字段/g, '$1 fields'],
    [/(\d[\d,.]*)\s*个文件/g, '$1 files'],
    [/(\d[\d,.]*)\s*个 key/g, '$1 keys'],
    [/(\d[\d,.]*)\s*个操作/g, '$1 operations'],
    [/(\d[\d,.]*)\s*个变体/g, '$1 variants'],
    [/(\d[\d,.]*)\s*个候选/g, '$1 candidates'],
    [/(\d[\d,.]*)\s*张缺\s*schema/g, '$1 missing schema'],
    [/(\d[\d,.]*)\s*张表/g, '$1 tables'],
    [/(\d[\d,.]*)\s*表/g, '$1 tables'],
    [/(\d[\d,.]*)\s*条关系/g, '$1 relations'],
    [/(\d[\d,.]*)\s*条改动/g, '$1 changes'],
    [/(\d[\d,.]*)\s*条行改动/g, '$1 row changes'],
    [/(\d[\d,.]*)\s*行/g, '$1 rows'],
    [/(\d[\d,.]*)\s*层/g, '$1 layers'],
    [/(\d[\d,.]*)\s*列/g, '$1 columns'],
    [/(\d[\d,.]*)\s*项/g, '$1 items'],
    [/(\d[\d,.]*)\s*次/g, '$1 times'],
    [/(\d[\d,.]*)\s*个/g, '$1 items'],
    [/(\d[\d,.]*)\s*条/g, '$1 items'],
    [/(\d[\d,.]*)\s*张/g, '$1 items'],
  ];
  const extraRules = [
    [/RPFM schema 没有 (.+?) 的定义/g, 'RPFM schema has no definition for $1'],
    [/^已核对 (\d+) · 初稿 (\d+) · 待补 (\d+)$/g, 'Verified $1 · Draft $2 · To do $3'],
    [/^(\d+)\/(\d+) 字段有中文说明$/g, '$1/$2 fields have Chinese descriptions'],
    [/(\d[\d,.]*)\s*次导出/g, '$1 exports'],
    [/(\d[\d,.]*)\s*资源/g, '$1 resources'],
    [/(\d[\d,.]*)\s*模型/g, '$1 models'],
    [/(\d[\d,.]*)\s*文本/g, '$1 text files'],
    [/(\d[\d,.]*)\s*脚本/g, '$1 scripts'],
    [/(\d[\d,.]*)\s*音频/g, '$1 audio files'],
    [/(\d[\d,.]*)\s*视频/g, '$1 videos'],
    [/(\d[\d,.]*)\s*贴图/g, '$1 textures'],
    [/(\d[\d,.]*)\s*字段/g, '$1 fields'],
    [/datacore 整表/g, 'datacore whole table'],
    [/其中\s*/g, 'of which '],
    [/第 (\d+) 层/g, 'Layer $1'],
    [/（修订 (\d+)）/g, ' (revision $1)'],
    [/（可用）/g, ' (available)'],
    [/（不可用）/g, ' (unavailable)'],
    [/其他（/g, 'Other ('],
    [/模型（/g, 'Models ('],
    [/文本（/g, 'Text ('],
    [/脚本（/g, 'Scripts ('],
    [/音频（/g, 'Audio ('],
    [/视频（/g, 'Videos ('],
    [/贴图（/g, 'Textures ('],
    [/全部(Models|Resources|Text|Scripts|Audio|Videos|Textures)/g, 'All $1'],
  ];
  const cache = new Map();

  function translateValue(value, exactOnly = false) {
    if (typeof value !== 'string' || !CJK.test(value)) return value;
    const normalized = normalize(value);
    const exact = exactMap.get(normalized);
    if (exact !== undefined) {
      const lead = value.match(/^\s*/)[0];
      const tail = value.match(/\s*$/)[0];
      let result = exact;
      if (lead && !/^\s/.test(result)) result = lead + result;
      if (tail && !/\s$/.test(result)) result = result + tail;
      return tidy(result);
    }
    const cacheKey = (exactOnly ? 'E|' : 'F|') + value;
    if (cache.has(cacheKey)) return cache.get(cacheKey);
    if (exactOnly) return value;
    let changed = false;
    let working = value;
    for (const [pattern, replacement] of extraRules) {
      const next = working.replace(pattern, replacement);
      if (next !== working) {
        changed = true;
        working = next;
      }
    }
    for (const [pattern, replacement] of countRules) {
      const next = working.replace(pattern, replacement);
      if (next !== working) {
        changed = true;
        working = next;
      }
    }
    const output = phraseRegex ? working.replace(phraseRegex, (match) => {
      const hit = exactMap.get(normalize(match));
      if (hit === undefined) return match;
      changed = true;
      return hit;
    }) : working;
    const result = changed ? tidy(output) : value;
    if (cache.size < 20000) cache.set(cacheKey, result);
    return result;
  }

  function inSkipped(element) {
    if (!element || !element.closest) return false;
    return !!element.closest(SKIP_SELECTOR);
  }

  function translateTextNode(node) {
    if (!node || node.nodeType !== 3 || !CJK.test(node.nodeValue || '')) return;
    if (inSkipped(node.parentElement)) return;
    const original = node.nodeValue;
    const exactOnly = !!(node.parentElement && node.parentElement.closest('.kv-val, option, td'));
    const translated = translateValue(original, exactOnly);
    if (translated === original) return;
    const old = node.__wbI18n;
    const record = {
      original: (old && old.original === original) ? old.original : original,
      translated,
    };
    node.__wbI18n = record;
    node.nodeValue = translated;
    translatedTextNodes.add(node);
  }

  function translateElementAttrs(element) {
    if (!element || element.nodeType !== 1) return;
    if (inSkipped(element)) return;
    for (const name of ATTRS) {
      const current = element.getAttribute(name);
      if (!current || !CJK.test(current)) continue;
      const translated = translateValue(current);
      if (translated === current) continue;
      if (!element.__wbI18nAttrs) element.__wbI18nAttrs = {};
      element.__wbI18nAttrs[name] = { original: current, translated };
      element.setAttribute(name, translated);
      translatedAttrElements.add(element);
    }
  }

  const translatedTextNodes = new Set();
  const translatedAttrElements = new Set();
  let observer = null;
  let scheduled = false;
  let lang = 'zh';
  const pendingNodes = new Set();

  function translateDom(root) {
    if (lang !== 'en') return;
    if (!root) return;
    if (root.nodeType === 3) {
      translateTextNode(root);
      return;
    }
    if (root.nodeType === 1) {
      translateElementAttrs(root);
      root.querySelectorAll('*').forEach(translateElementAttrs);
    }
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        return node.nodeValue && CJK.test(node.nodeValue)
          ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
      },
    });
    let node = walker.nextNode();
    while (node) {
      translateTextNode(node);
      node = walker.nextNode();
    }
  }

  function restoreDom() {
    translatedTextNodes.forEach((node) => {
      const rec = node.__wbI18n;
      if (rec && node.nodeValue === rec.translated) node.nodeValue = rec.original;
      delete node.__wbI18n;
    });
    translatedTextNodes.clear();
    translatedAttrElements.forEach((element) => {
      const attrs = element.__wbI18nAttrs || {};
      for (const [name, rec] of Object.entries(attrs)) {
        if (element.getAttribute(name) === rec.translated) {
          element.setAttribute(name, rec.original);
        }
      }
      delete element.__wbI18nAttrs;
    });
    translatedAttrElements.clear();
    cache.clear();
  }

  function scheduleTranslate(mutations) {
    if (lang !== 'en') return;
    for (const mutation of mutations || []) {
      if (mutation.type === 'characterData') pendingNodes.add(mutation.target);
      else if (mutation.type === 'attributes') pendingNodes.add(mutation.target);
      else if (mutation.type === 'childList') {
        for (const node of mutation.addedNodes || []) pendingNodes.add(node);
      }
    }
    if (scheduled) return;
    scheduled = true;
    setTimeout(() => {
      scheduled = false;
      if (lang !== 'en') return;
      const nodes = Array.from(pendingNodes);
      pendingNodes.clear();
      for (const node of nodes) {
        if (node && node.isConnected) translateDom(node);
      }
    }, 0);
  }

  function startObserver() {
    if (observer || lang !== 'en' || !document.body) return;
    observer = new MutationObserver(scheduleTranslate);
    observer.observe(document.body, {
      subtree: true, childList: true, characterData: true,
      attributes: true, attributeFilter: ATTRS,
    });
  }

  function stopObserver() {
    if (!observer) return;
    observer.disconnect();
    observer = null;
    pendingNodes.clear();
  }

  function applyLanguage(nextLang) {
    document.documentElement.lang = nextLang === 'en' ? 'en' : 'zh-CN';
    document.documentElement.dataset.lang = nextLang;
    const select = document.getElementById('ui-language');
    if (select && select.value !== nextLang) select.value = nextLang;
  }

  function setLanguage(nextLang, options = {}) {
    if (!SUPPORTED.includes(nextLang)) nextLang = 'zh';
    const previous = lang;
    if (nextLang === previous) {
      applyLanguage(nextLang);
      if (options.persist !== false) {
        try { localStorage.setItem(STORAGE_KEY, nextLang); } catch (_) {}
      }
      return;
    }
    lang = nextLang;
    applyLanguage(nextLang);
    if (options.persist !== false) {
      try { localStorage.setItem(STORAGE_KEY, nextLang); } catch (_) {}
    }
    if (nextLang === 'en') {
      translateDom(document.body);
      startObserver();
      if (window.AP && typeof AP.updateShell === 'function') AP.updateShell();
    } else {
      stopObserver();
      restoreDom();
      if (window.AP && typeof AP.updateShell === 'function') AP.updateShell();
      if (options.rerender && window.AP && AP.renderView) {
        Promise.resolve(AP.renderView()).catch(() => {});
      }
    }
  }

  function init() {
    let saved = 'zh';
    try {
      const value = localStorage.getItem(STORAGE_KEY);
      if (SUPPORTED.includes(value)) saved = value;
    } catch (_) {}
    lang = saved;
    applyLanguage(lang);
    const select = document.getElementById('ui-language');
    if (select) {
      select.addEventListener('change', () => {
        setLanguage(select.value, { rerender: select.value === 'zh' });
      });
    }
    if (lang === 'en') {
      translateDom(document.body);
      startObserver();
    }
  }

  window.AP = window.AP || {};
  AP.i18n = {
    get lang() { return lang; },
    t: (text) => (lang === 'en' ? translateValue(text) : text),
    setLanguage,
    translateDom,
    init,
    dictionarySize: exactMap.size,
  };

  const nativeConfirm = window.confirm;
  window.confirm = (message) => nativeConfirm(
    lang === 'en' ? translateValue(String(message || '')) : String(message || ''),
  );
  const nativeAlert = window.alert;
  window.alert = (message) => nativeAlert(
    lang === 'en' ? translateValue(String(message || '')) : String(message || ''),
  );

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init, { once: true });
  } else {
    init();
  }
})();
