#!/usr/bin/env node
// 构建 MTP 传输助手：
//   macOS / Linux：libmtp 封装（清掉 FORCE_RESET_ON_CLOSE），并把依赖库一起放进 sidecar/bin
//   Windows：WPD COM 实现（不依赖 libusb 驱动）
import { spawnSync } from 'node:child_process';
import {
  chmodSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  realpathSync,
  rmSync,
  statSync,
} from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const sidecar = path.join(root, 'sidecar');
const toolsDir = path.join(sidecar, 'tools');
const binDir = path.join(sidecar, 'bin');
mkdirSync(binDir, { recursive: true });

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: 'inherit', ...options });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(`${command} 退出码 ${result.status}`);
  }
}

function capture(command, args, options = {}) {
  const result = spawnSync(command, args, {
    encoding: 'utf-8',
    ...options,
  });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(
      `${command} 退出码 ${result.status}\n${result.stdout || ''}\n${result.stderr || ''}`,
    );
  }
  return result.stdout;
}

// ---------------------------------------------------------------------------
// macOS：动态链接 Homebrew libmtp，把 libmtp/libusb 复制进 bin 并改写加载路径
// ---------------------------------------------------------------------------

function machoDependencies(file) {
  const output = capture('otool', ['-L', file]);
  const deps = [];
  for (const line of output.split('\n').slice(1)) {
    const match = line.trim().match(/^(\S+) \(compatibility version/);
    if (match) deps.push(match[1]);
  }
  return deps;
}

function isSystemMacLibrary(dep) {
  return (
    dep.startsWith('/usr/lib/') ||
    dep.startsWith('/System/Library/') ||
    dep.startsWith('@loader_path/') ||
    dep.startsWith('@executable_path/')
  );
}

function macHelperUsable(target) {
  // 已构建好的助手必须是“源码没改过 + 自带的动态库都在”，否则不能拿来
  // 冒充最新产物（例如源码更新后却没有 libmtp 开发依赖）。
  const source = path.join(toolsDir, 'kindlemtp.c');
  if (!existsSync(target)) return false;
  try {
    if (statSync(target).mtimeMs < statSync(source).mtimeMs) return false;
    const seen = new Set();
    const bundledDepsComplete = (file) => {
      if (seen.has(file)) return true;
      seen.add(file);
      for (const dep of machoDependencies(file)) {
        let prefix = '';
        if (dep.startsWith('@loader_path/')) prefix = '@loader_path/';
        else if (dep.startsWith('@executable_path/')) prefix = '@executable_path/';
        else if (dep.startsWith('@rpath/')) return false;
        if (!prefix) continue; // 系统库
        const depPath = path.join(binDir, dep.slice(prefix.length));
        if (!existsSync(depPath)) return false;
        if (!bundledDepsComplete(depPath)) return false;
      }
      return true;
    };
    return bundledDepsComplete(target);
  } catch {
    return false;
  }
}

function buildMac() {
  if (!['arm64', 'x64'].includes(process.arch)) {
    throw new Error(`不支持的 macOS 架构: ${process.arch}`);
  }
  const prefixes = [];
  if (process.env.LIBMT_PREFIX) prefixes.push(process.env.LIBMT_PREFIX);
  const brew = spawnSync('brew', ['--prefix', 'libmtp'], { encoding: 'utf-8' });
  if (brew.status === 0) prefixes.push(brew.stdout.trim());
  if (process.env.BREW_PREFIX) prefixes.push(process.env.BREW_PREFIX);
  prefixes.push('/opt/homebrew', '/usr/local');

  const target = path.join(binDir, 'kindlemtp');
  const prefix = prefixes.find(
    (p) =>
      p &&
      existsSync(path.join(p, 'include', 'libmtp.h')) &&
      ['libmtp.dylib', 'libmtp.9.dylib'].some((name) =>
        existsSync(path.join(p, 'lib', name)),
      ),
  );
  if (!prefix) {
    if (process.env.FORCE !== '1' && macHelperUsable(target)) {
      console.log('未找到 libmtp 开发依赖，复用现有的 kindlemtp（FORCE=1 可强制重新编译）');
      return;
    }
    throw new Error('找不到 libmtp（需要开发构建依赖）: brew install libmtp');
  }

  run('cc', [
    '-O2',
    '-Wall',
    '-o',
    target,
    path.join(toolsDir, 'kindlemtp.c'),
    `-I${prefix}/include`,
    `-L${prefix}/lib`,
    '-lmtp',
  ]);
  chmodSync(target, 0o755);

  const copied = new Map(); // basename -> 原始路径
  function collect(file) {
    for (const dep of machoDependencies(file)) {
      if (isSystemMacLibrary(dep)) continue;
      if (dep.startsWith('@rpath/') || dep.startsWith('@loader_path/')) continue;
      if (!existsSync(dep)) {
        throw new Error(`依赖不存在: ${dep}`);
      }
      const base = path.basename(dep);
      if (copied.has(base)) continue;
      const destination = path.join(binDir, base);
      rmSync(destination, { force: true });
      copyFileSync(dep, destination);
      copied.set(base, dep);
      collect(destination);
    }
  }
  collect(target);

  // 改写加载路径：从 /opt/homebrew/... 改成同目录的 @loader_path/...
  for (const [base, original] of copied) {
    const file = path.join(binDir, base);
    for (const dep of machoDependencies(file)) {
      if (isSystemMacLibrary(dep)) continue;
      const depBase = path.basename(dep);
      if (copied.has(depBase) || depBase === base) {
        run('install_name_tool', ['-change', dep, `@loader_path/${depBase}`, file]);
      }
    }
    run('install_name_tool', ['-id', `@loader_path/${base}`, file]);
  }
  for (const dep of machoDependencies(target)) {
    if (isSystemMacLibrary(dep)) continue;
    const depBase = path.basename(dep);
    if (copied.has(depBase)) {
      run('install_name_tool', ['-change', dep, `@loader_path/${depBase}`, target]);
    }
  }

  // install_name_tool 会破坏签名，重新 ad-hoc 签名（arm64 必须）
  for (const base of [...copied.keys(), path.basename(target)]) {
    run('codesign', ['--force', '--sign', '-', '--timestamp=none', path.join(binDir, base)]);
  }
  console.log(`kindlemtp 已构建（macOS ${process.arch}，libs: ${copied.size}）`);
}

// ---------------------------------------------------------------------------
// Linux：动态链接系统 libmtp，把 libmtp/libusb/libgcrypt 等运行库复制到 bin
// ---------------------------------------------------------------------------

const LINUX_SYSTEM_LIB =
  /^(libc|libm|libdl|libpthread|librt|libresolv|libutil|libanl|libnsl|libnss_|libthread_db|libgcc_s|libstdc\+\+|ld-linux|libudev|libsystemd|libcap|libselinux|libpcre|libpcre2|libz|liblzma|libbz2|libzstd|liblz4|libtirpc)\./;

function linuxHelperUsable(target) {
  const source = path.join(toolsDir, 'kindlemtp.c');
  if (!existsSync(target)) return false;
  try {
    if (statSync(target).mtimeMs < statSync(source).mtimeMs) return false;
    const output = capture('ldd', [target]);
    if (output.includes('not found')) return false;
    for (const line of output.split('\n')) {
      const match = line.trim().match(/^(\S+)\s+=>\s+(\S+)\s+\(/);
      if (!match) continue;
      const [, name, resolved] = match;
      if (name.startsWith('linux-vdso') || LINUX_SYSTEM_LIB.test(name)) continue;
      if (path.dirname(path.resolve(resolved)) !== path.resolve(binDir)) return false;
    }
    return true;
  } catch {
    return false;
  }
}

function buildLinux() {
  if (process.arch !== 'x64') {
    throw new Error(`Linux 目前只配置 x64，当前 ${process.arch}`);
  }
  const target = path.join(binDir, 'kindlemtp');
  const hasLibmtpDev =
    spawnSync('pkg-config', ['--exists', 'libmtp'], { encoding: 'utf-8' }).status === 0;
  if (!hasLibmtpDev && process.env.FORCE !== '1' && linuxHelperUsable(target)) {
    console.log('未找到 libmtp 开发依赖，复用现有的 kindlemtp（FORCE=1 可强制重新编译）');
    return;
  }
  const args = ['-O2', '-Wall', '-o', target, path.join(toolsDir, 'kindlemtp.c')];
  const pc = spawnSync('pkg-config', ['--cflags', '--libs', 'libmtp'], { encoding: 'utf-8' });
  if (pc.status === 0 && pc.stdout.trim()) {
    args.push(...pc.stdout.trim().split(/\s+/));
  } else {
    args.push('-lmtp');
  }
  run('cc', args);
  chmodSync(target, 0o755);

  const copied = new Map(); // soname -> 真实路径
  function collect(file) {
    const output = capture('ldd', [file]);
    for (const line of output.split('\n')) {
      const match = line.trim().match(/^(\S+)\s+=>\s+(\S+)\s+\(/);
      if (!match) continue;
      const [, name, resolved] = match;
      if (name.startsWith('linux-vdso') || LINUX_SYSTEM_LIB.test(name)) continue;
      if (copied.has(name)) continue;
      if (!existsSync(resolved)) {
        throw new Error(`依赖不存在: ${name} => ${resolved}`);
      }
      const destination = path.join(binDir, name);
      rmSync(destination, { force: true });
      copyFileSync(realpathSync(resolved), destination);
      copied.set(name, resolved);
      collect(destination);
    }
  }
  // ldd 里出现但找不到的库会是 "name => not found"，要显式报错
  const direct = capture('ldd', [target]);
  if (direct.includes('not found')) {
    throw new Error(`存在找不到的依赖:\n${direct}`);
  }
  collect(target);

  if (copied.size > 0) {
    const patchelf = spawnSync('patchelf', ['--version'], { encoding: 'utf-8' });
    if (patchelf.status !== 0) {
      throw new Error('需要 patchelf 改写 RPATH：sudo apt-get install -y patchelf');
    }
  }
  for (const name of copied.keys()) {
    run('patchelf', ['--set-rpath', '$ORIGIN', path.join(binDir, name)]);
  }
  run('patchelf', ['--set-rpath', '$ORIGIN', target]);

  // 随包附带 LGPL 依赖的版权声明（找不到就跳过）
  const licenses = path.join(binDir, 'licenses');
  mkdirSync(licenses, { recursive: true });
  for (const pkg of [
    'libmtp9',
    'libmtp9t64',
    'libmtp-common',
    'libusb-1.0-0',
    'libgcrypt20',
    'libgpg-error0',
  ]) {
    const file = `/usr/share/doc/${pkg}/copyright`;
    if (existsSync(file)) {
      copyFileSync(file, path.join(licenses, `${pkg}.txt`));
    }
  }
  console.log(`kindlemtp 已构建（Linux x64，libs: ${copied.size}）`);
}

// ---------------------------------------------------------------------------
// Windows：用 MSVC 编译 WPD 助手
// ---------------------------------------------------------------------------

function quoteForCmd(arg) {
  // 交给 cmd.exe 的整条命令是 UTF-16 的；这里只需要给含空白/元字符的参数加引号。
  if (!/[\s&|<>^()]/.test(arg)) return arg;
  return `"${arg}"`;
}

function findMsvcVcvars() {
  const vswhere = path.join(
    process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)',
    'Microsoft Visual Studio',
    'Installer',
    'vswhere.exe',
  );
  if (!existsSync(vswhere)) {
    throw new Error(
      '找不到 vswhere.exe / MSVC 工具链。请安装 Visual Studio Build Tools（含 C++ 桌面开发）。',
    );
  }
  const output = capture(vswhere, [
    '-latest',
    '-products',
    '*',
    '-requires',
    'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
    '-property',
    'installationPath',
  ]);
  const installPath = output.trim().split(/\r?\n/)[0];
  const vcvars = path.join(installPath, 'VC', 'Auxiliary', 'Build', 'vcvars64.bat');
  if (!existsSync(vcvars)) {
    throw new Error(`找不到 vcvars64.bat: ${vcvars}`);
  }
  return vcvars;
}

function windowsHelperUsable(target) {
  const source = path.join(toolsDir, 'kindlemtp_win.cpp');
  if (!existsSync(target)) return false;
  try {
    return statSync(target).mtimeMs >= statSync(source).mtimeMs;
  } catch {
    return false;
  }
}

function buildWindows() {
  if (process.arch !== 'x64') {
    throw new Error(`Windows 目前只配置 x64，当前 ${process.arch}`);
  }
  const target = path.join(binDir, 'kindlemtp.exe');
  const workDir = path.join(sidecar, '.cache', 'helper-win');
  mkdirSync(workDir, { recursive: true });

  const clArgs = [
    '/nologo',
    '/O2',
    '/MT',
    '/EHsc',
    '/std:c++17',
    '/utf-8',
    '/DUNICODE',
    '/D_UNICODE',
    '/DWIN32_LEAN_AND_MEAN',
    '/DNOMINMAX',
    `/Fe:${target}`,
    path.join(toolsDir, 'kindlemtp_win.cpp'),
    'ole32.lib',
    'PortableDeviceGuids.lib',
  ];

  const clAvailable = spawnSync('where', ['cl'], { encoding: 'utf-8' }).status === 0;
  if (clAvailable) {
    run('cl', clArgs, { cwd: workDir });
  } else {
    let vcvars;
    try {
      vcvars = findMsvcVcvars();
    } catch (err) {
      if (process.env.FORCE !== '1' && windowsHelperUsable(target)) {
        console.log('未找到 MSVC 工具链，复用现有的 kindlemtp.exe（FORCE=1 可强制重新编译）');
        return;
      }
      throw err;
    }
    // 不写 .bat：批处理文件按 OEM 代码页解析，路径含中文时会乱码。
    // 直接通过 cmd.exe 的命令行传入（Windows 命令行是 UTF-16）。
    const command = `call ${quoteForCmd(vcvars)} && cl ${clArgs.map(quoteForCmd).join(' ')}`;
    run('cmd.exe', ['/d', '/s', '/c', `"${command}"`], {
      cwd: workDir,
      windowsVerbatimArguments: true,
    });
  }

  if (!existsSync(target)) {
    throw new Error(`编译结束但找不到 ${target}`);
  }
  console.log('kindlemtp 已构建（Windows x64，WPD）');
}

if (process.platform === 'darwin') buildMac();
else if (process.platform === 'linux') buildLinux();
else if (process.platform === 'win32') buildWindows();
else throw new Error(`不支持的平台: ${process.platform}`);
