// 对 window.kindle 的语义化封装，集中约束渲染层使用到的 IPC 命令与 channel 名。
import { getKindleBridge } from '../api/kindle';
import type {
  ConversionJob,
  DeviceDeleteResult,
  DeviceLibraryResult,
  DetectResult,
  KindleEventMap,
  InspectFilesResult,
  PickTransferFilesOptions,
  PickFilesOptions,
  PickOutputDirOptions,
  PreviewResult,
  ProbeResult,
  QueueAddItem,
  ScanResult,
  SettingsLoadResult,
  SettingsPatch,
  SettingsSaveResult,
  TransferResult,
} from '../types/kindle';

export function fetchDevices(): Promise<{ devices: import('../types/kindle').DevicePreset[] }> {
  return getKindleBridge().call('devices');
}

export function detectKindle(): Promise<DetectResult> {
  return getKindleBridge().call('detect_kindle');
}

export function listDeviceBooks(): Promise<DeviceLibraryResult> {
  return getKindleBridge().call('list_device_books');
}

export function deleteDeviceBooks(snapshot: string, ids: string[]): Promise<DeviceDeleteResult> {
  return getKindleBridge().call('delete_device_books', { snapshot, ids });
}

export function openSettingsWindow(): Promise<{ ok: boolean }> {
  return getKindleBridge().openSettings();
}

export function probeSource(path: string): Promise<ProbeResult> {
  return getKindleBridge().call('probe', { path });
}

export function scanDirectory(path: string): Promise<ScanResult> {
  return getKindleBridge().call('scan', { path });
}

export function requestPagePreview(job: ConversionJob, page: number): Promise<PreviewResult> {
  return getKindleBridge().call('preview', { job, page });
}

export function loadSettings(): Promise<SettingsLoadResult> {
  return getKindleBridge().loadSettings();
}

export function saveSettings(partial: SettingsPatch): Promise<SettingsSaveResult> {
  return getKindleBridge().saveSettings(partial);
}

export function pickFiles(options?: PickFilesOptions): Promise<string[]> {
  return getKindleBridge().pickFiles(options);
}

export function pickTransferFiles(options?: PickTransferFilesOptions): Promise<string[]> {
  return getKindleBridge().pickTransferFiles(options);
}

export function inspectFiles(paths: string[]): Promise<InspectFilesResult> {
  return getKindleBridge().inspectFiles(paths);
}

export function transferFiles(files: string[], id: string): Promise<TransferResult> {
  return getKindleBridge().call('transfer', {
    files,
    destination: 'documents',
    id,
  });
}

export function pickOutputDir(options?: PickOutputDirOptions): Promise<string | null> {
  return getKindleBridge().pickOutputDir(options);
}

export function addQueueItems(items: QueueAddItem[]): Promise<{ queued: number; running: string | null }> {
  return getKindleBridge().queueAdd(items);
}

export function cancelQueueItem(id: string): Promise<{ ok: boolean; error?: string }> {
  return getKindleBridge().queueCancel(id);
}

export function clearQueueItems(): Promise<{ ok: boolean }> {
  return getKindleBridge().queueClear();
}

export function subscribe<K extends keyof KindleEventMap>(
  channel: K,
  handler: (payload: KindleEventMap[K]) => void,
): () => void {
  return getKindleBridge().on(channel, handler);
}
