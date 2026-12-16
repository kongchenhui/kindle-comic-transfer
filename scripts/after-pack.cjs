// electron-builder afterPack 钩子：macOS 上做 ad-hoc 签名。
//
// 必须在 afterPack（打包前、生成 DMG/ZIP 之前）完成，保证产物里的 .app 已签名。
// electron-builder 在缺少 Apple 证书时会跳过签名，而 Electron 预编译二进制自带
// 的 linker-signed 签名在加入 sidecar 与 app.asar 之后失效，macOS 会拒绝启动。
//
// 签名顺序必须是 sidecar 里的可执行文件/动态库 → Frameworks → 主程序 → app，
// 否则 helper 加载 framework 时会报 different Team IDs。
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const FAT_MAGICS = new Set([0xcafebabe, 0xbebafeca, 0xcafebabf, 0xbfbafeca]);
const THIN_MAGICS = new Set([0xfeedface, 0xcefaedfe, 0xfeedfacf, 0xcffaedfe]);

function isMachO(file) {
  let fd;
  try {
    const stat = fs.statSync(file);
    if (!stat.isFile() || stat.size < 4) return false;
    fd = fs.openSync(file, 'r');
    const buffer = Buffer.alloc(4);
    fs.readSync(fd, buffer, 0, 4, 0);
    const magic = buffer.readUInt32BE(0);
    return FAT_MAGICS.has(magic) || THIN_MAGICS.has(magic);
  } catch {
    return false;
  } finally {
    if (fd !== undefined) fs.closeSync(fd);
  }
}

function walkFiles(dir, result = []) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return result;
  }
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walkFiles(full, result);
    else if (entry.isFile()) result.push(full);
  }
  return result;
}

function sign(target) {
  execFileSync('codesign', ['--force', '--sign', '-', '--timestamp=none', target], {
    stdio: 'inherit',
  });
}

function signMachOIn(dir) {
  let count = 0;
  for (const file of walkFiles(dir)) {
    if (isMachO(file)) {
      sign(file);
      count += 1;
    }
  }
  return count;
}

function signTopLevelBundles(dir) {
  let entries;
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    if (/\.(framework|app)$/.test(entry.name)) {
      sign(path.join(dir, entry.name));
    }
  }
}

module.exports = async function afterPack(context) {
  if (context.electronPlatformName !== 'darwin') return;

  const appPath = path.join(
    context.appOutDir,
    `${context.packager.appInfo.productFilename}.app`,
  );
  if (!fs.existsSync(appPath)) {
    throw new Error(`找不到打包后的 app: ${appPath}`);
  }

  console.log(`ad-hoc 签名 ${appPath}`);

  // 1. 内层 sidecar 资源（kindletool、kindlemtp、7zz 及依赖库）
  const sidecarDir = path.join(appPath, 'Contents', 'Resources', 'sidecar');
  if (fs.existsSync(sidecarDir)) {
    console.log(`  sidecar（${signMachOIn(sidecarDir)} 个 Mach-O）`);
  }

  // 2. Frameworks：先散落的 Mach-O 文件，再每个 bundle
  const frameworks = path.join(appPath, 'Contents', 'Frameworks');
  signMachOIn(frameworks);
  signTopLevelBundles(frameworks);

  // 3. 主程序可执行文件
  const mainBinary = path.join(
    appPath,
    'Contents',
    'MacOS',
    context.packager.appInfo.productFilename,
  );
  if (fs.existsSync(mainBinary)) {
    console.log('  主程序');
    sign(mainBinary);
  }

  // 4. 最外层 app
  console.log('  app');
  sign(appPath);

  execFileSync('codesign', ['--verify', '--deep', '--strict', appPath], {
    stdio: 'inherit',
  });
  console.log('签名有效');
};
