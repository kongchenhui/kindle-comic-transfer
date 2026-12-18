// 渲染进程与 preload（window.kindle）之间的数据契约。
// 字段与 sidecar / electron 的实际 JSON 载荷一一对应，渲染层其他模块只依赖这些类型。

export type OutputFormat = 'kfx' | 'azw3' | 'pdf';
export type FitMode = 'auto' | 'contain' | 'fill' | 'stretch';
export type SpreadMode = 'split' | 'rotate' | 'none';
export type VirtualPanelsMode = 'off' | 'horizontal' | 'vertical';
export type PreviewView = 'split' | 'source' | 'result';
export type ThemeName = 'dark' | 'light' | 'system';
export type LanguageCode = 'zh-CN' | 'en';

export interface DevicePreset {
  key: string;
  name: string;
  width: number;
  height: number;
  color: boolean;
  mtp: boolean;
  ppi: number;
}

export type ProbeResult =
  | {
      ok: true;
      path: string;
      title: string;
      author: string;
      pages: number;
      right_to_left: boolean;
      warnings: string[];
    }
  | { ok: false; path: string; error: string };

export interface ConversionJob {
  input_path: string;
  output_path: string;
  output_format: OutputFormat;
  device: string;
  custom_width: number;
  custom_height: number;
  title: string;
  author: string;
  right_to_left: boolean;
  fit_mode: FitMode;
  upscale: boolean;
  margin_px: number;
  spread_mode: SpreadMode;
  crop_margins: boolean;
  crop_page_numbers: boolean;
  crop_power: number;
  grayscale: boolean;
  autocontrast: boolean;
  autolevel: boolean;
  gamma: number;
  jpeg_quality: number;
  virtual_panels: VirtualPanelsMode;
}

export interface LayoutResult {
  canvas: [number, number];
  content: [number, number];
  offset: [number, number];
  scale: number;
  mode: string;
  crop_box: [number, number, number, number] | null;
  upscaled: boolean;
  notes: string[];
}

export interface PreviewPageResult {
  width: number;
  height: number;
  format: string;
  size: number;
  layout: LayoutResult;
  crop: string;
  spread: boolean;
  part: number;
  parts_total: number;
  data_url: string;
}

export interface PreviewSource {
  name: string;
  index: number;
  size: [number, number];
  data_url: string;
}

export type PreviewResult =
  | { ok: true; source: PreviewSource; results: PreviewPageResult[] }
  | { ok: false; error?: string };

export interface MountedKindle {
  type: string;
  volume: string;
  documents: string;
  name: string;
}

export interface UsbKindle {
  name: string;
  vendor: string;
  vid: number;
  pid: number;
  serial: string;
}

export interface DetectResult {
  mounted: MountedKindle | null;
  usb: UsbKindle[];
  /** 兼容字段：与 usb 相同。 */
  mtp: UsbKindle[];
  any: boolean;
  libmtp_available: boolean;
}

export interface ScanResult {
  ok: boolean;
  files?: string[];
  count?: number;
  skipped_dirs?: number;
  error?: string;
}

export interface JobProgress {
  stage: string;
  pages_total: number;
  pages_done: number;
  pages_resumed: number;
  eta: number;
  message?: string;
  elapsed?: number;
}

export interface ConversionResult {
  ok: boolean;
  cancelled?: boolean;
  output?: string;
  pages?: number;
  resumed?: number;
  size?: number;
  meta?: unknown[];
  progress?: JobProgress;
}

export interface TransferCopiedFile {
  file: string;
  size: number;
}

export interface TransferResult {
  ok: boolean;
  method?: string;
  target?: string;
  copied?: TransferCopiedFile[];
  error?: string;
}

export interface DeviceBook {
  id: string;
  name: string;
  format: string;
  size: number;
  modified: number | null;
  location: string;
}

export interface DeviceBookDevice {
  kind: 'mounted' | 'mtp';
  name: string;
}

export type DeviceLibraryErrorCode =
  | 'device_not_connected'
  | 'device_busy'
  | 'helper_unavailable'
  | 'helper_outdated'
  | 'stale_snapshot'
  | 'device_changed'
  | 'invalid_request'
  | 'read_failed'
  | 'delete_failed';

export type DeviceLibraryResult =
  | {
      ok: true;
      snapshot: string;
      device: DeviceBookDevice;
      books: DeviceBook[];
      total: number;
      total_size: number;
      truncated: boolean;
      scanned_at: number;
    }
  | { ok: false; code: DeviceLibraryErrorCode | string; detail?: string };

export interface DeviceDeleteFailure {
  id: string;
  code: string;
  detail?: string;
}

export type DeviceDeleteResult =
  | {
      ok: true;
      deleted: string[];
      gone: string[];
      failed: DeviceDeleteFailure[];
    }
  | { ok: false; code: DeviceLibraryErrorCode | string; detail?: string };

export interface QueueAddItem {
  id: string;
  name: string;
  job: ConversionJob;
  transfer: boolean;
}

export interface QueueState {
  queued: { id: string; name: string }[];
  running: { id: string; name: string } | null;
}

export interface PickFilesOptions {
  folder?: boolean;
  title?: string;
}

export interface PickTransferFilesOptions {
  title?: string;
}

export type RejectedFileReason = 'not_found' | 'not_file' | 'stat_failed';

export interface InspectedFile {
  path: string;
  name: string;
  size: number;
}

export interface RejectedFile {
  path: string;
  name: string;
  reason: RejectedFileReason;
}

export interface InspectFilesResult {
  files: InspectedFile[];
  rejected: RejectedFile[];
}

export interface PickOutputDirOptions {
  title?: string;
}

export interface SettingsSaveResult {
  ok: boolean;
  error?: string;
}

export interface GlobalSettings {
  language: LanguageCode;
  theme: ThemeName;
}

export type GlobalSettingsPatch = Partial<GlobalSettings>;

export type GlobalSettingsSaveResult =
  | { ok: true; settings: GlobalSettings }
  | { ok: false; error?: string };

/** 持久化到 userData/settings.json 的字段（language/theme 由渲染层校验）。 */
export interface RendererSettings {
  device: string;
  customWidth: number;
  customHeight: number;
  format: OutputFormat;
  outputDir: string;
  rightToLeft: boolean;
  fitMode: FitMode;
  upscale: boolean;
  marginPx: number;
  spreadMode: SpreadMode;
  cropMargins: boolean;
  cropPageNumbers: boolean;
  cropPower: number;
  grayscale: boolean;
  autocontrast: boolean;
  autolevel: boolean;
  gamma: number;
  jpegQuality: number;
  virtualPanels: VirtualPanelsMode;
  autoTransfer: boolean;
  view: PreviewView;
  language: LanguageCode;
  theme: ThemeName;
}

/** settings.json 读出的原始内容：language/theme 可能来自旧版本或被手工改坏。 */
export interface StoredSettings
  extends Omit<RendererSettings, 'language' | 'theme'> {
  version: number;
  language: string;
  theme: string;
}

export interface SettingsLoadResult extends StoredSettings {
  configFile?: string;
}

/** 主窗口只负责转换和工作区字段；语言、主题由独立窗口独占写入。 */
export type ConversionSettings = Omit<RendererSettings, 'language' | 'theme'>;
export type SettingsPatch = Partial<ConversionSettings>;

export interface SidecarProgressEvent {
  event: 'progress';
  job: string;
  data: JobProgress;
}

export interface SidecarDoneEvent {
  event: 'done';
  job: string;
  data: ConversionResult;
}

export interface SidecarErrorEvent {
  event: 'error';
  job: string;
  data: { message: string; traceback?: string };
}

export interface TransferProgressData {
  file?: string;
  index?: number;
  total?: number;
  percent?: number;
  sent?: number;
  bytes?: number;
  /** 原始数据直传的请求 id；转换队列的自动传输没有这个字段。 */
  transfer_id?: string;
}

export interface SidecarTransferProgressEvent {
  event: 'transfer-progress';
  data: TransferProgressData;
}

export type SidecarEvent =
  | SidecarProgressEvent
  | SidecarDoneEvent
  | SidecarErrorEvent
  | SidecarTransferProgressEvent;

export interface SidecarCommandMap {
  devices: { args: undefined; result: { devices: DevicePreset[] } };
  detect_kindle: { args: undefined; result: DetectResult };
  probe: { args: { path: string }; result: ProbeResult };
  scan: { args: { path: string }; result: ScanResult };
  transfer: {
    args: {
      files: string[];
      destination?: string;
      /** 提供时，进度事件会带上 transfer_id，用于与队列自动传输区分。 */
      id?: string;
    };
    result: TransferResult;
  };
  list_device_books: { args: undefined; result: DeviceLibraryResult };
  delete_device_books: {
    args: { snapshot: string; ids: string[] };
    result: DeviceDeleteResult;
  };
  preview: {
    args: { job: ConversionJob; page: number };
    result: PreviewResult;
  };
}

export type SidecarCommand = keyof SidecarCommandMap;

export type SidecarCallArgs<C extends SidecarCommand> =
  SidecarCommandMap[C]['args'] extends undefined
    ? []
    : [args: SidecarCommandMap[C]['args']];

export interface KindleEventMap {
  'sidecar-event': SidecarEvent;
  'queue-item-start': { id: string };
  'queue-item-done': { id: string; ok: boolean; data?: ConversionResult };
  'queue-item-error': { id: string; message: string };
  'transfer-progress': { id: string } & TransferProgressData;
  'transfer-result': { id: string } & TransferResult;
  'sidecar-exit': { code: number };
  'sidecar-failed': { message: string };
  'global-settings-changed': GlobalSettings;
}

/** preload 暴露的安全桥；只增加可选参数，不移除或改名已有方法。 */
export interface KindleBridge {
  /** 主进程在创建窗口时同步下发的主题偏好。 */
  initialTheme: ThemeName;
  /** 主进程已按「跟随系统」解析后的初始主题。 */
  initialResolvedTheme: 'dark' | 'light';
  /** 运行平台：macOS 使用隐藏标题栏，其他平台保留原生标题栏。 */
  initialPlatform: 'darwin' | 'win32' | 'linux';
  call<C extends SidecarCommand>(
    cmd: C,
    ...args: SidecarCallArgs<C>
  ): Promise<SidecarCommandMap[C]['result']>;
  loadSettings(): Promise<SettingsLoadResult>;
  saveSettings(partial: SettingsPatch): Promise<SettingsSaveResult>;
  openSettings(): Promise<{ ok: boolean }>;
  pickFiles(options?: PickFilesOptions): Promise<string[]>;
  pickTransferFiles(options?: PickTransferFilesOptions): Promise<string[]>;
  inspectFiles(paths: string[]): Promise<InspectFilesResult>;
  pickOutputDir(options?: PickOutputDirOptions): Promise<string | null>;
  pickOutputFile(opts: { defaultName: string; format: string }): Promise<string | null>;
  queueAdd(items: QueueAddItem[]): Promise<{ queued: number; running: string | null }>;
  queueCancel(id: string): Promise<{ ok: boolean; error?: string }>;
  queueClear(): Promise<{ ok: boolean }>;
  queueState(): Promise<QueueState>;
  openPath(target: string): Promise<{ ok: boolean }>;
  openExternal(url: string): Promise<{ ok: boolean }>;
  on<K extends keyof KindleEventMap>(
    channel: K,
    handler: (payload: KindleEventMap[K]) => void,
  ): () => void;
}

/** 设置窗口专用桥；与主窗口桥隔离，不提供设备/队列/文件能力。 */
export interface SettingsBridge {
  initialTheme: ThemeName;
  initialResolvedTheme: 'dark' | 'light';
  initialPlatform: 'darwin' | 'win32' | 'linux';
  load(): Promise<GlobalSettings>;
  save(partial: GlobalSettingsPatch): Promise<GlobalSettingsSaveResult>;
  onChange(handler: (settings: GlobalSettings) => void): () => void;
}
