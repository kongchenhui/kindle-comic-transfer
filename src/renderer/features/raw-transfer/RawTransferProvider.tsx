import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useToast } from '../../components/common/ToastProvider';
import { useRefState } from '../../hooks/useRefState';
import * as kindle from '../../services/kindle';
import type { TranslationKey } from '../../i18n/keys';
import type {
  InspectedFile,
  RejectedFileReason,
  TransferResult,
} from '../../types/kindle';
import { errorMessage } from '../../utils/errors';
import { useWorkspace } from '../workspace/WorkspaceProvider';

export interface RawTransferProgress {
  file: string;
  index: number;
  total: number;
  /** 合并当前文件与已完成文件后的总进度（0–100）。 */
  percent: number;
}

interface RawTransferContextValue {
  files: InspectedFile[];
  totalSize: number;
  transferring: boolean;
  progress: RawTransferProgress | null;
  lastError: string | null;
  addPaths: (paths: string[]) => Promise<void>;
  pickFiles: () => Promise<void>;
  removeFile: (path: string) => void;
  clearFiles: () => void;
  startTransfer: () => Promise<void>;
}

const RawTransferContext = createContext<RawTransferContextValue | null>(null);

function rejectReasonKey(reason: RejectedFileReason): TranslationKey {
  switch (reason) {
    case 'not_found':
      return 'raw.reject.not_found';
    case 'not_file':
      return 'raw.reject.not_file';
    default:
      return 'raw.reject.stat_failed';
  }
}

export function RawTransferProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const { markDeviceTransfer, detectDevice } = useWorkspace();
  const [files, setFiles, filesRef] = useRefState<InspectedFile[]>([]);
  const [transferring, setTransferring, transferringRef] = useRefState(false);
  const [progress, setProgress] = useState<RawTransferProgress | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const activeIdRef = useRef<string | null>(null);

  // 直传进度通过 sidecar-event 推送；只认当前请求 id，避免与队列的自动传输串台。
  useEffect(
    () =>
      kindle.subscribe('sidecar-event', (message) => {
        if (message.event !== 'transfer-progress') return;
        const transferId = message.data.transfer_id;
        if (!transferId || transferId !== activeIdRef.current) return;

        const total = message.data.total || filesRef.current.length || 1;
        const index = message.data.index ?? 0;
        const filePercent = Math.min(100, Math.max(0, message.data.percent ?? 0));
        const percent = Math.min(100, Math.max(0, ((index + filePercent / 100) / total) * 100));
        setProgress({
          file: message.data.file ?? '',
          index,
          total,
          percent,
        });
      }),
    [filesRef],
  );

  const addPaths = useCallback(
    async (paths: string[]) => {
      if (transferringRef.current) return;
      const candidates = paths.filter((path): path is string => typeof path === 'string' && path.length > 0);
      if (candidates.length === 0) return;

      let inspected;
      try {
        inspected = await kindle.inspectFiles(candidates);
      } catch (error) {
        showToast(
          { key: 'raw.toast.inspectFailed', params: { error: errorMessage(error) } },
          'error',
        );
        return;
      }

      const known = new Set(filesRef.current.map((file) => file.path));
      const added = inspected.files.filter((file) => !known.has(file.path));
      if (added.length > 0) {
        setFiles((current) => {
          const existing = new Set(current.map((file) => file.path));
          return [...current, ...added.filter((file) => !existing.has(file.path))];
        });
      }

      for (const rejected of inspected.rejected.slice(0, 3)) {
        showToast(
          {
            key: 'raw.toast.rejected',
            params: { name: rejected.name, reason: t(rejectReasonKey(rejected.reason)) },
          },
          'error',
        );
      }
      if (inspected.rejected.length > 3) {
        showToast(
          {
            key: 'raw.toast.rejectedMore',
            params: { count: inspected.rejected.length - 3 },
          },
          'error',
        );
      }
      if (added.length > 1) {
        showToast({ key: 'raw.toast.added', params: { count: added.length } }, 'success');
      }
    },
    [filesRef, setFiles, showToast, t, transferringRef],
  );

  const pickFiles = useCallback(async () => {
    if (transferringRef.current) return;
    try {
      const paths = await kindle.pickTransferFiles({ title: t('raw.pickFiles') });
      if (paths.length > 0) await addPaths(paths);
    } catch (error) {
      showToast(
        { key: 'raw.toast.pickFailed', params: { error: errorMessage(error) } },
        'error',
      );
    }
  }, [addPaths, showToast, t, transferringRef]);

  const removeFile = useCallback(
    (path: string) => {
      if (transferringRef.current) return;
      setFiles((current) => current.filter((file) => file.path !== path));
    },
    [setFiles, transferringRef],
  );

  const clearFiles = useCallback(() => {
    if (transferringRef.current) return;
    setFiles([]);
    setLastError(null);
  }, [setFiles, transferringRef]);

  const startTransfer = useCallback(async () => {
    if (transferringRef.current) return;
    const selected = filesRef.current;
    if (selected.length === 0) return;

    const id = `raw-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    activeIdRef.current = id;
    setLastError(null);
    setTransferring(true);
    setProgress({
      file: selected[0]?.name ?? '',
      index: 0,
      total: selected.length,
      percent: 0,
    });

    let result: TransferResult;
    try {
      result = await kindle.transferFiles(
        selected.map((file) => file.path),
        id,
      );
    } catch (error) {
      result = { ok: false, error: errorMessage(error) };
    } finally {
      activeIdRef.current = null;
      setTransferring(false);
      setProgress(null);
    }

    if (result.ok) {
      setFiles([]);
      markDeviceTransfer();
      const method = result.method === 'mtp' ? 'MTP' : 'USB';
      showToast(
        {
          key: 'toast.transferSuccess',
          params: { method, count: result.copied?.length ?? selected.length },
        },
        'success',
      );
      return;
    }

    const copied = new Set((result.copied ?? []).map((item) => item.file));
    if (copied.size > 0) {
      setFiles((current) => current.filter((file) => !copied.has(file.name)));
      markDeviceTransfer();
    }
    setLastError(result.error ?? '');
    if (result.method === 'mtp') void detectDevice();
    showToast(
      { key: 'toast.transferFailed', params: { error: result.error ?? '' } },
      'error',
      12000,
    );
  }, [
    detectDevice,
    filesRef,
    markDeviceTransfer,
    setFiles,
    setTransferring,
    showToast,
    transferringRef,
  ]);

  const totalSize = useMemo(
    () => files.reduce((sum, file) => sum + file.size, 0),
    [files],
  );

  const value = useMemo<RawTransferContextValue>(
    () => ({
      files,
      totalSize,
      transferring,
      progress,
      lastError,
      addPaths,
      pickFiles,
      removeFile,
      clearFiles,
      startTransfer,
    }),
    [
      addPaths,
      clearFiles,
      files,
      lastError,
      pickFiles,
      progress,
      removeFile,
      startTransfer,
      totalSize,
      transferring,
    ],
  );

  return (
    <RawTransferContext.Provider value={value}>{children}</RawTransferContext.Provider>
  );
}

export function useRawTransfer(): RawTransferContextValue {
  const context = useContext(RawTransferContext);
  if (!context) {
    throw new Error('useRawTransfer must be used within RawTransferProvider');
  }
  return context;
}
