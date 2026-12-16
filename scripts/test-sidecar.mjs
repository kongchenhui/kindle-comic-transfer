#!/usr/bin/env node
// 运行 sidecar 测试（跨平台调用虚拟环境里的 Python）。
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
  throw new Error(`找不到 sidecar 虚拟环境：${venv}`);
}

const result = spawnSync(
  findPython(),
  ['-m', 'pytest', 'tests', '-q', ...process.argv.slice(2)],
  { cwd: sidecar, stdio: 'inherit', env: process.env },
);
if (result.error) throw result.error;
process.exit(result.status ?? 1);
