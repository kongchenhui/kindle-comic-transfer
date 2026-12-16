#!/usr/bin/env node
// 下载官方 7-Zip 控制台程序并放进 sidecar/bin/，让 CB7/CBR 读取不依赖系统安装。
// 版本固定，可用 SEVEN_ZIP_VERSION 覆盖。
import { spawnSync } from 'node:child_process';
import {
  chmodSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const sidecar = path.join(root, 'sidecar');
const binDir = path.join(sidecar, 'bin');
const cacheRoot = path.join(sidecar, '.cache', '7zip');
const VERSION = process.env.SEVEN_ZIP_VERSION || '26.06';
const compact = VERSION.replace(/\./g, '');
const platform = process.platform;
const arch = process.arch;

const markerFile = path.join(binDir, '.7zip-version');
const marker = `${VERSION} ${platform} ${arch}`;

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: 'inherit', ...options });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(`${command} 退出码 ${result.status}`);
  }
}

function findFile(dir, names) {
  const wanted = new Set(names.map((n) => n.toLowerCase()));
  const stack = [dir];
  while (stack.length > 0) {
    const current = stack.pop();
    for (const entry of readdirSync(current)) {
      const full = path.join(current, entry);
      const stat = statSync(full);
      if (stat.isDirectory()) stack.push(full);
      else if (wanted.has(entry.toLowerCase())) return full;
    }
  }
  return null;
}

async function download(url, dest) {
  console.log(`下载 ${url}`);
  const response = await fetch(url, { redirect: 'follow' });
  if (!response.ok) throw new Error(`下载失败: HTTP ${response.status} ${url}`);
  writeFileSync(dest, Buffer.from(await response.arrayBuffer()));
}

function archiveUrl(name) {
  return `https://github.com/ip7z/7zip/releases/download/${VERSION}/${name}`;
}

const platformKey = `${platform}-${arch}`;

// 同一版本、平台、架构已经放好就直接跳过；FORCE=1 可强制重新处理。
const installedFiles = platform === 'win32' ? ['7z.exe', '7z.dll'] : ['7zz'];
if (
  process.env.FORCE !== '1' &&
  existsSync(markerFile) &&
  readFileSync(markerFile, 'utf-8').trim() === marker &&
  installedFiles.every((name) => existsSync(path.join(binDir, name)))
) {
  console.log(`7-Zip ${VERSION} 已就位（${platform}-${arch}）`);
  process.exit(0);
}

if (platform === 'win32') {
  if (arch !== 'x64') throw new Error(`Windows 7-Zip 目前只配置 x64，当前 ${arch}`);
  const msiName = `7z${compact}-x64.msi`;
  const cacheDir = path.join(cacheRoot, VERSION, platformKey);
  const msiPath = path.join(cacheDir, msiName);
  mkdirSync(cacheDir, { recursive: true });

  const extracted = path.join(cacheDir, 'extracted');
  let exe = existsSync(extracted) ? findFile(extracted, ['7z.exe', '_7z.exe']) : null;
  let dll = existsSync(extracted) ? findFile(extracted, ['7z.dll', '_7z.dll']) : null;
  if (!exe || !dll) {
    if (!existsSync(msiPath)) await download(archiveUrl(msiName), msiPath);
    rmSync(extracted, { recursive: true, force: true });
    mkdirSync(extracted, { recursive: true });
    // 管理安装不需要管理员权限，只把 MSI 内容解到临时目录
    run('msiexec', ['/a', path.resolve(msiPath), '/qn', `TARGETDIR=${path.resolve(extracted)}`]);
    exe = findFile(extracted, ['7z.exe', '_7z.exe']);
    dll = findFile(extracted, ['7z.dll', '_7z.dll']);
  }
  if (!exe) throw new Error('MSI 里找不到 7z.exe');
  if (!dll) throw new Error('MSI 里找不到 7z.dll');
  const license = findFile(extracted, ['License.txt']);

  mkdirSync(binDir, { recursive: true });
  copyFileSync(exe, path.join(binDir, '7z.exe'));
  copyFileSync(dll, path.join(binDir, '7z.dll'));
  if (license) copyFileSync(license, path.join(binDir, '7zip-license.txt'));
} else {
  let archiveName;
  if (platform === 'darwin') {
    if (arch === 'arm64') archiveName = `7z${compact}-mac.tar.xz`;
    else if (arch === 'x64') archiveName = `7z${compact}-mac-x64.tar.xz`;
    else throw new Error(`不支持的 macOS 架构: ${arch}`);
  } else if (platform === 'linux') {
    if (arch === 'x64') archiveName = `7z${compact}-linux-x64.tar.xz`;
    else if (arch === 'arm64') archiveName = `7z${compact}-linux-arm64.tar.xz`;
    else throw new Error(`不支持的 Linux 架构: ${arch}`);
  } else {
    throw new Error(`不支持的平台: ${platform}`);
  }

  const cacheDir = path.join(cacheRoot, VERSION, platformKey);
  const archivePath = path.join(cacheDir, archiveName);
  const extracted = path.join(cacheDir, 'extracted');
  mkdirSync(cacheDir, { recursive: true });
  const expected = path.join(extracted, '7zz');
  if (!existsSync(expected)) {
    if (!existsSync(archivePath)) await download(archiveUrl(archiveName), archivePath);
    rmSync(extracted, { recursive: true, force: true });
    mkdirSync(extracted, { recursive: true });
    run('tar', ['-xJf', archivePath, '-C', extracted]);
  }

  // Linux 用静态链接的 7zzs（不挑 glibc 版本），统一命名为 7zz；
  // macOS 的 7zz 本身已按架构编译。
  const sourceName = platform === 'linux' ? '7zzs' : '7zz';
  const source = path.join(extracted, sourceName);
  if (!existsSync(source)) throw new Error(`解压后找不到 ${sourceName}`);
  mkdirSync(binDir, { recursive: true });
  const target = path.join(binDir, '7zz');
  copyFileSync(source, target);
  chmodSync(target, 0o755);
  const license = path.join(extracted, 'License.txt');
  if (existsSync(license)) copyFileSync(license, path.join(binDir, '7zip-license.txt'));

  if (platform === 'darwin') {
    // 重新 ad-hoc 签名，保证 arm64 上可以直接运行
    run('codesign', ['--force', '--sign', '-', '--timestamp=none', target]);
  }
}

mkdirSync(binDir, { recursive: true });
if (existsSync(markerFile) && readFileSync(markerFile, 'utf-8').trim() === marker) {
  console.log(`7-Zip ${VERSION} 已就位（${platform}-${arch}）`);
} else {
  writeFileSync(markerFile, marker + '\n');
  console.log(`7-Zip ${VERSION} 已放进 ${binDir}`);
}
