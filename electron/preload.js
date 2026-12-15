// 渲染进程与主进程之间的安全桥。
const { contextBridge, ipcRenderer } = require('electron');

const listeners = new Map();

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

contextBridge.exposeInMainWorld('kindle', {
  call: (cmd, args) => ipcRenderer.invoke('sidecar-call', { cmd, args }),
  loadSettings: () => ipcRenderer.invoke('settings-load'),
  saveSettings: (partial) => ipcRenderer.invoke('settings-save', partial),
  pickFiles: (options) => ipcRenderer.invoke('pick-files', options),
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
