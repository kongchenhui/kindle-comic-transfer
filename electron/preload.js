// 渲染进程与主进程之间的安全桥。
const { contextBridge, ipcRenderer } = require('electron');

const listeners = new Map();

function argumentValue(name) {
  const prefix = `--${name}=`;
  const arg = process.argv.find((item) => item.startsWith(prefix));
  return arg ? arg.slice(prefix.length) : '';
}

const themePreferences = ['dark', 'light', 'system'];
const initialPlatformArg = argumentValue('initial-platform');
const knownPlatforms = ['darwin', 'win32', 'linux'];
const initialPlatform = knownPlatforms.includes(initialPlatformArg)
  ? initialPlatformArg
  : typeof process !== 'undefined' && process.platform
    ? process.platform
    : 'darwin';
const themePreferenceArg = argumentValue('initial-theme-preference');
const resolvedThemeArg = argumentValue('initial-resolved-theme');
const initialTheme = themePreferences.includes(themePreferenceArg)
  ? themePreferenceArg
  : 'dark';
const initialResolvedTheme =
  resolvedThemeArg === 'light' || resolvedThemeArg === 'dark'
    ? resolvedThemeArg
    : initialTheme === 'light'
      ? 'light'
      : 'dark';

ipcRenderer.on('sidecar-event', (_event, msg) => {
  const handlers = listeners.get('sidecar-event') || [];
  for (const h of handlers) h(msg);
});

ipcRenderer.on('queue-item-start', (_event, data) => {
  for (const h of listeners.get('queue-item-start') || []) h(data);
});
ipcRenderer.on('queue-item-done', (_event, data) => {
  for (const h of listeners.get('queue-item-done') || []) h(data);
});
ipcRenderer.on('queue-item-error', (_event, data) => {
  for (const h of listeners.get('queue-item-error') || []) h(data);
});
ipcRenderer.on('transfer-progress', (_event, data) => {
  for (const h of listeners.get('transfer-progress') || []) h(data);
});
ipcRenderer.on('transfer-result', (_event, data) => {
  for (const h of listeners.get('transfer-result') || []) h(data);
});
ipcRenderer.on('sidecar-exit', (_event, data) => {
  for (const h of listeners.get('sidecar-exit') || []) h(data);
});
ipcRenderer.on('sidecar-failed', (_event, data) => {
  for (const h of listeners.get('sidecar-failed') || []) h(data);
});
ipcRenderer.on('global-settings-changed', (_event, data) => {
  for (const h of listeners.get('global-settings-changed') || []) h(data);
});

contextBridge.exposeInMainWorld('kindle', {
  // 主进程在创建窗口时同步下发的初始主题，页面首帧前即可使用。
  initialTheme,
  initialResolvedTheme,
  initialPlatform,
  call: (cmd, args) => ipcRenderer.invoke('sidecar-call', { cmd, args }),
  loadSettings: () => ipcRenderer.invoke('settings-load'),
  saveSettings: (partial) => ipcRenderer.invoke('settings-save', partial),
  openSettings: () => ipcRenderer.invoke('open-settings-window'),
  pickFiles: (options) => ipcRenderer.invoke('pick-files', options),
  pickTransferFiles: (options) => ipcRenderer.invoke('pick-transfer-files', options),
  inspectFiles: (paths) => ipcRenderer.invoke('inspect-files', paths),
  pickOutputDir: (options) => ipcRenderer.invoke('pick-output-dir', options),
  pickOutputFile: (opts) => ipcRenderer.invoke('pick-output-file', opts),
  queueAdd: (items) => ipcRenderer.invoke('queue-add', items),
  queueCancel: (id) => ipcRenderer.invoke('queue-cancel', id),
  queueClear: () => ipcRenderer.invoke('queue-clear'),
  queueState: () => ipcRenderer.invoke('queue-state'),
  openPath: (target) => ipcRenderer.invoke('open-path', target),
  openExternal: (url) => ipcRenderer.invoke('open-external', url),
  on: (channel, handler) => {
    if (!listeners.has(channel)) listeners.set(channel, []);
    listeners.get(channel).push(handler);
    return () => {
      const arr = listeners.get(channel) || [];
      const idx = arr.indexOf(handler);
      if (idx >= 0) arr.splice(idx, 1);
    };
  },
});
