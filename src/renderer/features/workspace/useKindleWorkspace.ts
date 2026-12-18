// 渲染层业务编排：文件队列、预览、设备、任务队列与设置持久化。
// React 组件只消费这里暴露的状态和动作；IPC 细节集中在 services/kindle。
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useToast } from '../../components/common/ToastProvider';
import { useDebouncedCallback } from '../../hooks/useDebouncedCallback';
import { useRefState } from '../../hooks/useRefState';
import * as kindle from '../../services/kindle';
import { buildConversionJob, previewCacheKey } from '../../services/job';
import {
  applyLoadedSettings,
  defaultConversionForm,
  DEFAULT_FORM,
  toConversionSettings,
} from '../../services/settings';
import type { FileEntry, FormState } from '../../types/form';
import type {
  DevicePreset,
  KindleEventMap,
  ProbeResult,
  QueueAddItem,
  SidecarEvent,
  OutputFormat,
  PreviewView,
} from '../../types/kindle';
import { errorMessage } from '../../utils/errors';
import { basename } from '../../utils/format';
import { isLanguageCode, isThemeName } from '../../utils/guards';
import type {
  DeviceStatus,
  PreviewSuccess,
  QueueItem,
  Workspace,
  WorkspaceActions,
  WorkspaceState,
} from './types';

const PREVIEW_DEBOUNCE_MS = 400;
const SAVE_DEBOUNCE_MS = 400;

const INITIAL_DEVICE_STATUS: DeviceStatus = {
  dot: 'dot',
  message: { key: 'deviceStatus.detecting' },
};

function selectedIndices(files: readonly FileEntry[]): number[] {
  return files.map((file, index) => (file.checked ? index : -1)).filter((index) => index >= 0);
}

function makeInitialQueueItem(item: QueueAddItem): QueueItem {
  return {
    ...item,
    status: 'queued',
    progress: { stage: 'init', pages_total: 0, pages_done: 0, pages_resumed: 0, eta: 0 },
    result: null,
    error: '',
    transferred: false,
  };
}

/**
 * 首帧就使用持久化的主题偏好，避免在设置异步加载完成前被
 * DEFAULT_FORM 的默认主题覆盖。
 */
function createInitialForm(): FormState {
  const initialTheme = window.kindle?.initialTheme;
  return isThemeName(initialTheme) ? { ...DEFAULT_FORM, theme: initialTheme } : DEFAULT_FORM;
}

export function useKindleWorkspace(): Workspace {
  const { t } = useTranslation();
  const { showToast } = useToast();

  const [form, setForm, formRef] = useRefState<FormState>(createInitialForm());
  const [devices, setDevices] = useRefState<DevicePreset[]>([]);
  const [files, setFiles, filesRef] = useRefState<FileEntry[]>([]);
  const [activeFile, setActiveFile, activeFileRef] = useRefState<number>(-1);
  const [activePage, setActivePage, activePageRef] = useRefState<number>(0);
  const [queue, setQueue, queueRef] = useRefState<QueueItem[]>([]);
  const [preview, setPreview] = useRefState<PreviewSuccess | null>(null);
  const [deviceStatus, setDeviceStatus] = useRefState<DeviceStatus>(INITIAL_DEVICE_STATUS);
  const [lastTransferAt, setLastTransferAt] = useState(0);

  const previewCacheRef = useRef(new Map<string, PreviewSuccess>());
  const previewTokenRef = useRef(0);
  const configWarnedRef = useRef(false);

  // ------------------------------------------------------------------
  // 设置持久化（去抖 400ms；失败只提示一次）
  // ------------------------------------------------------------------
  const persistNow = useCallback(async () => {
    try {
      const result = await kindle.saveSettings(toConversionSettings(formRef.current));
      if (!result.ok) throw new Error(result.error || '保存设置失败');
    } catch (error) {
      if (!configWarnedRef.current) {
        configWarnedRef.current = true;
        showToast(
          { key: 'toast.settingsSaveFailed', params: { error: errorMessage(error) } },
          'error',
        );
      }
    }
  }, [formRef, showToast]);

  const schedulePersist = useDebouncedCallback(() => {
    void persistNow();
  }, SAVE_DEBOUNCE_MS);

  const updateForm = useCallback(
    (patch: Partial<FormState>, persist: boolean) => {
      setForm((current) => ({ ...current, ...patch }));
      if (persist) schedulePersist();
    },
    [schedulePersist, setForm],
  );

  // ------------------------------------------------------------------
  // 预览
  // ------------------------------------------------------------------
  const requestPreview = useCallback(async () => {
    const file = filesRef.current[activeFileRef.current];
    if (!file || !file.probe.ok) {
      previewTokenRef.current += 1;
      setPreview(null);
      return;
    }

    const pages = file.probe.pages;
    const page = Math.max(0, Math.min(activePageRef.current, pages - 1));
    if (page !== activePageRef.current) setActivePage(page);

    const job = buildConversionJob(file, formRef.current);
    const key = previewCacheKey(job, page);
    const token = (previewTokenRef.current += 1);

    const cached = previewCacheRef.current.get(key);
    if (cached) {
      setPreview(cached);
      return;
    }

    try {
      const result = await kindle.requestPagePreview(job, page);
      if (token !== previewTokenRef.current) return;
      if (!result.ok) {
        if (result.error) showToast({ text: result.error }, 'error');
        else showToast({ key: 'toast.previewFailed' }, 'error');
        return;
      }
      previewCacheRef.current.set(key, result);
      setPreview(result);
    } catch (error) {
      if (token === previewTokenRef.current) {
        showToast(
          { key: 'toast.previewFailedWithError', params: { error: errorMessage(error) } },
          'error',
        );
      }
    }
  }, [
    activeFileRef,
    activePageRef,
    filesRef,
    formRef,
    setActivePage,
    setPreview,
    showToast,
  ]);

  const debouncedPreview = useDebouncedCallback(() => {
    void requestPreview();
  }, PREVIEW_DEBOUNCE_MS);

  const invalidatePreview = useCallback(() => {
    previewCacheRef.current.clear();
  }, []);

  // ------------------------------------------------------------------
  // 设备
  // ------------------------------------------------------------------
  const detectDevice = useCallback(async () => {
    setDeviceStatus({ dot: 'dot', message: { key: 'deviceStatus.detecting' } });
    try {
      const result = await kindle.detectKindle();
      if (result.mounted) {
        setDeviceStatus({
          dot: 'dot connected',
          message: {
            key: 'deviceStatus.connectedUsb',
            params: { name: result.mounted.name },
          },
        });
      } else if (result.mtp.length > 0) {
        setDeviceStatus({
          dot: 'dot connected',
          message: {
            key: 'deviceStatus.connectedMtp',
            params: { count: result.mtp.length },
          },
        });
      } else if (result.libmtp_available) {
        setDeviceStatus({
          dot: 'dot warning',
          message: { key: 'deviceStatus.notDetected' },
        });
      } else {
        setDeviceStatus({
          dot: 'dot warning',
          message: { key: 'deviceStatus.notConnected' },
        });
      }
    } catch (error) {
      setDeviceStatus({
        dot: 'dot warning',
        message: {
          key: 'deviceStatus.detectFailed',
          params: { message: errorMessage(error) },
        },
      });
    }
  }, [setDeviceStatus]);

  const markDeviceTransfer = useCallback(() => {
    setLastTransferAt(Date.now());
  }, []);

  const setDevice = useCallback(
    (device: string) => {
      updateForm({ device }, true);
      invalidatePreview();
      void requestPreview();
    },
    [invalidatePreview, requestPreview, updateForm],
  );

  const setCustomSize = useCallback(
    (field: 'customWidth' | 'customHeight', value: string) => {
      updateForm(field === 'customWidth' ? { customWidth: value } : { customHeight: value }, true);
      debouncedPreview();
    },
    [debouncedPreview, updateForm],
  );

  // ------------------------------------------------------------------
  // 文件
  // ------------------------------------------------------------------
  const addFiles = useCallback(
    async (paths: string[]) => {
      let added = 0;

      for (const path of paths) {
        if (filesRef.current.some((file) => file.path === path)) continue;

        let probe: ProbeResult;
        try {
          probe = await kindle.probeSource(path);
        } catch (error) {
          probe = { ok: false, path, error: errorMessage(error) };
        }

        if (!probe.ok) {
          showToast(
            { key: 'toast.readFailed', params: { name: basename(path), error: probe.error } },
            'error',
          );
          continue;
        }

        setFiles((current) => [
          ...current,
          { path, name: basename(path), probe, checked: false },
        ]);
        added += 1;
      }

      if (added > 1) {
        showToast({ key: 'toast.addedCount', params: { count: added } }, 'success');
      }

      if (filesRef.current.length > 0 && activeFileRef.current < 0) {
        setActiveFile(0);
        setActivePage(0);
        void requestPreview();
      }
    },
    [activeFileRef, filesRef, requestPreview, setActiveFile, setActivePage, setFiles, showToast],
  );

  const pickAndAddFiles = useCallback(async () => {
    const paths = await kindle.pickFiles({ title: t('dialogs.pickFiles') });
    if (paths.length > 0) await addFiles(paths);
  }, [addFiles, t]);

  const pickAndAddFolder = useCallback(async () => {
    const dirs = await kindle.pickFiles({ folder: true, title: t('dialogs.pickFolder') });
    if (dirs.length > 0) await addFiles(dirs);
  }, [addFiles, t]);

  const scanFolder = useCallback(async () => {
    const dirs = await kindle.pickFiles({ folder: true, title: t('dialogs.scanFolder') });
    if (dirs.length === 0) return;

    try {
      const result = await kindle.scanDirectory(dirs[0]!);
      if (!result.ok) {
        showToast(
          { key: 'toast.scanFailed', params: { error: result.error ?? '' } },
          'error',
        );
        return;
      }
      if (!result.files || result.files.length === 0) {
        showToast({ key: 'toast.scanEmpty' }, 'error');
        return;
      }
      await addFiles(result.files);
    } catch (error) {
      showToast(
        { key: 'toast.scanFailed', params: { error: errorMessage(error) } },
        'error',
      );
    }
  }, [addFiles, showToast, t]);

  const selectFile = useCallback(
    (index: number) => {
      setActiveFile(index);
      setActivePage(0);
      void requestPreview();
    },
    [requestPreview, setActiveFile, setActivePage],
  );

  const toggleFileChecked = useCallback(
    (index: number, checked: boolean) => {
      setFiles((current) =>
        current.map((file, fileIndex) => (fileIndex === index ? { ...file, checked } : file)),
      );
    },
    [setFiles],
  );

  const selectAllFiles = useCallback(
    (checked: boolean) => {
      setFiles((current) => current.map((file) => ({ ...file, checked })));
    },
    [setFiles],
  );

  const removeFile = useCallback(
    (index: number) => {
      const remaining = filesRef.current.filter((_, fileIndex) => fileIndex !== index);
      let nextActive = activeFileRef.current;
      if (nextActive >= remaining.length) nextActive = remaining.length - 1;
      setFiles(remaining);
      setActiveFile(nextActive);
      setActivePage(0);
      invalidatePreview();
      void requestPreview();
    },
    [activeFileRef, filesRef, invalidatePreview, requestPreview, setActiveFile, setActivePage, setFiles],
  );

  const removeSelectedFiles = useCallback(() => {
    const remaining = filesRef.current.filter((file) => !file.checked);
    let nextActive = activeFileRef.current;
    if (nextActive >= remaining.length) nextActive = remaining.length - 1;
    setFiles(remaining);
    setActiveFile(nextActive);
    setActivePage(0);
    invalidatePreview();
    void requestPreview();
  }, [activeFileRef, filesRef, invalidatePreview, requestPreview, setActiveFile, setActivePage, setFiles]);

  const clearFiles = useCallback(() => {
    setFiles([]);
    setActiveFile(-1);
    setActivePage(0);
    invalidatePreview();
    void requestPreview();
  }, [invalidatePreview, requestPreview, setActiveFile, setActivePage, setFiles]);

  // ------------------------------------------------------------------
  // 输出 / 预览视图
  // ------------------------------------------------------------------
  const setFormat = useCallback(
    (format: OutputFormat) => {
      updateForm({ format }, true);
      invalidatePreview();
      void requestPreview();
    },
    [invalidatePreview, requestPreview, updateForm],
  );

  const chooseOutputDir = useCallback(async () => {
    const dir = await kindle.pickOutputDir({ title: t('dialogs.pickOutputDir') });
    // 与旧实现一致：选择目录只更新输入框，不单独触发保存；下一次控件变更时随快照落盘。
    if (dir) updateForm({ outputDir: dir }, false);
  }, [t, updateForm]);

  const setView = useCallback(
    (view: PreviewView) => {
      updateForm({ view }, true);
    },
    [updateForm],
  );

  const previousPage = useCallback(() => {
    const next = Math.max(0, activePageRef.current - 1);
    setActivePage(next);
    void requestPreview();
  }, [activePageRef, requestPreview, setActivePage]);

  const nextPage = useCallback(() => {
    const file = filesRef.current[activeFileRef.current];
    if (!file || !file.probe.ok) return;
    const next = Math.min(file.probe.pages - 1, activePageRef.current + 1);
    setActivePage(next);
    void requestPreview();
  }, [activeFileRef, activePageRef, filesRef, requestPreview, setActivePage]);

  // ------------------------------------------------------------------
  // 右侧设置面板
  // ------------------------------------------------------------------
  /** 立即生效的选项（select / checkbox）：清除缓存并重新请求预览。 */
  const updateOption = useCallback(
    (patch: Partial<FormState>) => {
      updateForm(patch, true);
      invalidatePreview();
      void requestPreview();
    },
    [invalidatePreview, requestPreview, updateForm],
  );

  /** 滑块拖动期间只更新数值与去抖持久化；提交（松开/按键）时再刷新预览。 */
  const updateRangeValue = useCallback(
    (patch: Partial<FormState>) => {
      updateForm(patch, true);
    },
    [updateForm],
  );

  const commitPreview = useCallback(() => {
    invalidatePreview();
    void requestPreview();
  }, [invalidatePreview, requestPreview]);

  /** 只重置会改变转换结果或目标设备的字段，保留输出目录、队列和全局设置。 */
  const resetConversion = useCallback(() => {
    const defaults = defaultConversionForm();
    setForm((current) => ({ ...current, ...defaults }));
    invalidatePreview();
    void requestPreview();
    void persistNow();
  }, [invalidatePreview, persistNow, requestPreview, setForm]);

  const setAutoTransfer = useCallback(
    (value: boolean) => {
      updateForm({ autoTransfer: value }, true);
    },
    [updateForm],
  );

  // ------------------------------------------------------------------
  // 转换队列
  // ------------------------------------------------------------------
  const startQueue = useCallback(async () => {
    const currentFiles = filesRef.current;
    const selected = selectedIndices(currentFiles);
    const targetIndices =
      selected.length > 0
        ? selected
        : currentFiles.map((_, index) => index);
    const formNow = formRef.current;

    const items: QueueAddItem[] = [];
    for (const index of targetIndices) {
      const file = currentFiles[index];
      if (!file) continue;
      items.push({
        id: `job-${Date.now()}-${index}`,
        name: file.name,
        job: buildConversionJob(file, formNow),
        transfer: formNow.autoTransfer,
      });
    }
    if (items.length === 0) return;

    setQueue((current) => [...current, ...items.map(makeInitialQueueItem)]);
    try {
      await kindle.addQueueItems(items);
    } catch (error) {
      console.error('queueAdd failed', error);
    }
  }, [filesRef, formRef, setQueue]);

  const clearQueue = useCallback(async () => {
    try {
      await kindle.clearQueueItems();
    } catch (error) {
      console.error('queueClear failed', error);
      return;
    }
    setQueue((current) => current.filter((item) => item.status === 'running'));
  }, [setQueue]);

  const updateQueueItem = useCallback(
    (id: string, updater: (item: QueueItem) => QueueItem) => {
      setQueue((current) =>
        current.map((item) => (item.id === id ? updater(item) : item)),
      );
    },
    [setQueue],
  );

  const toggleQueueItem = useCallback(
    async (id: string) => {
      const item = queueRef.current.find((entry) => entry.id === id);
      if (!item) return;

      const terminal =
        item.status === 'done' || item.status === 'error' || item.status === 'cancelled';
      if (terminal) {
        setQueue((current) => current.filter((entry) => entry.id !== id));
        return;
      }

      try {
        await kindle.cancelQueueItem(id);
      } catch (error) {
        console.error('queueCancel failed', error);
        return;
      }
      updateQueueItem(id, (entry) => ({ ...entry, status: 'cancelled' }));
    },
    [queueRef, setQueue, updateQueueItem],
  );

  // ------------------------------------------------------------------
  // sidecar / 主进程事件
  // ------------------------------------------------------------------
  const handleSidecarEvent = useCallback(
    (message: SidecarEvent) => {
      if (!('job' in message)) return;
      const jobId = message.job;
      const item = queueRef.current.find((entry) => entry.id === jobId);
      if (!item) return;

      if (message.event === 'progress') {
        updateQueueItem(jobId, (entry) => ({
          ...entry,
          status: 'running',
          progress: message.data,
        }));
      } else if (message.event === 'done') {
        updateQueueItem(jobId, (entry) => ({
          ...entry,
          status: message.data.ok ? 'done' : 'error',
          result: message.data,
          ...(message.data.ok
            ? {}
            : { errorKey: 'queue.cancelled' as const, error: '' }),
        }));
      } else if (message.event === 'error') {
        updateQueueItem(jobId, (entry) => ({
          ...entry,
          status: 'error',
          error: message.data.message,
        }));
        showToast(
          {
            key: 'toast.queueItemError',
            params: { name: item.name, message: message.data.message },
          },
          'error',
        );
      }
    },
    [queueRef, showToast, updateQueueItem],
  );

  const handleQueueItemDone = useCallback(
    ({ id, ok }: KindleEventMap['queue-item-done']) => {
      updateQueueItem(id, (entry) => ({
        ...entry,
        status: ok ? 'done' : 'error',
      }));
    },
    [updateQueueItem],
  );

  const handleQueueItemError = useCallback(
    ({ id, message }: KindleEventMap['queue-item-error']) => {
      const item = queueRef.current.find((entry) => entry.id === id);
      if (!item) return;
      updateQueueItem(id, (entry) => ({ ...entry, status: 'error', error: message }));
      showToast(
        { key: 'toast.queueItemError', params: { name: item.name, message } },
        'error',
      );
    },
    [queueRef, showToast, updateQueueItem],
  );

  const handleTransferProgress = useCallback(
    (payload: KindleEventMap['transfer-progress']) => {
      updateQueueItem(payload.id, (entry) => ({
        ...entry,
        status: 'transferring',
        transferPercent: payload.percent ?? 0,
        transferFile: payload.file || '',
      }));
    },
    [updateQueueItem],
  );

  const handleTransferResult = useCallback(
    (payload: KindleEventMap['transfer-result']) => {
      const item = queueRef.current.find((entry) => entry.id === payload.id);
      if (!item) return;

      updateQueueItem(payload.id, (entry) => ({
        ...entry,
        status: 'done',
        ...(payload.ok ? { transferred: true } : { transferFailed: true }),
      }));

      if (payload.ok) {
        setLastTransferAt(Date.now());
        const method = payload.method === 'mtp' ? 'MTP' : 'USB';
        showToast(
          {
            key: 'toast.transferSuccess',
            params: { method, count: payload.copied?.length ?? 0 },
          },
          'success',
        );
      } else {
        showToast(
          { key: 'toast.transferFailed', params: { error: payload.error ?? '' } },
          'error',
          12000,
        );
        if (payload.method === 'mtp') {
          setDeviceStatus({
            dot: 'dot warning',
            message: { key: 'deviceStatus.transferInterrupted' },
          });
        }
      }
    },
    [queueRef, setDeviceStatus, showToast, updateQueueItem],
  );

  const handleSidecarExit = useCallback(
    ({ code }: KindleEventMap['sidecar-exit']) => {
      showToast({ key: 'toast.sidecarExited', params: { code } }, 'error');
    },
    [showToast],
  );

  const handleSidecarFailed = useCallback(
    ({ message }: KindleEventMap['sidecar-failed']) => {
      showToast({ key: 'toast.sidecarFailed', params: { message } }, 'error');
      setDeviceStatus({
        dot: 'dot warning',
        message: { key: 'deviceStatus.sidecarUnavailable' },
      });
    },
    [setDeviceStatus, showToast],
  );

  const handleGlobalSettings = useCallback(
    (settings: KindleEventMap['global-settings-changed']) => {
      setForm((current) => ({
        ...current,
        ...(isLanguageCode(settings.language) ? { language: settings.language } : {}),
        ...(isThemeName(settings.theme) ? { theme: settings.theme } : {}),
      }));
    },
    [setForm],
  );

  // 订阅先于初始化建立，与旧实现 bindEvents() 在 init() 之前执行一致。
  useEffect(() => {
    const unsubscribers = [
      kindle.subscribe('sidecar-event', handleSidecarEvent),
      kindle.subscribe('queue-item-done', handleQueueItemDone),
      kindle.subscribe('queue-item-error', handleQueueItemError),
      kindle.subscribe('transfer-progress', handleTransferProgress),
      kindle.subscribe('transfer-result', handleTransferResult),
      kindle.subscribe('sidecar-exit', handleSidecarExit),
      kindle.subscribe('sidecar-failed', handleSidecarFailed),
      kindle.subscribe('global-settings-changed', handleGlobalSettings),
    ];
    return () => {
      for (const unsubscribe of unsubscribers) unsubscribe();
    };
  }, [
    handleGlobalSettings,
    handleQueueItemDone,
    handleQueueItemError,
    handleSidecarEvent,
    handleSidecarExit,
    handleSidecarFailed,
    handleTransferProgress,
    handleTransferResult,
  ]);

  // 启动顺序：设备列表 -> 设置回填 -> 检测设备（与旧 init() 一致）。
  useEffect(() => {
    let disposed = false;

    const initialize = async () => {
      let loadedDevices: DevicePreset[] = [];
      try {
        const result = await kindle.fetchDevices();
        if (disposed) return;
        loadedDevices = result.devices;
        setDevices(result.devices);
        // 与旧 loadDevices() 末尾 select.value = 'kpw6' 一致。
        setForm((current) => ({ ...current, device: 'kpw6' }));
      } catch (error) {
        if (disposed) return;
        showToast(
          { key: 'toast.devicesLoadFailed', params: { error: errorMessage(error) } },
          'error',
        );
      }

      try {
        const settings = await kindle.loadSettings();
        if (disposed) return;
        setForm((current) => applyLoadedSettings(current, settings, loadedDevices));
      } catch (error) {
        if (disposed) return;
        showToast(
          { key: 'toast.settingsLoadFailed', params: { error: errorMessage(error) } },
          'error',
        );
      }

      if (!disposed) void detectDevice();
    };

    void initialize();
    return () => {
      disposed = true;
    };
  }, [detectDevice, setDevices, setForm, showToast]);


  const state: WorkspaceState = {
    form,
    devices,
    files,
    activeFile,
    activePage,
    queue,
    preview,
    deviceStatus,
    lastTransferAt,
  };

  const actions: WorkspaceActions = {
    addFiles,
    pickAndAddFiles,
    pickAndAddFolder,
    scanFolder,
    selectFile,
    toggleFileChecked,
    selectAllFiles,
    removeFile,
    removeSelectedFiles,
    clearFiles,
    setDevice,
    setCustomSize,
    detectDevice,
    markDeviceTransfer,
    setFormat,
    chooseOutputDir,
    setView,
    previousPage,
    nextPage,
    updateOption,
    updateRangeValue,
    commitPreview,
    resetConversion,
    setAutoTransfer,
    startQueue,
    clearQueue,
    toggleQueueItem,
  };

  return { ...state, ...actions };
}
