// 设置窗口的最小安全桥：只读写全局设置，不暴露设备、文件或队列能力。
const { contextBridge, ipcRenderer } = require('electron');

const listeners = new Set();

function argumentValue(name) {
  const prefix = `--${name}=`;
  const arg = process.argv.find((item) => item.startsWith(prefix));
  return arg ? arg.slice(prefix.length) : '';
}

const themePreferences = ['dark', 'light', 'system'];
const themePreferenceArg = argumentValue('initial-theme-preference');
const resolvedThemeArg = argumentValue('initial-resolved-theme');
const initialTheme = themePreferences.includes(themePreferenceArg) ? themePreferenceArg : 'dark';
const initialResolvedTheme =
  resolvedThemeArg === 'light' || resolvedThemeArg === 'dark'
    ? resolvedThemeArg
    : initialTheme === 'light'
      ? 'light'
      : 'dark';
const platformArg = argumentValue('initial-platform');
const initialPlatform = ['darwin', 'win32', 'linux'].includes(platformArg) ? platformArg : 'darwin';

ipcRenderer.on('global-settings-changed', (_event, data) => {
  for (const handler of [...listeners]) handler(data);
});

contextBridge.exposeInMainWorld('appSettings', {
  initialTheme,
  initialResolvedTheme,
  initialPlatform,
  load: () => ipcRenderer.invoke('global-settings-load'),
  save: (partial) => ipcRenderer.invoke('global-settings-save', partial),
  onChange: (handler) => {
    listeners.add(handler);
    return () => {
      listeners.delete(handler);
    };
  },
});
