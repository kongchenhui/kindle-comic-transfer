// Electron 主进程：管理 sidecar 生命周期、任务队列、文件对话框与配置持久化。
const { app, BrowserWindow, Menu, ipcMain, dialog, shell, nativeTheme } = require('electron');
const path = require('path');
const fs = require('fs');
const { spawn } = require('child_process');
const readline = require('readline');

let mainWindow = null;
let settingsWindow = null;
let sidecar = null;
let sidecarReady = null;
let requestSeq = 0;
const pending = new Map();
const queue = [];
let running = null;
// 仅供截图/冒烟调试：窗口在后台渲染，不显示、不抢焦点。
const HEADLESS = process.argv.includes('--headless');

// --------------------------------------------------------------------------
// 配置持久化
//
// 存在 userData 目录（~/Library/Application Support/Kindle 漫画传输/），
// 而不是 localStorage：localStorage 跟着窗口 session，换个窗口或清缓存就没了。
// --------------------------------------------------------------------------

// 打包后 userData 是「~/Library/Application Support/Kindle 漫画传输」；
// 开发时是「.../Electron」，和机器上其他 Electron 应用串台。
// 这里统一按产品名建目录，两种模式共用同一份配置。
const CONFIG_DIR = () =>
  path.join(app.getPath('appData'), 'Kindle 漫画传输');

const CONFIG_FILE = () => path.join(CONFIG_DIR(), 'settings.json');

const THEME_PREFERENCES = new Set(['dark', 'light', 'system']);
const LANGUAGE_PREFERENCES = new Set(['zh-CN', 'en']);
const GLOBAL_SETTING_KEYS = new Set(['language', 'theme']);
const CONVERSION_SETTING_KEYS = new Set([
  'device', 'customWidth', 'customHeight', 'format', 'outputDir',
  'rightToLeft', 'fitMode', 'upscale', 'marginPx', 'spreadMode',
  'cropMargins', 'cropPageNumbers', 'cropPower', 'grayscale',
  'autocontrast', 'autolevel', 'gamma', 'jpegQuality', 'virtualPanels',
  'autoTransfer', 'view',
]);

// 与 styles/themes/*.less 里的 --color-background 保持一致，
// 避免窗口显示到首帧渲染前露出另一种主题的底色。
const WINDOW_BACKGROUND = {
  dark: '#09090b',
  light: '#fafafa',
};

// 与 TopBar.module.less 的顶栏（--color-card）保持一致，并设置窗口控制按钮的
// 前景色，让 Windows/Linux 的系统标题栏区域跟随主题。高度与顶栏一致。
const TOPBAR_BACKGROUND = {
  dark: '#18181b',
  light: '#ffffff',
};
const TOPBAR_SYMBOL = {
  dark: '#fafafa',
  light: '#18181b',
};
const TOPBAR_HEIGHT = 52;

function normalizeThemePreference(value) {
  return typeof value === 'string' && THEME_PREFERENCES.has(value) ? value : 'dark';
}

function normalizeLanguagePreference(value) {
  return typeof value === 'string' && LANGUAGE_PREFERENCES.has(value) ? value : 'zh-CN';
}

function loadGlobalSettings() {
  const settings = loadSettings();
  return {
    language: normalizeLanguagePreference(settings.language),
    theme: normalizeThemePreference(settings.theme),
  };
}

function resolveTheme(preference) {
  return preference === 'system'
    ? (nativeTheme.shouldUseDarkColors ? 'dark' : 'light')
    : preference;
}

function titleBarOverlayOptions(resolvedTheme) {
  return {
    color: TOPBAR_BACKGROUND[resolvedTheme],
    symbolColor: TOPBAR_SYMBOL[resolvedTheme],
    height: TOPBAR_HEIGHT,
  };
}

function applyWindowTheme(preference) {
  const resolved = resolveTheme(normalizeThemePreference(preference));
  for (const win of [mainWindow, settingsWindow]) {
    if (!win || win.isDestroyed()) continue;
    win.setBackgroundColor(WINDOW_BACKGROUND[resolved]);
    if (process.platform !== 'darwin') {
      win.setTitleBarOverlay(titleBarOverlayOptions(resolved));
    }
  }
}

function broadcastGlobalSettings() {
  const globalSettings = loadGlobalSettings();
  for (const win of [mainWindow, settingsWindow]) {
    if (win && !win.isDestroyed()) {
      win.webContents.send('global-settings-changed', globalSettings);
    }
  }
}

// 需要记住的字段。设备型号与输出格式是最重要的——换设备才需要改，
// 其余选项多数时候沿用上次的值。
const DEFAULT_SETTINGS = {
  version: 1,
  device: 'kpw6',
  customWidth: 1272,
  customHeight: 1696,
  format: 'kfx',
  outputDir: '',
  rightToLeft: true,
  fitMode: 'auto',
  upscale: true,
  marginPx: 0,
  spreadMode: 'split',
  cropMargins: true,
  cropPageNumbers: true,
  cropPower: 1.0,
  grayscale: true,
  autocontrast: true,
  autolevel: false,
  gamma: 1.0,
  jpegQuality: 85,
  virtualPanels: 'off',
  autoTransfer: true,
  view: 'split',
  language: 'zh-CN',
  theme: 'dark',
};

let settingsCache = null;

function loadSettings() {
  if (settingsCache) return settingsCache;
  let loaded = {};
  try {
    const raw = fs.readFileSync(CONFIG_FILE(), 'utf-8');
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === 'object') loaded = parsed;
  } catch (err) {
    // 文件不存在或损坏：用默认值，不打断启动
    if (err.code !== 'ENOENT') {
      console.error('读取配置失败，使用默认值:', err.message);
    }
  }
  // 只接受已知字段，避免旧版本遗留的垃圾字段累积
  const merged = { ...DEFAULT_SETTINGS };
  for (const key of Object.keys(DEFAULT_SETTINGS)) {
    if (key in loaded && typeof loaded[key] === typeof DEFAULT_SETTINGS[key]) {
      merged[key] = loaded[key];
    }
  }
  settingsCache = merged;
  return merged;
}

function saveSettings(partial) {
  const current = loadSettings();
  const next = { ...current };
  for (const [key, value] of Object.entries(partial || {})) {
    if (key in DEFAULT_SETTINGS) next[key] = value;
  }
  next.version = DEFAULT_SETTINGS.version;

  // 落盘成功才更新缓存，否则内存状态会和磁盘不一致
  try {
    const file = CONFIG_FILE();
    fs.mkdirSync(path.dirname(file), { recursive: true });
    // 先写临时文件再改名，避免写到一半崩溃留下半个 JSON
    const tmp = `${file}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(next, null, 2), 'utf-8');
    fs.renameSync(tmp, file);
  } catch (err) {
    console.error('保存配置失败:', err.message);
    return { ok: false, error: String(err.message || err) };
  }
  settingsCache = next;
  return { ok: true };
}

function saveOwnedSettings(partial, allowedKeys) {
  if (!partial || typeof partial !== 'object' || Array.isArray(partial)) {
    return { ok: false, error: '无效的设置内容' };
  }
  for (const key of Object.keys(partial)) {
    if (!allowedKeys.has(key)) {
      return { ok: false, error: `当前窗口无权修改设置项: ${key}` };
    }
  }
  if ('theme' in partial && !THEME_PREFERENCES.has(partial.theme)) {
    return { ok: false, error: '无效的主题' };
  }
  if ('language' in partial && !LANGUAGE_PREFERENCES.has(partial.language)) {
    return { ok: false, error: '无效的语言' };
  }
  return saveSettings(partial);
}

function sidecarPath() {
  // 打包后 sidecar 是 extraResources 里的单文件可执行程序；
  // 开发时用 venv 里的 python 跑源码。
  if (app.isPackaged) {
    const binary = path.join(
      process.resourcesPath,
      'sidecar',
      process.platform === 'win32' ? 'kindletool.exe' : 'kindletool'
    );
    return { binary, args: [] };
  }
  const python = path.join(
    __dirname,
    '..',
    'sidecar',
    '.venv',
    process.platform === 'win32' ? 'Scripts' : 'bin',
    process.platform === 'win32' ? 'python.exe' : 'python'
  );
  const script = path.join(__dirname, '..', 'sidecar', 'main.py');
  return { binary: python, args: [script] };
}

function startSidecar() {
  if (sidecar) return sidecarReady;

  const { binary, args } = sidecarPath();
  sidecar = spawn(binary, args, {
    stdio: ['pipe', 'pipe', 'pipe'],
    // Windows 下不要弹出控制台窗口（sidecar 需要 stdio 管道，不能编译成 GUI 程序）
    windowsHide: true,
    env: {
      ...process.env,
      PYTHONUNBUFFERED: '1',
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    },
  });

  sidecarReady = new Promise((resolve) => {
    const rl = readline.createInterface({ input: sidecar.stdout });
    rl.on('line', (line) => {
      if (!line.trim()) return;
      let msg;
      try {
        msg = JSON.parse(line);
      } catch {
        return;
      }
      if (msg.event === 'ready') {
        resolve(msg.data);
        return;
      }
      if (msg.event) {
        forwardEvent(msg);
        return;
      }
      const entry = pending.get(msg.id);
      if (entry) {
        pending.delete(msg.id);
        if (msg.ok) entry.resolve(msg.result);
        else entry.reject(new Error(msg.error || 'sidecar 调用失败'));
      }
    });
  });

  sidecar.stderr.on('data', (chunk) => {
    process.stderr.write(`[sidecar] ${chunk}`);
  });

  // 启动失败（找不到可执行文件等）必须能被感知，否则界面会一直卡在
  // 「正在检测设备…」，而 sidecarReady 永远不 resolve。
  sidecar.on('error', (err) => {
    process.stderr.write(`[sidecar] 启动失败: ${err.message}\n`);
    if (mainWindow) {
      mainWindow.webContents.send('sidecar-failed', { message: String(err.message || err) });
    }
  });

  sidecar.on('exit', (code) => {
    for (const [, entry] of pending) {
      entry.reject(new Error(`sidecar 退出（${code}）`));
    }
    pending.clear();
    sidecar = null;
    sidecarReady = null;
    if (mainWindow) {
      mainWindow.webContents.send('sidecar-exit', { code });
    }
  });

  return sidecarReady;
}

function call(cmd, args = {}) {
  return startSidecar().then(
    () =>
      new Promise((resolve, reject) => {
        const id = ++requestSeq;
        pending.set(id, { resolve, reject });
        sidecar.stdin.write(JSON.stringify({ id, cmd, args }) + '\n');
      })
  );
}

function forwardEvent(msg) {
  handleSidecarEvent(msg);
}

// --------------------------------------------------------------------------
// 任务队列：串行执行，转换完成后自动传输
// --------------------------------------------------------------------------

async function runQueue() {
  if (running) return;
  const item = queue.shift();
  if (!item) return;
  running = item;

  const send = (channel, payload) => {
    if (mainWindow) mainWindow.webContents.send(channel, payload);
  };

  try {
    send('queue-item-start', { id: item.id });
    const result = await call('convert_async', { id: item.id, job: item.job });
    if (!result || !result.started) throw new Error('任务未能启动');
    // 结果通过 sidecar-event 的 done/error 事件回来，由 onJobDone 处理
  } catch (err) {
    send('queue-item-error', { id: item.id, message: String(err.message || err) });
    running = null;
    setImmediate(runQueue);
  }
}

// 把 sidecar 的异步事件转给渲染进程，并推进队列状态
function handleSidecarEvent(msg) {
  if (!mainWindow) return;
  mainWindow.webContents.send('sidecar-event', msg);

  // 传输进度：此时 running 就是正在自动传输的那个队列项。
  // 带 transfer_id 的是「原始数据」页的直传，进度只通过 sidecar-event
  // 发给页面，不能算到正在转换/传输的队列项头上。
  if (
    msg.event === 'transfer-progress' &&
    running &&
    !(msg.data && msg.data.transfer_id)
  ) {
    mainWindow.webContents.send('transfer-progress', {
      id: running.id,
      ...(msg.data || {}),
    });
  }

  if (msg.event === 'done' || msg.event === 'error') {
    const item = running;
    if (item && item.id === msg.job) {
      const ok = msg.event === 'done' && msg.data.ok;
      mainWindow.webContents.send('queue-item-done', {
        id: item.id,
        ok,
        data: msg.data,
      });
      // 自动传输
      if (ok && item.transfer) {
        call('transfer', { files: [msg.data.output] })
          .then((r) => mainWindow.webContents.send('transfer-result', { id: item.id, ...r }))
          .catch((e) =>
            mainWindow.webContents.send('transfer-result', {
              id: item.id,
              ok: false,
              error: String(e.message || e),
            })
          )
          .finally(() => {
            running = null;
            setImmediate(runQueue);
          });
        return;
      }
      running = null;
      setImmediate(runQueue);
    }
  }
}

// --------------------------------------------------------------------------
// IPC
// --------------------------------------------------------------------------

ipcMain.handle('sidecar-call', async (_event, { cmd, args }) => {
  return call(cmd, args);
});

function isSender(event, win) {
  return Boolean(win && !win.isDestroyed() && event.sender === win.webContents);
}

ipcMain.handle('settings-load', async (event) => {
  if (!isSender(event, mainWindow)) throw new Error('当前窗口无权读取转换设置');
  return { ...loadSettings(), configFile: CONFIG_FILE() };
});

ipcMain.handle('settings-save', async (event, partial) => {
  if (!isSender(event, mainWindow)) {
    return { ok: false, error: '当前窗口无权修改转换设置' };
  }
  return saveOwnedSettings(partial, CONVERSION_SETTING_KEYS);
});

ipcMain.handle('global-settings-load', async (event) => {
  if (!isSender(event, settingsWindow)) throw new Error('当前窗口无权读取全局设置');
  return loadGlobalSettings();
});

ipcMain.handle('global-settings-save', async (event, partial) => {
  if (!isSender(event, settingsWindow)) {
    return { ok: false, error: '当前窗口无权修改全局设置' };
  }
  const result = saveOwnedSettings(partial, GLOBAL_SETTING_KEYS);
  if (!result.ok) return result;
  const globalSettings = loadGlobalSettings();
  applyWindowTheme(globalSettings.theme);
  broadcastGlobalSettings();
  return { ok: true, settings: globalSettings };
});

ipcMain.handle('open-settings-window', async (event) => {
  if (!isSender(event, mainWindow)) return { ok: false };
  createSettingsWindow();
  return { ok: true };
});

ipcMain.handle('pick-files', async (_event, options = {}) => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: options.title || '选择漫画文件',
    properties: options.folder ? ['openDirectory', 'multiSelections'] : ['openFile', 'multiSelections'],
    filters: options.folder
      ? undefined
      : [
          { name: '漫画文件', extensions: ['cbz', 'zip', 'cbr', 'rar', 'cb7', '7z', 'pdf', 'epub', 'mobi', 'azw', 'azw3', 'kfx'] },
          { name: '所有文件', extensions: ['*'] },
        ],
  });
  return result.canceled ? [] : result.filePaths;
});

ipcMain.handle('pick-transfer-files', async (_event, options = {}) => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: options.title || '选择要传输的文件',
    properties: ['openFile', 'multiSelections'],
    filters: [
      {
        name: '电子书与漫画',
        extensions: [
          'kfx', 'azw3', 'azw', 'mobi', 'pdf', 'epub', 'txt',
          'cbz', 'cbr', 'cb7', 'zip', 'rar', '7z',
        ],
      },
      { name: '所有文件', extensions: ['*'] },
    ],
  });
  return result.canceled ? [] : result.filePaths;
});

// 原始数据页只传输已存在的普通文件，不在这里做格式解析；
// 目录交给渲染层给出明确提示，避免把整个文件夹误当成文件传给设备。
ipcMain.handle('inspect-files', async (_event, paths) => {
  if (!Array.isArray(paths)) return { files: [], rejected: [] };
  const unique = [];
  const seen = new Set();
  for (const item of paths) {
    if (typeof item !== 'string' || !item || seen.has(item)) continue;
    seen.add(item);
    unique.push(item);
  }

  const inspected = await Promise.all(
    unique.map(async (filePath) => {
      try {
        const info = await fs.promises.stat(filePath);
        if (!info.isFile()) {
          return {
            rejected: {
              path: filePath,
              name: path.basename(filePath),
              reason: 'not_file',
            },
          };
        }
        return {
          file: {
            path: filePath,
            name: path.basename(filePath),
            size: info.size,
          },
        };
      } catch (err) {
        return {
          rejected: {
            path: filePath,
            name: path.basename(filePath),
            reason: err && err.code === 'ENOENT' ? 'not_found' : 'stat_failed',
          },
        };
      }
    })
  );

  const files = [];
  const rejected = [];
  for (const entry of inspected) {
    if (entry.file) files.push(entry.file);
    else if (entry.rejected) rejected.push(entry.rejected);
  }
  return { files, rejected };
});

ipcMain.handle('pick-output-dir', async (_event, options = {}) => {
  const result = await dialog.showOpenDialog(mainWindow, {
    title: options.title || '选择输出目录',
    properties: ['openDirectory', 'createDirectory'],
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle('pick-output-file', async (_event, { defaultName, format }) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    title: '保存为',
    defaultPath: defaultName,
    filters: [{ name: format.toUpperCase(), extensions: [format] }],
  });
  return result.canceled ? null : result.filePath;
});

ipcMain.handle('queue-add', async (_event, items) => {
  for (const item of items) queue.push(item);
  runQueue();
  return { queued: queue.length, running: running ? running.id : null };
});

ipcMain.handle('queue-cancel', async (_event, id) => {
  if (running && running.id === id) {
    return call('cancel', { id });
  }
  const idx = queue.findIndex((i) => i.id === id);
  if (idx >= 0) queue.splice(idx, 1);
  return { ok: true };
});

ipcMain.handle('queue-clear', async () => {
  queue.length = 0;
  return { ok: true };
});

ipcMain.handle('queue-state', async () => ({
  queued: queue.map((i) => ({ id: i.id, name: path.basename(i.job.input_path) })),
  running: running ? { id: running.id, name: path.basename(running.job.input_path) } : null,
}));

ipcMain.handle('open-path', async (_event, target) => {
  shell.showItemInFolder(target);
  return { ok: true };
});

ipcMain.handle('open-external', async (_event, url) => {
  await shell.openExternal(url);
  return { ok: true };
});

// --------------------------------------------------------------------------
// 窗口
// --------------------------------------------------------------------------

function loadRendererPage(win, page) {
  const devServerUrl = process.env.VITE_DEV_SERVER_URL;
  if (devServerUrl) {
    // 开发模式由 Vite 提供渲染层，才能启用 React Fast Refresh / HMR。
    const base = devServerUrl.endsWith('/') ? devServerUrl : `${devServerUrl}/`;
    win.loadURL(new URL(page, base).toString());
    return;
  }
  win.loadFile(path.join(__dirname, '..', 'dist', page));
}

function createWindow() {
  // 首帧前就要知道主题：从主进程同步读取已保存的偏好，随窗口参数下发给
  // preload，页面可在绘制前写入 data-theme，并把窗口底色设成同一主题。
  const themePreference = normalizeThemePreference(loadSettings().theme);
  const resolvedTheme = resolveTheme(themePreference);

  const windowOptions = {
    show: !HEADLESS,
    width: 1280,
    height: 860,
    minWidth: 1024,
    minHeight: 680,
    // Electron 45 内置窗口几何记忆：位置、大小、最大化/全屏状态恢复，
    // 超出屏幕范围时自动夹回可见区域。name 在本次应用运行内必须唯一。
    name: 'kindle-main',
    windowStatePersistence: true,
    title: 'Kindle 漫画传输',
    backgroundColor: WINDOW_BACKGROUND[resolvedTheme],
  };
  if (process.platform === 'darwin') {
    // macOS 隐藏标题栏，保留交通灯按钮。
    windowOptions.titleBarStyle = 'hiddenInset';
  } else {
    // Windows/Linux 也隐藏原生标题栏，顶栏自绘；窗口控制按钮用 overlay
    // 叠在顶栏右侧，颜色跟随主题（由 applyWindowTheme 更新）。
    windowOptions.titleBarStyle = 'hidden';
    windowOptions.titleBarOverlay = titleBarOverlayOptions(resolvedTheme);
  }
  mainWindow = new BrowserWindow({
    ...windowOptions,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: [
        `--initial-theme-preference=${themePreference}`,
        `--initial-resolved-theme=${resolvedTheme}`,
        `--initial-platform=${process.platform}`,
      ],
    },
  });

  loadRendererPage(mainWindow, 'index.html');

  mainWindow.on('closed', () => {
    if (settingsWindow && !settingsWindow.isDestroyed()) {
      settingsWindow.close();
    }
    mainWindow = null;
  });
}

function createSettingsWindow() {
  if (settingsWindow && !settingsWindow.isDestroyed()) {
    if (settingsWindow.isMinimized()) settingsWindow.restore();
    settingsWindow.show();
    settingsWindow.focus();
    return;
  }

  const themePreference = normalizeThemePreference(loadSettings().theme);
  const resolvedTheme = resolveTheme(themePreference);
  const windowOptions = {
    width: 600,
    height: 380,
    minWidth: 480,
    minHeight: 360,
    center: true,
    name: 'kindle-settings',
    // 设置窗口只记忆位置和大小，不恢复最大化/全屏状态。
    windowStatePersistence: { displayMode: false },
    maximizable: false,
    fullscreenable: false,
    title: '设置',
    backgroundColor: WINDOW_BACKGROUND[resolvedTheme],
  };
  if (process.platform === 'darwin') {
    windowOptions.titleBarStyle = 'hiddenInset';
  } else {
    windowOptions.titleBarStyle = 'hidden';
    windowOptions.titleBarOverlay = titleBarOverlayOptions(resolvedTheme);
  }

  settingsWindow = new BrowserWindow({
    ...windowOptions,
    webPreferences: {
      preload: path.join(__dirname, 'settings-preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      additionalArguments: [
        `--initial-theme-preference=${themePreference}`,
        `--initial-resolved-theme=${resolvedTheme}`,
        `--initial-platform=${process.platform}`,
      ],
    },
  });

  loadRendererPage(settingsWindow, 'settings.html');
  settingsWindow.on('closed', () => {
    settingsWindow = null;
  });
}

function setupApplicationMenu() {
  if (process.platform !== 'darwin') {
    // Windows/Linux 不需要菜单栏：顶栏已经有全部操作入口。
    Menu.setApplicationMenu(null);
    return;
  }
  // macOS 的菜单在系统顶栏；保留最小菜单，确保 Cmd+C/V、Cmd+Q 等快捷键可用。
  Menu.setApplicationMenu(
    Menu.buildFromTemplate([
      { role: 'appMenu' },
      { role: 'editMenu' },
      { role: 'windowMenu' },
    ])
  );
}

app.whenReady().then(async () => {
  setupApplicationMenu();
  // 系统主题变化时，仅「跟随系统」的窗口底色/标题栏需要跟着更新。
  nativeTheme.on('updated', () => {
    applyWindowTheme(loadSettings().theme);
  });
  createWindow();
  try {
    await startSidecar();
  } catch (err) {
    console.error('sidecar 启动失败', err);
  }
});

app.on('window-all-closed', () => {
  if (sidecar) sidecar.kill();
  if (process.platform !== 'darwin') app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});

app.on('before-quit', () => {
  if (sidecar) sidecar.kill();
});

// 开发模式热重启时，Node 子进程会收到 SIGTERM；走正常退出流程，
// 让 sidecar 随主进程一起结束。
if (process.env.VITE_DEV_SERVER_URL) {
  process.on('SIGTERM', () => app.quit());
}
