# AGENTS.md

给在本仓库工作的 AI 编码代理的项目约定。用户级全局约定同样适用。

## 项目概览

Electron + React + TypeScript + Vite 的 Kindle 漫画传输桌面应用；Python sidecar 负责转换、设备检测、MTP 传输与设备书籍。主要功能包括漫画转换、设备书籍管理和原始数据直传。

## 常用命令

```bash
npm install
npm run dev            # Vite + Electron，渲染层热更新
npm run build          # 类型检查 + 生产构建
npm run typecheck      # tsc --noEmit
npm run test:sidecar   # sidecar pytest（需 sidecar/.venv）
npm run dist           # 当前平台打包，日常由 CI 出包
```

- 包管理使用 `npm`；sidecar 使用 Python 3.12。
- 修改 sidecar 后运行相关或全量 `pytest`；涉及渲染层时至少跑 `npm run build`。

## 开发约定

- **设备操作串行**：sidecar 的 `_device_lock` 统一保护传输、设备书籍读取与删除，不要绕过；传输期间不要并发打开设备。
- **原始数据直传**：进度事件通过 `transfer_id` 标识；主进程路由时不能把直传进度归到转换队列。
- **主题**：组件只引用 `--color-*` 语义变量；新增颜色必须同时更新 `styles/themes/dark.less` 与 `light.less`。修改窗口底色时同步 `electron/main.js` 的窗口/标题栏颜色常量。
- **i18n**：`src/renderer/i18n/locales/zh-CN.ts` 与 `en.ts` 的 key 必须一致，`en` 受 `zhCN` 类型约束。Toast/设备状态保存 key + 参数；后端错误与用户数据不翻译。
- **README**：`README.md`（中文）与 `README.en.md`（英文）只写用户说明，不写项目结构；维护者文档放在 `docs/development.md`。英文 README 使用英文界面截图。
- **调试与截图**：可用 `npm run dev -- --headless --remote-debugging-port=<port>` 在后台渲染截图；建议配合 `--user-data-dir=<dir>` 隔离状态。截图放入 `docs/screenshots/`。
