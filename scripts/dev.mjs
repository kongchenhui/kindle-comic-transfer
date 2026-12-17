#!/usr/bin/env node
// 开发模式：Vite 开发服务器提供渲染层（React HMR），Electron 通过
// VITE_DEV_SERVER_URL 加载它；electron/ 下的主进程与 preload 变化时重启
// Electron。Vite 挂掉或收到 Ctrl+C 时一起退出。
import { spawn } from 'node:child_process';
import { watch } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const root = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
process.chdir(root);

const require = createRequire(import.meta.url);
const electronPath = require('electron');
if (typeof electronPath !== 'string') {
  console.error('[dev] 无法定位 Electron 可执行文件，请先执行 npm install');
  process.exit(1);
}

const extraArgs = process.argv.slice(2);
const server = await createServer({ clearScreen: false });
await server.listen();
const devUrl =
  server.resolvedUrls?.local?.[0] ?? `http://127.0.0.1:${server.config.server.port}/`;
console.log(`[dev] 渲染层开发服务器: ${devUrl}`);

let electronProcess = null;
let restartPending = false;
let restartTimer = null;
let shuttingDown = false;

function launchElectron() {
  const env = { ...process.env, VITE_DEV_SERVER_URL: devUrl };
  // 某些终端环境预设了这个变量，会让 Electron 以 Node 模式启动。
  delete env.ELECTRON_RUN_AS_NODE;
  const child = spawn(electronPath, [root, ...extraArgs], {
    cwd: root,
    env,
    stdio: 'inherit',
  });
  electronProcess = child;
  child.on('error', (error) => {
    console.error(`[dev] 启动 Electron 失败: ${error.message}`);
  });
  child.on('close', (code, signal) => {
    if (electronProcess === child) electronProcess = null;
    if (shuttingDown) return;
    if (restartPending) {
      restartPending = false;
      launchElectron();
      return;
    }
    console.log(
      `[dev] Electron 已退出（${signal ?? code}）。Vite 仍在运行；保存 electron/main.js 会重新启动 Electron，Ctrl+C 退出。`,
    );
  });
}

function restartElectron(reason) {
  if (shuttingDown) return;
  if (!electronProcess) {
    console.log(`[dev] ${reason}，重新启动 Electron…`);
    launchElectron();
    return;
  }
  if (restartPending) return;
  restartPending = true;
  console.log(`[dev] ${reason}，重启 Electron…`);
  electronProcess.kill();
}

const electronFiles = new Set(['main.js', 'preload.js', 'settings-preload.js']);
const watchedDir = path.join(root, 'electron');
const watchers = [];
try {
  const watcher = watch(watchedDir, (_event, filename) => {
    const name = filename ? String(filename) : '';
    if (name && !electronFiles.has(name)) return;
    if (restartTimer) clearTimeout(restartTimer);
    restartTimer = setTimeout(() => {
      restartTimer = null;
      restartElectron('主进程/preload 文件已变化');
    }, 150);
  });
  watcher.on('error', (error) => console.error(`[dev] 主进程监听失败: ${error.message}`));
  watchers.push(watcher);
} catch (error) {
  console.error(`[dev] 无法监听主进程文件: ${error.message}`);
}

async function shutdown() {
  if (shuttingDown) return;
  shuttingDown = true;
  if (restartTimer) clearTimeout(restartTimer);
  for (const watcher of watchers) watcher.close();
  if (electronProcess) {
    electronProcess.kill();
    electronProcess = null;
  }
  await server.close();
  process.exit(0);
}

process.on('SIGINT', () => void shutdown());
process.on('SIGTERM', () => void shutdown());

launchElectron();
