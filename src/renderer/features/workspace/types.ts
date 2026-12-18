import type { TranslationKey } from '../../i18n/keys';
import type { FileEntry, FormState } from '../../types/form';
import type {
  ConversionResult,
  DevicePreset,
  JobProgress,
  OutputFormat,
  PreviewResult,
  PreviewView,
  QueueAddItem,
} from '../../types/kindle';

export type PreviewSuccess = Extract<PreviewResult, { ok: true }>;

export type QueueStatus =
  | 'queued'
  | 'running'
  | 'transferring'
  | 'done'
  | 'error'
  | 'cancelled';

export interface QueueItem extends QueueAddItem {
  status: QueueStatus;
  progress: JobProgress;
  result: ConversionResult | null;
  error: string;
  /** 渲染层产生的错误（例如取消）用 key 保存，便于随语言切换更新。 */
  errorKey?: 'queue.cancelled';
  transferred: boolean;
  transferFailed?: boolean;
  transferPercent?: number;
  transferFile?: string;
}

export type DeviceDot = 'dot' | 'dot connected' | 'dot warning';

export interface DeviceStatus {
  dot: DeviceDot;
  message: {
    key: TranslationKey;
    params?: Record<string, string | number>;
  };
}

export interface WorkspaceState {
  form: FormState;
  devices: DevicePreset[];
  files: FileEntry[];
  activeFile: number;
  activePage: number;
  queue: QueueItem[];
  preview: PreviewSuccess | null;
  deviceStatus: DeviceStatus;
  /** 最近一次成功传输的时间（毫秒）；设备书籍据此提示列表已过期。 */
  lastTransferAt: number;
}

export interface WorkspaceActions {
  // 文件
  addFiles: (paths: string[]) => Promise<void>;
  pickAndAddFiles: () => Promise<void>;
  pickAndAddFolder: () => Promise<void>;
  scanFolder: () => Promise<void>;
  selectFile: (index: number) => void;
  toggleFileChecked: (index: number, checked: boolean) => void;
  selectAllFiles: (checked: boolean) => void;
  removeFile: (index: number) => void;
  removeSelectedFiles: () => void;
  clearFiles: () => void;
  // 设备
  setDevice: (device: string) => void;
  setCustomSize: (field: 'customWidth' | 'customHeight', value: string) => void;
  detectDevice: () => Promise<void>;
  /** 设备内容发生变化（例如原始数据直传完成），用于标记设备书籍列表过期。 */
  markDeviceTransfer: () => void;
  // 输出
  setFormat: (format: OutputFormat) => void;
  chooseOutputDir: () => Promise<void>;
  // 预览
  setView: (view: PreviewView) => void;
  previousPage: () => void;
  nextPage: () => void;
  // 设置（会触发重新预览的显式变更，以及滑块的提交时机）
  updateOption: (patch: Partial<FormState>) => void;
  updateRangeValue: (patch: Partial<FormState>) => void;
  commitPreview: () => void;
  resetConversion: () => void;
  setAutoTransfer: (value: boolean) => void;
  // 队列
  startQueue: () => Promise<void>;
  clearQueue: () => Promise<void>;
  toggleQueueItem: (id: string) => Promise<void>;
}

export type Workspace = WorkspaceState & WorkspaceActions;
