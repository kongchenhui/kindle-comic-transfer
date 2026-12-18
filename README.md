# Kindle 漫画传输

漫画特调的 Kindle 传输工具。按设备分辨率适配每一页，自动裁白边、去页码、居中排版，转换完直接传到 Kindle。

## 核心能力

**分辨率适配** — 内置 10 种机型的原生分辨率，内容等比缩放后精确居中：

| 机型 | 分辨率 | 接口 |
|---|---|---|
| Paperwhite 6 (2026) / Colorsoft | 1272×1696 | MTP |
| Paperwhite 5 / Signature | 1236×1648 | USB 存储 |
| Scribe 1/2 | 1860×2480 | MTP |
| Scribe 3 / Scribe Colorsoft | 1986×2648 | MTP |
| Voyage / Paperwhite 3/4 | 1072×1448 | USB 存储 |
| Oasis 2/3 | 1264×1680 | USB 存储 |
| Kindle 11 (2026) | 1072×1448 | MTP |
| 入门款 Kindle 8/10 | 600×800 | USB 存储 |

也支持自定义分辨率。

**版面与居中** — 四种适配方式：

- `auto`：内容宽高比与设备相差不到 1.5% 时裁切铺满，否则等比居中（默认）
- `contain`：等比缩放，四周填背景色，精确居中
- `fill`：铺满画布，超出部分居中裁掉
- `stretch`：拉伸到画布（会变形）

默认开启放大——扫描件裁掉白边后往往比屏幕小，不放大只占一半。

**漫画特调**

- 自动裁掉扫描白边、去除页码（页码只在画面下方的留白里才裁，画面内的数字不动）
- 跨页检测：拆成两页（日漫从右到左）、旋转 90° 或不处理
- 画质：灰阶化、对比度、黑位修正、伽马、灰阶量化、锐化
- 虚拟面板（KFX）：逐格放大阅读

**三种输出** — KFX / AZW3 / PDF，且**输出格式都能当输入**重新转换。

**传输** — USB 直连自动拷贝。2024 年前的机型直接挂载成卷；MTP 机型（2024+ 与 Scribe）使用随应用分发的传输组件：macOS / Linux 走 libmtp 封装，Windows 走系统 WPD（不需要安装 USB 驱动）。

**原始数据直传** — 「设备书籍」页右侧常驻「传输原始数据」面板，可直接选择或拖入已经转换好的漫画、小说（KFX / AZW3 / PDF / EPUB / MOBI 等任意文件），只把原文件复制到 Kindle 的 `documents/`，不重新转换；支持批量、进度显示和失败提示。

**跨平台** — 提供 Windows x64、macOS（Apple Silicon）、Linux x64 安装包。运行时自带 Python、7-Zip 与 MTP 组件，终端用户不需要安装 Python、Homebrew、libmtp、p7zip、unrar 等额外软件。

**批量队列** — 多本排队转换，支持断点续传（中断后重新开始会跳过已完成的页）。

**设备内书籍管理** — 顶栏切到「设备书籍」工作区，可查看当前 Kindle `documents/` 下的书，按名称/位置搜索、按格式筛选和排序，并在确认后批量删除。挂载卷和 MTP 机型都支持；删除只移除选择的书籍文件，不动 Kindle 生成的阅读进度与索引文件。设备写入与传输共用互斥控制，传输期间不会并发打开设备。

**独立设置窗口与配置重置** — 语言、主题等全局设置放在独立窗口，修改后立即同步到所有窗口。转换目标、格式、排版、裁切和画质可在「转换调整」里一键恢复默认值；主题、语言、输出目录、自动传输、当前文件和队列不受影响。

## 为什么需要它

2024 年 3 月起，Kindle 固件 5.19.2 对侧载漫画做了改动：MOBI/AZW3 出现白边、空白页、加载极慢，KFX 不受影响。所以：

- **新机型（2024+ / Scribe）用 KFX** — 全屏无白边，支持虚拟面板
- **老机型用 AZW3** — 兼容性好
- **需要走 Send to Kindle 邮箱时用 PDF** — 只有 PDF 能保住固定版式

## 依赖

**终端用户不需要安装额外软件。** 安装包内自带：

- Electron、React 界面
- Python 运行时、Pillow、PyMuPDF、py7zr、numpy
- 官方 7-Zip 26.06 控制台程序（读取 CB7/7z、CBR/RAR；CB7 还内置 py7zr）
- MTP 传输助手 `kindlemtp`：macOS/Linux 版附带 libmtp、libusb 等运行库；Windows 版直接使用系统 WPD
- Linux 的 USB 权限规则

不需要 Calibre、Kindle Previewer 或亚马逊官方 USB File Manager。

| 平台 | 安装包 | 说明 |
|---|---|---|
| Windows 10/11 x64 | NSIS 安装包 | 传输走系统 WPD；安装包未签名，SmartScreen 会提示未知发布者 |
| macOS 13+（Ventura，Apple Silicon） | DMG | ad-hoc 签名，首次打开需右键「打开」或移除隔离属性；正式分发需要 Apple Developer ID 签名与公证。不提供 Intel（x64）安装包 |
| Linux x64 | AppImage / deb | MTP 首次使用需要安装随包 udev 规则（见下）；AppImage 需要系统有 libfuse2，没有的话用 deb；桌面环境需自带 GTK、NSS 等 Electron 运行库 |

Linux 上第一次向 MTP 机型传输前执行一次（传输失败时应用也会给出规则文件路径）：

```bash
sudo cp "<应用资源目录>/sidecar/udev/69-kindle-comic-transfer.rules" /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

安装后在 `resources/sidecar/udev/` 或解包出的 `sidecar/udev/` 里可以找到该文件。规则默认只把设备授权给当前登录用户（uaccess）；没有 systemd-logind 的发行版如果仍提示权限不足，可按规则文件里的注释启用 0666 后备行，再重新插拔。

## 开发

这一节是开发环境搭建。打包与运行成品的用户只需要下载安装包。

```bash
npm install

# sidecar（Python 3.12）
python -m venv sidecar/.venv
source sidecar/.venv/bin/activate          # Windows: sidecar\.venv\Scripts\activate
pip install -r sidecar/requirements-dev.txt
```

各平台还需要构建期工具（只用于编译 MTP 助手或打包，不会被终端用户使用）：

| 平台 | 构建期依赖 |
|---|---|
| macOS | Xcode Command Line Tools；`brew install libmtp` |
| Linux | `build-essential pkg-config libmtp-dev libusb-1.0-0-dev patchelf xz-utils`；打包 deb 还需要 `fakeroot` |
| Windows | Visual Studio Build Tools（MSVC + Windows SDK，用于编译 WPD 助手）；Python 与 Node |

`npm start` / `npm run pack` / `npm run dist` 会自动：

1. `build:helper` — 编译 MTP 助手并收集需要的运行库到 `sidecar/bin/`
2. `build:7zip` — 下载官方 7-Zip 26.06 并放进 `sidecar/bin/`（首次需要网络，缓存在 `sidecar/.cache/`）
3. `build` — 类型检查并构建渲染层
4. `build:sidecar` — 用 PyInstaller 打成单文件可执行程序

如果本机已经没有 libmtp 开发依赖，但 `sidecar/bin/` 里已有之前构建好的助手（且源码没有变），`build:helper` 会直接复用它，`npm start` / 打包仍能运行；需要强制重新编译时用 `FORCE=1 npm run build:helper`。换机器或清空 `sidecar/bin/` 后重新编译，仍需上表里的构建期依赖。

## 运行

```bash
npm start          # 生产构建并启动
npm run dev        # 开发模式：Vite + Electron，渲染层支持热更新
```

`npm run dev` 会启动 Vite 开发服务器并让 Electron 加载它：React/CSS 改动由 HMR 直接应用，不丢当前界面状态；`electron/` 下的主进程和 preload 改动会自动重启 Electron。`npm run dev:web` 只启动 Vite 开发服务器。主进程热重启在 macOS/Linux 上会让 sidecar 正常退出；Windows 下通过终止子进程实现。

注意：如果环境里设了 `ELECTRON_RUN_AS_NODE=1`，需要先清掉（`npm run dev` 会自动清掉传给 Electron 的环境）：

```bash
env -u ELECTRON_RUN_AS_NODE npx electron .
```

## 打包

```bash
npm run dist       # 当前平台：macOS → DMG；Windows → NSIS；Linux → AppImage/deb
npm run pack       # 当前平台只产出目录，便于调试
npm run dist -- --arm64   # macOS 指定架构（CI 发布只构建 arm64）
```

打包必须在目标平台上运行：sidecar 是各平台的 PyInstaller 可执行文件，MTP 助手分别编译，不能互相交叉产出。`.github/workflows/release.yml` 用矩阵构建全部三个平台产物：

- macOS arm64（`macos-latest`）
- Windows x64（`windows-latest`）
- Linux x64（`ubuntu-22.04`，为了兼容更老的 glibc）

产物在 `release/`。`.github/workflows/pr.yml` 会在 Linux / macOS / Windows 上跑 sidecar 测试，并实际执行 7-Zip 下载、MTP 助手编译与 PyInstaller 打包；只改文档、渲染层等不涉及 sidecar 的代码时，三个平台的 sidecar 任务会统一跳过。打包链路可以不等 tag：在 Actions 里手动运行 Release 工作流只会构建并上传 artifact，不会创建 Release。

打包脚本固定使用 `electron-builder --publish never`，即使检出的是 tag 也不会触发 electron-builder 的隐式 GitHub 发布；各平台 job 只上传 artifact，最后由单独的 release job 统一创建 Release。流水线会缓存 Electron / electron-builder 下载、pip 依赖和自带的 7-Zip 压缩包，避免每次构建都重新下载。

打包使用 `compression: normal`，并只产出各平台的主要安装包（DMG、NSIS、AppImage、deb），不再生成 zip / tar.gz 副本，以缩短 Release 构建时间。

### 关于签名

`scripts/after-pack.cjs` 是 electron-builder 的 `afterPack` 钩子，在生成 DMG/ZIP 之前做 **ad-hoc 签名**。原因是 electron-builder 在没有 Apple 开发者证书时会跳过签名，而 Electron 预编译二进制自带的 linker-signed 签名在加入 sidecar 与 app.asar 之后失效，macOS 会拒绝启动。签名顺序必须是 sidecar → framework → helper → 主程序 → app，顺序错了 helper 加载 framework 时会报 `different Team IDs`。

**分发给他人需要 Apple Developer ID 签名加公证**，否则对方会被 Gatekeeper 拦下。有证书时把 `package.json` 里 `build.mac.identity` 设为证书名即可让 electron-builder 自己签名，并移除或调整该钩子。Windows 安装包未签名，SmartScreen 会提示；Linux 安装包不做签名。

## 测试

```bash
npm run test:sidecar       # 跨平台调用 sidecar/.venv 里的 pytest
# Windows 等价于：cd sidecar && .venv\Scripts\python.exe -m pytest tests -q
```

## 使用

1. 把漫画拖进左边的拖放区（CBZ / CBR / CB7 / PDF / EPUB / AZW3 / MOBI / KFX / 图片文件夹）
2. 选机型和输出格式
3. 中间区域实时预览适配后的效果，右侧调版面、裁切、跨页、画质
4. 点「开始转换」，完成后自动传到 Kindle
5. 顶栏「设备书籍」右侧可直接把已经转换好的漫画或小说传到 Kindle，左侧查看设备上的书并批量删除；「设置」打开独立窗口修改语言与主题
6. 右侧「转换调整」的「恢复默认」可将本次转换参数恢复为应用默认值

## 结构

```
sidecar/kindletool/
  devices.py    设备分辨率预设
  layout.py     版面几何：居中、缩放、裁切铺满（纯计算，不碰图像）
  crop.py       裁白边、去页码
  library.py    设备书籍扫描、快照与删除校验
  imaging.py    图像流水线
  pipeline.py   转换管线 + 断点续传
  ion.py        Amazon Ion 二进制编解码
  kfx.py        KFX 写入与解析
  mobi.py       MOBI/AZW3 容器解析
  writers/      PDF、AZW3 写入器
  readers/      各种输入格式
  tooling.py    查找自带 7-Zip / MTP 助手
electron/       主进程与 IPC
src/
  index.html                  Vite 入口页（仅挂载 #root）
  renderer/                   渲染层（React + TypeScript）
    main.tsx                  React 启动与 Provider 组合
    App.tsx                   三栏布局与文档元数据同步
    components/               展示组件（按区域分组）
      layout/                 TopBar、ActionBar
      source/                 拖放区、文件列表、漫画源面板
      device/ output/         设备与输出面板
      preview/                预览区
      settings/               转换调整、版面、裁切、跨页、画质、阅读增强
      device-library/          设备书籍表格与删除确认
      raw-transfer/            原始数据直传拖放区、文件列表与传输进度
      settings-window/        独立设置窗口界面
      queue/                  队列项渲染
      common/                 图标、Panel、字段控件、Toast、确认框与页签
    features/workspace/       业务状态编排（预览缓存、队列事件、转换设置持久化）
    features/device-library/ 设备书籍快照、删除和跨页面状态
    features/raw-transfer/   原始数据直传列表、进度事件与设备变更通知
    services/                 任务/设置转换、window.kindle 语义封装
    api/                      preload 安全桥入口
    hooks/                    可复用的 React hooks
    i18n/                     i18next 配置与 zh-CN/en 资源
    theme/                    主题元数据与 ThemeProvider
    styles/                   全局 Less（令牌/主题变量/reset）与共享控件 ui.less
    types/                    IPC 与表单类型契约
    utils/                    格式化、类型守卫等纯函数
scripts/        build-helper.mjs（编译 MTP 助手）、build-7zip.mjs（下载 7-Zip）、
                build-sidecar.mjs（PyInstaller）、test-sidecar.mjs、after-pack.cjs（macOS 签名）
.github/        PR 与跨平台 Release 流水线
sidecar/
  main.py       JSON 行协议入口、设备检测与 MTP 传输
  tools/        kindlemtp.c（libmtp 封装）、kindlemtp_win.cpp（WPD 实现）
  udev/         Linux USB 权限规则
  bin/          构建产物：kindlemtp、7-Zip、依赖库（不入库）
build/          图标与 entitlements
```

## 渲染层开发

界面使用 React 19 + TypeScript + Vite。样式采用 **Less + CSS Modules**：

- **全局样式直接使用 Less**：`styles/index.less` 引入设计令牌、暗/亮主题变量、reset，
  以及共享控件样式 `styles/ui.less`（`.btn`、`.input`、`.panel`、`.field`、`.switch` 等
  全局类名）。
- **组件/区域私有样式使用 CSS Modules**：放在组件旁的 `*.module.less`，通过
  `import styles from './X.module.less'` 消费哈希类名，避免样式串扰。
- 交互控件保留原有 `id`（如 `#deviceSelect`、`#btnStart`），便于调试和自动化测试定位。
- 控件尺寸令牌在 `styles/tokens.less`：`--control-height-xs/sm/md`（24 / 28 / 34px）分别用于
  图标按钮、紧凑工具条、默认表单与顶栏；配套的 `--control-font-*`、`--control-padding-x-*`
  与高度一起选取，同一行的控件必须使用同一档尺寸。对应类为 `.btn` / `.btn-sm`、
  `.input`、`.switch` / `.switch-sm`、`.seg`、`.tab`。

```bash
npm run typecheck   # tsc --noEmit
npm run build       # 类型检查 + 生产构建
npm run dev         # Vite + Electron 开发模式（渲染层 HMR）
npm run dev:web     # 仅启动渲染层 Vite 开发服务器
```

### 国际化

- 框架：`react-i18next` + `i18next`，语言资源在 `src/renderer/i18n/locales/zh-CN.ts`、`en.ts`。
- 默认语言与回退语言均为 `zh-CN`；`en` 缺少的键会回退到中文。设置里非法的 `language`
  值也会回退到 `zh-CN`。
- 组件只写 `t('key')`；带插值用 `t('key', { count })`。Toast 与设备状态保存的是
  `key + 参数` 而非翻译后的字符串，因此切换语言时已显示的内容也会跟着切换。
- 新增文案：同时在两个资源文件加同一个键（`en` 受 `typeof zhCN` 约束，缺键无法通过
  类型检查）。后端的错误文本、设备名与 sidecar 的裁切原因属于运行时数据，不在此翻译；
  sidecar 固定的中文裁切原因在 `utils/preview.ts` 中做句式映射。

### 主题

- 主题偏好有 `dark`（默认）、`light`、`system`（跟随系统）；元数据在 `src/renderer/theme/themes.ts`，
  颜色变量集中在 `src/renderer/styles/themes/dark.less` 与 `light.less`。
- `ThemeProvider` 会把 `system` 按 `prefers-color-scheme` 解析成暗/亮，并监听系统主题变化；
  解析结果写到 `<html data-theme="dark|light">`，组件样式只引用 CSS 变量（`--color-*`）。
  新增颜色时必须在两套主题里同时定义。
- 启动时不闪烁：主进程创建窗口前同步读取 `settings.json` 的主题偏好，把解析后的
  `dark|light` 通过 `additionalArguments` 交给 preload；`src/index.html` 的内联脚本在首帧前
  写入 `<html data-theme>`，窗口 `backgroundColor` 也取同一主题的 `--color-background`。
- Windows/Linux 隐藏原生标题栏，顶栏自绘并作为拖拽区域；窗口控制按钮通过 `titleBarOverlay` 叠在顶栏内并避开安全区，`electron/main.js` 的 `applyWindowTheme` 会在启动、切换主题和跟随系统变化时同步窗口底色与 overlay 颜色/前景色。Windows/Linux 菜单栏已移除（macOS 保留最小的应用/编辑/窗口菜单以维持快捷键）。
- 主窗口与设置窗口的位置、大小和显示状态使用 Electron 45 内置的
  `windowStatePersistence` 记忆（窗口 `name` 分别为 `kindle-main` / `kindle-settings`），
  保存在应用数据目录的 `Local State` 中，重启后自动恢复；几何越出屏幕时由 Electron
  夹回可见区域。设置窗口只恢复位置和大小，不恢复最大化状态。
- 语言和主题与原有设置一起保存在 `settings.json`（`language`、`theme` 字段），
  `electron/main.js` 的 `DEFAULT_SETTINGS` 白名单已扩展；旧配置文件缺少这两个字段时
  自动使用默认值。
- 全局设置由独立设置窗口写入（`language`、`theme`），主窗口只写转换字段；两个入口分别用
  `electron/preload.js` 与最小权限的 `electron/settings-preload.js`，主进程按来源窗口校验
  可写字段，写入成功后通过 `global-settings-changed` 广播。设置窗口的主题/语言变化不会
  覆盖主窗口正在编辑的转换参数。
- 设备书籍命令为 `list_device_books` / `delete_device_books`。前端只拿到不透明 ID 和相对
  位置，路径解析、设备身份核对和一次性批量删除都在 sidecar 与 MTP 助手里完成。

## 验证情况

**已验证**（macOS arm64，以及真机 Kindle Paperwhite，固件 5.20.1）

- 显示：KFX 正常渲染；AZW3 在该固件上是白屏（5.19.2+ 侧载漫画的已知问题，见「为什么需要它」）
- MTP 传输（macOS，libmtp 路径）：文件正确落到 `documents/`，传输完成后设备保持连接；从设备删除文件也正常
- 版面：所有设备 × 多种源图尺寸，内容都精确居中，不超出画布
- KFX：容器结构、实体表、符号表与官方工具链产物一致；写入 → 解析往返，图片字节与顺序不变
- AZW3：按 KF8 读取器的逻辑重建文本，SKEL/CHNK 索引自洽，图片引用指向正确的记录；固定版式 EXTH 字段齐全
- 管线：三种输出 × 六类设备；断点续传、取消、参数变更后重跑
- 打包（macOS arm64）：`npm run pack` / `npm run dist` 产出签名后的 .app 与 DMG；DMG 里的 .app 通过 `codesign --verify --deep --strict`；包内 sidecar 在模拟 Finder 的短 PATH 下能找到自带 7-Zip 与 MTP 助手
- 自带 7-Zip 可读取 RAR 与 7z 压缩包
- 依赖清理：卸载本机 Homebrew 的 libmtp、p7zip、libusb 后，打包后的 .app 仍能握手并用自带 7-Zip 读取 RAR；开发构建在缺少 libmtp 开发依赖时会复用已构建的 `kindlemtp`
- 14344 项自动化测试全部通过

**未验证**

- Windows：WPD 助手的编译与真机 MTP 传输（CI 会编译；本机没有 Windows 环境，尚未实机验证）
- Linux：构建、AppImage/deb 产物与真机 MTP 传输；udev 规则对非 systemd 发行版的权限情况
- 虚拟面板在设备上的实际行为
- 设备书籍管理在真机挂载卷和 MTP 上的列出、批量删除与传输互斥（已有模拟设备和协议测试，尚无真机记录）
- 在别人机器上安装。ad-hoc 签名只对本机有效
- 其他机型与固件版本（尤其是老款 USB 存储机型）

## 说明

- 第三方（上游）尚未修复的问题记录见 [BUGS.md](BUGS.md)
- KFX 写入器是自研实现，遵循 Amazon Ion 公开规范与 KFX 容器的格式事实，不依赖 Kindle Previewer 或 Calibre
- AZW3 写入器是自研实现，不依赖已停更的 kindlegen（Intel 二进制，arm64 Mac 上需要 Rosetta）
- MTP 传输用自带的 `kindlemtp`：macOS/Linux 版源码在 `sidecar/tools/kindlemtp.c`，由 `scripts/build-helper.mjs` 编译，并把 libmtp/libusb 运行库一起放进 `sidecar/bin/`；Windows 版源码在 `sidecar/tools/kindlemtp_win.cpp`，调用系统 WPD。libmtp 1.1.23 把 VID 1949 / PID 9981 的 Kindle 当作 Android 设备，套上 `FORCE_RESET_ON_CLOSE`——每次工具退出都会复位 USB，Kindle 因此退出连接页面；macOS/Linux 助手在打开设备前清掉这个标志（上游 libmtp PR #473 尚未合并）。Windows 的 WPD 路径不受此问题影响
- 7-Zip 为官方 LGPL 构建（`sidecar/bin/7zip-license.txt`）；Linux 上随包的 libmtp/libusb/libgcrypt 等库的版权文件在 `resources/sidecar/licenses/` 中
- 文本记录不压缩：XHTML 每页只有几百字节，图片才占体积
