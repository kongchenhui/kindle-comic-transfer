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

**传输** — USB 直连自动拷贝。2024 年前的机型直接挂载成卷；MTP 机型（2024+ 与 Scribe）通过 libmtp 传输。

**批量队列** — 多本排队转换，支持断点续传（中断后重新开始会跳过已完成的页）。

## 为什么需要它

2024 年 3 月起，Kindle 固件 5.19.2 对侧载漫画做了改动：MOBI/AZW3 出现白边、空白页、加载极慢，KFX 不受影响。所以：

- **新机型（2024+ / Scribe）用 KFX** — 全屏无白边，支持虚拟面板
- **老机型用 AZW3** — 兼容性好
- **需要走 Send to Kindle 邮箱时用 PDF** — 只有 PDF 能保住固定版式

## 依赖

打包后的应用自带 Electron、Python 运行时、图像库（Pillow、PyMuPDF、py7zr、rarfile、numpy），以及 MTP 助手 `kindlemtp`。系统自带 `ioreg`（被动检测设备）和 `bsdtar`（压缩包后备）；CBZ/ZIP 用内置 `zipfile`。

需要另外安装的只有：

| 依赖 | 用在哪 | 安装 |
|---|---|---|
| **libmtp** | 向 MTP 机型（2024+ / Scribe）传输。`kindlemtp` 动态链接 `libmtp.9.dylib`；转换与设备检测不受影响 | `brew install libmtp` |
| p7zip / unrar（可选） | 读 `.cb7`/`.7z`、`.cbr`/`.rar` 压缩漫画。CB7 还有内置 py7zr；RAR 可退回系统 `bsdtar` | `brew install p7zip unrar` |

不需要 Calibre、Kindle Previewer 或亚马逊官方 USB File Manager。会挂载成磁盘的老款 USB 存储机型不需要 libmtp。

## 安装

```bash
# 依赖（开发时需要 system libmtp、p7zip；unrar 可选，bsdtar 系统自带）
brew install libmtp p7zip

# sidecar（Python 3.12）
uv venv --python 3.12 sidecar/.venv
source sidecar/.venv/bin/activate
uv pip install "pillow>=11" pymupdf py7zr rarfile pytest pyinstaller

# MTP 助手（需要 libmtp 头文件；npm start / pack / dist 会自动调用）
npm run build:helper

# 界面与打包工具
npm install
```

## 运行

```bash
npm start          # 构建界面并启动
```

注意：如果环境里设了 `ELECTRON_RUN_AS_NODE=1`，需要先清掉：

```bash
env -u ELECTRON_RUN_AS_NODE npx electron .
```

## 打包

```bash
npm run dist       # 构建界面 → 打包 sidecar → 生成 DMG/ZIP → 签名
npm run pack       # 同上，但只产出 .app（不压缩成 DMG，调试用）
```

产物在 `release/`：

- `Kindle 漫画传输-0.1.0-arm64.dmg` — 拖进 Applications 即可安装
- `Kindle 漫画传输-0.1.0-arm64-mac.zip` — 免安装，解压即用

### 关于签名

`scripts/sign-adhoc.sh` 做的是 **ad-hoc 签名**，只保证本机能运行。原因是
electron-builder 在没有 Apple 开发者证书时会跳过签名，而 Electron 预编译
二进制自带的 linker-signed 签名在加入 sidecar 与 app.asar 之后失效，
macOS 会拒绝启动。签名顺序必须是 sidecar → framework → helper → 主程序 → app，
顺序错了 helper 加载 framework 时会报 `different Team IDs`。

**分发给他人需要 Apple Developer ID 签名加公证**，否则对方会被 Gatekeeper 拦下。
有证书时把 `package.json` 里 `build.mac.identity` 设为证书名即可让
electron-builder 自己签名，不需要这个脚本。

### 自动化流水线

两条 GitHub Actions 流水线。流水线里的官方 actions 用最新大版本，Node 用当前
LTS，pip 依赖不锁小版本、每次取最新；Python 按 sidecar 要求固定 3.12：

- **PR**（`.github/workflows/pr.yml`）：PR 和 push 到 `main` 时，
  在 Ubuntu 上跑渲染层的类型检查与生产构建，在 macOS 上跑 sidecar 测试。
- **发布**（`.github/workflows/release.yml`）：推送 `v*` tag 时，先校验 tag
  与 `package.json` 的 `version` 一致，再在 macOS 上编译 MTP 助手、打包
  sidecar、生成 DMG/ZIP 并做 ad-hoc 签名，最后自动创建 GitHub Release；
  手动触发时只构建并上传产物，不创建 Release。

发布新版本：

1. 改 `package.json` 的 `version`；
2. 需要自定义说明时新增 `docs/release-notes/vX.Y.Z.md`（没有则用 GitHub 自动生成的说明）；
3. commit 后打 tag `vX.Y.Z` 并推送 tag，CI 自动创建 Release。

Release 统一由 tag 推送创建，不要在网页手动创建。

## 测试

```bash
cd sidecar && .venv/bin/python -m pytest tests -q
```

## 使用

1. 把漫画拖进左边的拖放区（CBZ / CBR / CB7 / PDF / EPUB / AZW3 / MOBI / KFX / 图片文件夹）
2. 选机型和输出格式
3. 中间区域实时预览适配后的效果，右侧调版面、裁切、跨页、画质
4. 点「开始转换」，完成后自动传到 Kindle

## 结构

```
sidecar/kindletool/
  devices.py    设备分辨率预设
  layout.py     版面几何：居中、缩放、裁切铺满（纯计算，不碰图像）
  crop.py       裁白边、去页码
  imaging.py    图像流水线
  pipeline.py   转换管线 + 断点续传
  ion.py        Amazon Ion 二进制编解码
  kfx.py        KFX 写入与解析
  mobi.py       MOBI/AZW3 容器解析
  writers/      PDF、AZW3 写入器
  readers/      各种输入格式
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
      settings/               版面、裁切、跨页、画质、阅读增强
      queue/                  队列项渲染
      preferences/            语言与主题切换
      common/                 图标、Panel、字段控件、Toast
    features/workspace/       业务状态编排（预览缓存、队列事件、设置持久化）
    services/                 任务/设置转换、window.kindle 语义封装
    api/                      preload 安全桥入口
    hooks/                    可复用的 React hooks
    i18n/                     i18next 配置与 zh-CN/en 资源
    theme/                    主题元数据与 ThemeProvider
    styles/                   全局 Less（令牌/主题变量/reset）与共享控件 ui.less
    types/                    IPC 与表单类型契约
    utils/                    格式化、类型守卫等纯函数
scripts/        ad-hoc 签名、build-kindlemtp.sh（编译 MTP 助手）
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
npm run dev         # 仅启动渲染层开发服务器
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
- 语言和主题与原有设置一起保存在 `settings.json`（`language`、`theme` 字段），
  `electron/main.js` 的 `DEFAULT_SETTINGS` 白名单已扩展；旧配置文件缺少这两个字段时
  自动使用默认值。

## 验证情况

**已验证**（真机：Kindle Paperwhite，固件 5.20.1）

- 显示：KFX 正常渲染；AZW3 在该固件上是白屏（5.19.2+ 侧载漫画的已知问题，见「为什么需要它」）
- MTP 传输：文件正确落到 `documents/`，传输完成后设备保持连接；从设备删除文件也正常
- 版面：所有设备 × 多种源图尺寸，内容都精确居中，不超出画布
- KFX：容器结构、实体表、符号表与官方工具链产物一致；写入 → 解析往返，图片字节与顺序不变
- AZW3：按 KF8 读取器的逻辑重建文本，SKEL/CHNK 索引自洽，图片引用指向正确的记录；固定版式 EXTH 字段齐全
- 管线：三种输出 × 六类设备；断点续传、取消、参数变更后重跑
- 打包：包内 sidecar 在模拟 Finder 的短 PATH 下握手、探测、三种格式转换全部正常；从 DMG 挂载启动也能跑起来
- 14312 项自动化测试全部通过

**未验证**

- 虚拟面板在设备上的实际行为
- 在别人机器上安装。ad-hoc 签名只对本机有效
- 其他机型与固件版本（尤其是老款 USB 存储机型）

## 说明

- 第三方（上游）尚未修复的问题记录见 [BUGS.md](BUGS.md)
- KFX 写入器是自研实现，遵循 Amazon Ion 公开规范与 KFX 容器的格式事实，不依赖 Kindle Previewer 或 Calibre
- AZW3 写入器是自研实现，不依赖已停更的 kindlegen（Intel 二进制，arm64 Mac 上需要 Rosetta）
- MTP 传输用自带的 `kindlemtp`（源码 `sidecar/tools/kindlemtp.c`，`scripts/build-kindlemtp.sh` 编译）。libmtp 1.1.23 把 VID 1949 / PID 9981 的 Kindle 当作 Android 设备，套了 `FORCE_RESET_ON_CLOSE`——每次工具退出都会复位 USB，Kindle 因此退出连接页面。helper 在打开设备前清掉这个标志（上游 libmtp PR #473 尚未合并）；它动态链接 Homebrew 的 libmtp
- 文本记录不压缩：XHTML 每页只有几百字节，图片才占体积
