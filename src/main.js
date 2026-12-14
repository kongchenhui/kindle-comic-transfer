// 渲染进程：状态管理、预览、队列。
// 只通过 window.kindle（preload 暴露的安全桥）与主进程通信。

const $ = (id) => document.getElementById(id);

const state = {
  devices: [],
  files: [],        // [{ path, name, probe }]
  activeFile: -1,
  activePage: 0,
  view: 'split',
  format: 'kfx',
  outputDir: '',
  queue: [],        // [{ id, name, job, progress, status }]
  previewCache: new Map(),
  previewToken: 0,
  configWarned: false,
};

const FORMAT_HINTS = {
  kfx: 'KFX 是 Kindle 原生格式：全屏无白边、支持虚拟面板。2024+ 机型与 Scribe 的首选。',
  azw3: 'AZW3 兼容老机型。注意：固件 5.19.2+ 上侧载的 AZW3 漫画可能白屏/白边，优先用 KFX。',
  pdf: 'PDF 版式最稳，Send to Kindle 也能保住排版。不支持虚拟面板与双页。',
};

// --------------------------------------------------------------------------
// 工具
// --------------------------------------------------------------------------

function toast(message, kind = 'info', duration = 0) {
  const host = $('toastHost');
  const el = document.createElement('div');
  el.className = `toast ${kind}`;

  const text = document.createElement('span');
  text.className = 'toast-text';
  text.textContent = message;

  // 明确的关闭按钮：错误提示可能很长、停留久，等它自己消失很烦
  const close = document.createElement('button');
  close.className = 'toast-close';
  close.type = 'button';
  close.textContent = '×';
  close.setAttribute('aria-label', '关闭提示');
  close.addEventListener('click', () => {
    clearTimeout(timer);
    el.remove();
  });

  el.append(text, close);
  host.appendChild(el);

  const ms = duration || (kind === 'error' ? 7000 : 4000);
  const timer = setTimeout(() => el.remove(), ms);
  return el;
}

function basename(p) {
  return p.split(/[\\/]/).pop();
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function debounce(fn, ms) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

// --------------------------------------------------------------------------
// 任务参数
// --------------------------------------------------------------------------

function currentJob() {
  const file = state.files[state.activeFile];
  if (!file) return null;

  const device = $('deviceSelect').value;
  const ext = state.format;
  const outDir = state.outputDir || file.path.replace(/[\\/][^\\/]*$/, '');
  const stem = basename(file.path).replace(/\.[^.]+$/, '');
  const title = file.probe?.title || stem;

  return {
    input_path: file.path,
    output_path: `${outDir}/${stem}.${ext}`,
    output_format: ext,
    device,
    custom_width: device === 'custom' ? Number($('customW').value) : 0,
    custom_height: device === 'custom' ? Number($('customH').value) : 0,
    title,
    author: file.probe?.author || '',
    right_to_left: $('rightToLeft').checked,
    fit_mode: $('fitMode').value,
    upscale: $('upscale').checked,
    margin_px: Number($('marginPx').value),
    spread_mode: $('spreadMode').value,
    crop_margins: $('cropMargins').checked,
    crop_page_numbers: $('cropPageNumbers').checked,
    crop_power: Number($('cropPower').value),
    grayscale: $('grayscale').checked,
    autocontrast: $('autocontrast').checked,
    autolevel: $('autolevel').checked,
    gamma: Number($('gamma').value),
    jpeg_quality: Number($('jpegQuality').value),
    virtual_panels: ext === 'kfx' ? $('virtualPanels').value : 'off',
  };
}

// --------------------------------------------------------------------------
// 设备
// --------------------------------------------------------------------------

async function loadDevices() {
  const result = await window.kindle.call('devices');
  state.devices = result.devices;

  const select = $('deviceSelect');
  select.innerHTML = '';
  for (const d of state.devices) {
    const opt = document.createElement('option');
    opt.value = d.key;
    // 下拉里只放机型名：加上分辨率后文字比框长，会被截断
    opt.textContent = d.name;
    select.appendChild(opt);
  }
  const custom = document.createElement('option');
  custom.value = 'custom';
  custom.textContent = '自定义分辨率…';
  select.appendChild(custom);

  select.value = 'kpw6';
  updateDeviceInfo();
}

function updateDeviceInfo() {
  const key = $('deviceSelect').value;
  $('customRes').hidden = key !== 'custom';
  const dev = state.devices.find((d) => d.key === key);
  if (!dev) {
    $('deviceInfo').textContent = '自定义分辨率：竖屏像素，短边为宽。';
    return;
  }
  const notes = [`${dev.width}×${dev.height}`, `${dev.ppi} ppi`];
  if (dev.color) notes.push('彩色墨水屏，保留彩色');
  if (dev.mtp) notes.push('MTP：自动传输需要 libmtp');
  else notes.push('USB 存储：可自动拷贝');
  $('deviceInfo').textContent = notes.join(' · ');
}

async function detectDevice() {
  const dot = $('deviceDot');
  const text = $('deviceText');
  dot.className = 'dot';
  text.textContent = '正在检测设备…';

  try {
    const r = await window.kindle.call('detect_kindle');
    if (r.mounted) {
      dot.className = 'dot connected';
      text.textContent = `已连接：${r.mounted.name}（USB）`;
    } else if (r.mtp && r.mtp.length) {
      dot.className = 'dot connected';
      text.textContent = `已连接：MTP 设备 ${r.mtp.length} 台`;
    } else if (r.libmtp_available) {
      dot.className = 'dot warning';
      text.textContent = '未检测到 Kindle（用数据线连接并解锁屏幕）';
    } else {
      dot.className = 'dot warning';
      text.textContent = '未连接设备 · MTP 机型需安装 libmtp';
    }
  } catch (err) {
    dot.className = 'dot warning';
    text.textContent = `检测失败：${err.message}`;
  }
}

// --------------------------------------------------------------------------
// 文件列表
// --------------------------------------------------------------------------

async function addFiles(paths) {
  let added = 0;
  for (const p of paths) {
    if (state.files.some((f) => f.path === p)) continue;
    const probe = await window.kindle.call('probe', { path: p });
    if (!probe.ok) {
      toast(`无法读取 ${basename(p)}：${probe.error}`, 'error');
      continue;
    }
    state.files.push({ path: p, name: basename(p), probe, checked: false });
    added += 1;
  }
  if (added > 1) toast(`已添加 ${added} 本`, 'success');
  renderFiles();
  if (state.files.length && state.activeFile < 0) {
    state.activeFile = 0;
    state.activePage = 0;
    requestPreview();
  }
}

async function scanFolder() {
  const dirs = await window.kindle.pickFiles({ folder: true, title: '选择要扫描的目录' });
  if (!dirs.length) return;
  try {
    const r = await window.kindle.call('scan', { path: dirs[0] });
    if (!r.ok) {
      toast(`扫描失败：${r.error}`, 'error');
      return;
    }
    if (!r.files.length) {
      toast('这个目录里没有找到漫画', 'error');
      return;
    }
    await addFiles(r.files);
  } catch (err) {
    toast(`扫描失败：${err.message}`, 'error');
  }
}

function selectedIndices() {
  return state.files.map((f, i) => (f.checked ? i : -1)).filter((i) => i >= 0);
}

function renderFiles() {
  const list = $('fileList');
  list.innerHTML = '';

  state.files.forEach((f, idx) => {
    const li = document.createElement('li');
    li.className = `file-item${idx === state.activeFile ? ' active' : ''}`;

    // 复选框：点它只切换勾选，不切换当前预览
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.className = 'file-check';
    check.checked = f.checked;
    check.setAttribute('aria-label', `选中 ${f.name}`);
    check.addEventListener('click', (e) => e.stopPropagation());
    check.addEventListener('change', () => {
      f.checked = check.checked;
      renderFileToolbar();
    });

    const main = document.createElement('div');
    main.className = 'file-item-main';

    const name = document.createElement('span');
    name.className = 'file-name';
    name.textContent = f.name;
    name.title = f.path;

    const meta = document.createElement('span');
    meta.className = 'file-meta';
    meta.textContent = f.probe.ok ? `${f.probe.pages} 页${f.probe.author ? ' · ' + f.probe.author : ''}` : '无法读取';

    main.append(name, meta);

    const remove = document.createElement('button');
    remove.className = 'icon-btn';
    remove.type = 'button';
    remove.textContent = '×';
    remove.setAttribute('aria-label', `移除 ${f.name}`);
    remove.addEventListener('click', (e) => {
      e.stopPropagation();
      state.files.splice(idx, 1);
      if (state.activeFile >= state.files.length) state.activeFile = state.files.length - 1;
      state.activePage = 0;
      state.previewCache.clear();
      renderFiles();
      requestPreview();
    });

    li.append(check, main, remove);
    li.addEventListener('click', () => {
      state.activeFile = idx;
      state.activePage = 0;
      renderFiles();
      requestPreview();
    });
    list.appendChild(li);
  });

  renderFileToolbar();
  $('btnStart').disabled = state.files.length === 0;
}

function renderFileToolbar() {
  const toolbar = $('fileToolbar');
  const total = state.files.length;
  const selected = selectedIndices().length;

  toolbar.hidden = total === 0;
  if (total === 0) return;

  $('fileCount').textContent = selected ? `已选 ${selected} / ${total}` : `共 ${total} 本`;
  $('selectAll').checked = total > 0 && selected === total;
  $('selectAll').indeterminate = selected > 0 && selected < total;
  $('btnRemoveSelected').disabled = selected === 0;
  $('btnClearFiles').disabled = total === 0;
}

// --------------------------------------------------------------------------
// 预览
// --------------------------------------------------------------------------

function cacheKey(job, page) {
  return JSON.stringify([job, page]);
}

async function requestPreview() {
  const job = currentJob();
  if (!job) {
    $('previewEmpty').hidden = false;
    $('previewGrid').hidden = true;
    $('pageIndicator').textContent = '—';
    $('previewInfo').textContent = '';
    return;
  }

  const file = state.files[state.activeFile];
  const pages = file.probe.pages;
  state.activePage = Math.max(0, Math.min(state.activePage, pages - 1));
  $('pageIndicator').textContent = `${state.activePage + 1} / ${pages}`;

  const key = cacheKey(job, state.activePage);
  if (state.previewCache.has(key)) {
    renderPreview(state.previewCache.get(key));
    return;
  }

  const token = ++state.previewToken;
  try {
    const result = await window.kindle.call('preview', { job, page: state.activePage });
    if (token !== state.previewToken) return; // 已被更新的请求取代
    if (!result.ok) {
      toast(result.error || '预览失败', 'error');
      return;
    }
    state.previewCache.set(key, result);
    renderPreview(result);
  } catch (err) {
    if (token === state.previewToken) toast(`预览失败：${err.message}`, 'error');
  }
}

function renderPreview(result) {
  $('previewEmpty').hidden = true;
  $('previewGrid').hidden = false;

  const view = state.view;
  $('previewGrid').classList.toggle('single', view !== 'split');
  $('cardSource').hidden = view === 'result';
  $('cardResult').hidden = view === 'source';

  const first = result.results[0];
  $('imgResult').src = first.data_url;
  $('imgResult').alt = `处理后第 ${result.source.index + 1} 页`;
  $('metaResult').textContent = `${first.width}×${first.height} · ${first.format} · ${formatSize(first.size)}`;

  const badge = $('resultBadge');
  if (result.results.length > 1) {
    badge.textContent = `跨页 → 拆成 ${result.results.length} 页`;
  } else {
    badge.textContent = '';
  }

  $('metaSource').textContent = `${result.source.name} · ${result.source.size[0]}×${result.source.size[1]}`;

  // 原图：sidecar 返回的缩小版（长边不超过 1400）
  const img = $('imgSource');
  img.src = result.source.data_url;
  img.alt = `原图 ${result.source.name}`;

  const L = first.layout;
  const cov = ((L.content[0] * L.content[1]) / (L.canvas[0] * L.canvas[1])) * 100;
  const parts = [
    `画布 ${L.canvas[0]}×${L.canvas[1]}`,
    `内容 ${L.content[0]}×${L.content[1]}`,
    `偏移 (${L.offset[0]}, ${L.offset[1]})`,
    `占屏 ${cov.toFixed(0)}%`,
    `缩放 ${L.scale.toFixed(2)}×`,
    L.mode === 'fill' ? '裁切铺满' : '等比居中',
  ];
  if (first.crop) parts.push(first.crop);
  $('previewInfo').textContent = parts.join('  ·  ');
}

// --------------------------------------------------------------------------
// 队列
// --------------------------------------------------------------------------

function renderQueue() {
  const list = $('queueList');
  list.innerHTML = '';

  if (!state.queue.length) {
    const empty = document.createElement('li');
    empty.className = 'queue-empty';
    empty.textContent = '空';
    list.appendChild(empty);
    return;
  }

  for (const item of state.queue) {
    const li = document.createElement('li');
    li.className = `queue-item ${item.status}`;

    const main = document.createElement('div');
    main.className = 'queue-item-main';

    const name = document.createElement('span');
    name.className = 'queue-name';
    name.textContent = item.name;

    const progress = document.createElement('div');
    progress.className = 'progress';
    const bar = document.createElement('div');
    bar.className = 'progress-bar';
    let pct = item.progress.pages_total
      ? (item.progress.pages_done / item.progress.pages_total) * 100
      : 0;
    if (item.status === 'transferring') {
      pct = item.transferPercent ?? 0;
    } else if (item.status === 'done') {
      pct = 100;
    }
    bar.style.width = `${pct}%`;
    progress.appendChild(bar);

    const meta = document.createElement('span');
    meta.className = 'queue-meta';
    meta.textContent = queueMeta(item);

    main.append(name, progress, meta);

    // 已结束的项：× 是从列表移除（不再请求取消）；进行中的才是取消。
    const terminal = ['done', 'error', 'cancelled'].includes(item.status);
    const cancel = document.createElement('button');
    cancel.className = 'icon-btn';
    cancel.type = 'button';
    cancel.textContent = '×';
    cancel.setAttribute('aria-label', terminal ? `移除 ${item.name}` : `取消 ${item.name}`);
    cancel.title = terminal ? '从列表移除' : '取消任务';
    cancel.addEventListener('click', async () => {
      if (terminal) {
        state.queue = state.queue.filter((i) => i.id !== item.id);
        renderQueue();
        return;
      }
      await window.kindle.queueCancel(item.id);
      item.status = 'cancelled';
      renderQueue();
    });

    li.append(main, cancel);
    list.appendChild(li);
  }
}

function queueMeta(item) {
  const p = item.progress;
  switch (item.status) {
    case 'queued':
      return '等待中';
    case 'running':
      if (p.stage === 'write') return '正在写出…';
      return `${p.pages_done}/${p.pages_total} 页${p.eta ? ` · 约 ${Math.ceil(p.eta)} 秒` : ''}`;
    case 'transferring':
      return `正在传输 ${item.transferPercent ?? 0}%${item.transferFile ? ` · ${item.transferFile}` : ''}`;
    case 'done':
      if (item.transferFailed) return `完成 · ${formatSize(item.result?.size || 0)} · 传输失败`;
      return item.result
        ? `完成 · ${formatSize(item.result.size)}${item.transferred ? ' · 已传输' : ''}`
        : '完成';
    case 'error':
      return `失败：${item.error || ''}`;
    case 'cancelled':
      return '已取消';
    default:
      return '';
  }
}

async function startQueue() {
  const items = [];
  // 勾选了就只转选中的；一个都没勾选就全部转
  const targets = selectedIndices().length
    ? selectedIndices().map((i) => state.files[i])
    : state.files;

  for (const f of targets) {
    const idx = state.files.indexOf(f);
    const saved = state.activeFile;
    state.activeFile = idx;
    const job = currentJob();
    state.activeFile = saved;
    if (!job) continue;

    items.push({
      id: `job-${Date.now()}-${idx}`,
      name: f.name,
      job,
      transfer: $('autoTransfer').checked,
    });
  }
  if (!items.length) return;

  for (const item of items) {
    state.queue.push({
      ...item,
      status: 'queued',
      progress: { stage: 'init', pages_total: 0, pages_done: 0, pages_resumed: 0, eta: 0 },
      result: null,
      error: '',
      transferred: false,
    });
  }
  renderQueue();
  await window.kindle.queueAdd(items);
}

// --------------------------------------------------------------------------
// 事件绑定
// --------------------------------------------------------------------------

function bindEvents() {
  // 拖放与选文件
  const dz = $('dropzone');
  const pick = async () => {
    const paths = await window.kindle.pickFiles();
    if (paths.length) addFiles(paths);
  };
  dz.addEventListener('click', pick);
  dz.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      pick();
    }
  });
  dz.addEventListener('dragover', (e) => {
    e.preventDefault();
    dz.classList.add('dragover');
  });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', async (e) => {
    e.preventDefault();
    dz.classList.remove('dragover');
    const paths = [...e.dataTransfer.files].map((f) => f.path).filter(Boolean);
    if (paths.length) addFiles(paths);
  });

  $('btnPickFiles').addEventListener('click', pick);
  $('btnPickFolder').addEventListener('click', async () => {
    // 添加单个图片文件夹（把一整个目录当一本）
    const dirs = await window.kindle.pickFiles({ folder: true, title: '选择漫画文件夹' });
    if (dirs.length) addFiles(dirs);
  });
  $('btnScanFolder').addEventListener('click', scanFolder);

  $('btnClearFiles').addEventListener('click', () => {
    state.files = [];
    state.activeFile = -1;
    state.activePage = 0;
    state.previewCache.clear();
    renderFiles();
    requestPreview();
  });

  $('selectAll').addEventListener('change', (e) => {
    const checked = e.target.checked;
    for (const f of state.files) f.checked = checked;
    renderFiles();
  });

  $('btnRemoveSelected').addEventListener('click', () => {
    state.files = state.files.filter((f) => !f.checked);
    if (state.activeFile >= state.files.length) state.activeFile = state.files.length - 1;
    state.activePage = 0;
    state.previewCache.clear();
    renderFiles();
    requestPreview();
  });

  $('btnDetect').addEventListener('click', detectDevice);
  $('deviceSelect').addEventListener('change', () => {
    updateDeviceInfo();
    state.previewCache.clear();
    requestPreview();
  });
  $('customW').addEventListener('input', debounce(requestPreview, 400));
  $('customH').addEventListener('input', debounce(requestPreview, 400));

  // 输出格式
  for (const seg of document.querySelectorAll('.seg')) {
    seg.addEventListener('click', () => {
      for (const s of document.querySelectorAll('.seg')) {
        s.setAttribute('aria-checked', String(s === seg));
      }
      state.format = seg.dataset.format;
      $('formatHint').textContent = FORMAT_HINTS[state.format];
      $('virtualPanels').disabled = state.format !== 'kfx';
      $('panelHint').textContent =
        state.format === 'kfx'
          ? '仅 KFX 支持。需在设备 Aa 菜单里开启面板视图。'
          : `${state.format.toUpperCase()} 不支持虚拟面板。`;
      state.previewCache.clear();
      requestPreview();
    });
  }

  $('btnOutputDir').addEventListener('click', async () => {
    const dir = await window.kindle.pickOutputDir();
    if (dir) {
      state.outputDir = dir;
      $('outputDir').value = dir;
    }
  });

  // 预览视图
  for (const tab of document.querySelectorAll('.tab')) {
    tab.addEventListener('click', () => {
      for (const t of document.querySelectorAll('.tab')) {
        t.setAttribute('aria-selected', String(t === tab));
      }
      state.view = tab.dataset.view;
      const key = cacheKey(currentJob() || {}, state.activePage);
      const cached = state.previewCache.get(key);
      if (cached) renderPreview(cached);
    });
  }

  $('btnPrev').addEventListener('click', () => {
    state.activePage = Math.max(0, state.activePage - 1);
    requestPreview();
  });
  $('btnNext').addEventListener('click', () => {
    const file = state.files[state.activeFile];
    if (!file) return;
    state.activePage = Math.min(file.probe.pages - 1, state.activePage + 1);
    requestPreview();
  });

  // 选项变更触发重新预览
  const watch = [
    'fitMode', 'upscale', 'marginPx', 'cropMargins', 'cropPageNumbers', 'cropPower',
    'spreadMode', 'rightToLeft', 'grayscale', 'autocontrast', 'autolevel', 'gamma',
    'jpegQuality', 'virtualPanels',
  ];
  for (const id of watch) {
    $(id).addEventListener('change', () => {
      state.previewCache.clear();
      requestPreview();
    });
  }

  // 任何控件变更都存一次配置。滑块拖动会连续触发，所以做去抖。
  const persist = debounce(() => saveCurrentSettings(), 400);
  for (const el of document.querySelectorAll('select, input')) {
    el.addEventListener('change', persist);
    if (el.type === 'range' || el.type === 'number') {
      el.addEventListener('input', persist);
    }
  }
  for (const seg of document.querySelectorAll('.seg')) seg.addEventListener('click', persist);
  for (const tab of document.querySelectorAll('.tab')) tab.addEventListener('click', persist);

  // 滑块数值回显
  $('marginPx').addEventListener('input', (e) => ($('marginOut').textContent = e.target.value));
  $('cropPower').addEventListener('input', (e) => ($('cropPowerOut').textContent = Number(e.target.value).toFixed(1)));
  $('gamma').addEventListener('input', (e) => ($('gammaOut').textContent = Number(e.target.value).toFixed(1)));
  $('jpegQuality').addEventListener('input', (e) => ($('qualityOut').textContent = e.target.value));

  $('btnStart').addEventListener('click', startQueue);
  $('btnClearQueue').addEventListener('click', async () => {
    await window.kindle.queueClear();
    state.queue = state.queue.filter((i) => i.status === 'running');
    renderQueue();
  });

  // sidecar 事件
  window.kindle.on('sidecar-event', (msg) => {
    const item = state.queue.find((i) => i.id === msg.job);
    if (!item) return;
    if (msg.event === 'progress') {
      item.status = 'running';
      item.progress = msg.data;
    } else if (msg.event === 'done') {
      item.status = msg.data.ok ? 'done' : 'error';
      item.result = msg.data;
      if (!msg.data.ok) item.error = '已取消';
    } else if (msg.event === 'error') {
      item.status = 'error';
      item.error = msg.data.message;
      toast(`${item.name}：${msg.data.message}`, 'error');
    }
    renderQueue();
  });

  window.kindle.on('queue-item-done', ({ id, ok }) => {
    const item = state.queue.find((i) => i.id === id);
    if (!item) return;
    item.status = ok ? 'done' : 'error';
    renderQueue();
  });

  window.kindle.on('queue-item-error', ({ id, message }) => {
    const item = state.queue.find((i) => i.id === id);
    if (!item) return;
    item.status = 'error';
    item.error = message;
    toast(`${item.name}：${message}`, 'error');
    renderQueue();
  });

  window.kindle.on('transfer-progress', (p) => {
    const item = state.queue.find((i) => i.id === p.id);
    if (!item) return;
    item.status = 'transferring';
    item.transferPercent = p.percent ?? 0;
    item.transferFile = p.file || '';
    renderQueue();
  });

  window.kindle.on('transfer-result', (r) => {
    const item = state.queue.find((i) => i.id === r.id);
    if (!item) return;
    item.status = 'done';
    if (r.ok) {
      item.transferred = true;
      const method = r.method === 'mtp' ? 'MTP' : 'USB';
      toast(`已通过 ${method} 传输 ${r.copied.length} 个文件到 Kindle`, 'success');
    } else {
      item.transferFailed = true;
      // 传输失败时设备可能已掉线，提示要长一点并说清怎么恢复
      toast(`传输失败：${r.error}`, 'error', 12000);
      if (r.method === 'mtp') {
        $('deviceDot').className = 'dot warning';
        $('deviceText').textContent = '传输中断，请重新插拔数据线';
      }
    }
    renderQueue();
  });

  window.kindle.on('sidecar-exit', ({ code }) => {
    toast(`后台处理进程已退出（${code}），请重启应用`, 'error');
  });

  window.kindle.on('sidecar-failed', ({ message }) => {
    toast(`后台处理进程启动失败：${message}`, 'error');
    $('deviceDot').className = 'dot warning';
    $('deviceText').textContent = '后台进程未启动，转换功能不可用';
  });
}

// --------------------------------------------------------------------------
// 配置持久化
// --------------------------------------------------------------------------

/** 把界面当前状态收成一份配置。 */
function collectSettings() {
  return {
    device: $('deviceSelect').value,
    customWidth: Number($('customW').value) || 1272,
    customHeight: Number($('customH').value) || 1696,
    format: state.format,
    outputDir: state.outputDir,
    rightToLeft: $('rightToLeft').checked,
    fitMode: $('fitMode').value,
    upscale: $('upscale').checked,
    marginPx: Number($('marginPx').value),
    spreadMode: $('spreadMode').value,
    cropMargins: $('cropMargins').checked,
    cropPageNumbers: $('cropPageNumbers').checked,
    cropPower: Number($('cropPower').value),
    grayscale: $('grayscale').checked,
    autocontrast: $('autocontrast').checked,
    autolevel: $('autolevel').checked,
    gamma: Number($('gamma').value),
    jpegQuality: Number($('jpegQuality').value),
    virtualPanels: $('virtualPanels').value,
    autoTransfer: $('autoTransfer').checked,
    view: state.view,
  };
}

async function saveCurrentSettings() {
  try {
    await window.kindle.saveSettings(collectSettings());
  } catch (err) {
    // 存不了不影响使用，只提示一次
    if (!state.configWarned) {
      state.configWarned = true;
      toast(`配置保存失败：${err.message}`, 'error');
    }
  }
}

/** 把保存的配置回填到界面。必须在 loadDevices 之后调用（设备下拉要有选项）。 */
function applySettings(s) {
  if (!s) return;

  // 设备：只有预设里存在的才回填，否则保留默认
  const hasDevice = [...$('deviceSelect').options].some((o) => o.value === s.device);
  if (hasDevice) $('deviceSelect').value = s.device;
  updateDeviceInfo();

  $('customW').value = s.customWidth;
  $('customH').value = s.customHeight;

  // 输出格式
  if (FORMAT_HINTS[s.format]) {
    state.format = s.format;
    for (const seg of document.querySelectorAll('.seg')) {
      seg.setAttribute('aria-checked', String(seg.dataset.format === s.format));
    }
  }
  $('formatHint').textContent = FORMAT_HINTS[state.format];
  $('virtualPanels').disabled = state.format !== 'kfx';
  $('panelHint').textContent =
    state.format === 'kfx'
      ? '仅 KFX 支持。需在设备 Aa 菜单里开启面板视图。'
      : `${state.format.toUpperCase()} 不支持虚拟面板。`;

  if (s.outputDir) {
    state.outputDir = s.outputDir;
    $('outputDir').value = s.outputDir;
  }

  $('rightToLeft').checked = s.rightToLeft;
  $('fitMode').value = s.fitMode;
  $('upscale').checked = s.upscale;
  $('marginPx').value = s.marginPx;
  $('spreadMode').value = s.spreadMode;
  $('cropMargins').checked = s.cropMargins;
  $('cropPageNumbers').checked = s.cropPageNumbers;
  $('cropPower').value = s.cropPower;
  $('grayscale').checked = s.grayscale;
  $('autocontrast').checked = s.autocontrast;
  $('autolevel').checked = s.autolevel;
  $('gamma').value = s.gamma;
  $('jpegQuality').value = s.jpegQuality;
  $('virtualPanels').value = s.virtualPanels;
  $('autoTransfer').checked = s.autoTransfer;

  // 预览视图
  state.view = s.view;
  for (const tab of document.querySelectorAll('.tab')) {
    tab.setAttribute('aria-selected', String(tab.dataset.view === s.view));
  }

  // 滑块回显
  $('marginOut').textContent = s.marginPx;
  $('cropPowerOut').textContent = Number(s.cropPower).toFixed(1);
  $('gammaOut').textContent = Number(s.gamma).toFixed(1);
  $('qualityOut').textContent = s.jpegQuality;
}

// --------------------------------------------------------------------------
// 启动
// --------------------------------------------------------------------------

async function init() {
  bindEvents();
  $('formatHint').textContent = FORMAT_HINTS[state.format];
  try {
    await loadDevices();
  } catch (err) {
    toast(`无法加载设备列表：${err.message}`, 'error');
  }

  // 设备列表就绪后才能回填配置
  try {
    const settings = await window.kindle.loadSettings();
    applySettings(settings);
  } catch (err) {
    toast(`读取配置失败：${err.message}`, 'error');
  }

  detectDevice();
  renderFiles();
  renderQueue();
}

init();
