#!/usr/bin/env node
// 把 sidecar 打成单文件可执行程序（PyInstaller）。
// 必须在目标平台上运行；跨平台产物由 CI 在各平台分别构建。
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const sidecar = path.join(root, 'sidecar');

function findPython() {
  if (process.env.PYTHON) return process.env.PYTHON;
  const venv = path.join(
    sidecar,
    '.venv',
    process.platform === 'win32' ? 'Scripts' : 'bin',
    process.platform === 'win32' ? 'python.exe' : 'python',
  );
  if (existsSync(venv)) return venv;
  throw new Error(
    `找不到 sidecar 虚拟环境：${venv}\n` +
      '请先在 sidecar/ 下创建 .venv 并安装 pillow、pymupdf、py7zr、pytest、pyinstaller。',
  );
}

const python = findPython();
const result = spawnSync(
  python,
  ['-m', 'PyInstaller', 'kindletool.spec', '--noconfirm', '--log-level', 'WARN'],
  { cwd: sidecar, stdio: 'inherit', env: process.env },
);
if (result.error) throw result.error;
if (result.status !== 0) process.exit(result.status ?? 1);
console.log('built sidecar');
