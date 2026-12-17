import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useTranslation } from 'react-i18next';
import { useToast } from '../../components/common/ToastProvider';
import * as kindle from '../../services/kindle';
import type {
  DeviceBook,
  DeviceBookDevice,
  DeviceDeleteFailure,
} from '../../types/kindle';
import type { TranslationKey } from '../../i18n/keys';

export type DeviceLibraryError = { code: string; detail?: string };

export type DeviceDeleteOutcome =
  | {
      ok: true;
      deleted: string[];
      gone: string[];
      failed: DeviceDeleteFailure[];
    }
  | { ok: false; code: string; detail?: string };

export interface DeviceLibraryContextValue {
  snapshot: string | null;
  device: DeviceBookDevice | null;
  books: DeviceBook[];
  total: number;
  totalSize: number;
  truncated: boolean;
  scannedAt: number | null;
  loading: boolean;
  loaded: boolean;
  deleting: boolean;
  error: DeviceLibraryError | null;
  needsRefresh: boolean;
  ensureLoaded: () => void;
  refresh: () => Promise<void>;
  deleteBooks: (ids: string[]) => Promise<DeviceDeleteOutcome>;
}

const DeviceLibraryContext = createContext<DeviceLibraryContextValue | null>(null);

const ERROR_KEYS: Record<string, TranslationKey> = {
  device_not_connected: 'library.errors.device_not_connected',
  device_busy: 'library.errors.device_busy',
  helper_unavailable: 'library.errors.helper_unavailable',
  helper_outdated: 'library.errors.helper_outdated',
  stale_snapshot: 'library.errors.stale_snapshot',
  device_changed: 'library.errors.device_changed',
  invalid_request: 'library.errors.invalid_request',
  read_failed: 'library.errors.read_failed',
  delete_failed: 'library.errors.delete_failed',
};

export function deviceLibraryErrorKey(code: string): TranslationKey {
  return ERROR_KEYS[code] ?? 'library.errors.unknown';
}

export function DeviceLibraryProvider({ children }: { children: ReactNode }) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const [snapshot, setSnapshot] = useState<string | null>(null);
  const [device, setDevice] = useState<DeviceBookDevice | null>(null);
  const [books, setBooks] = useState<DeviceBook[]>([]);
  const [total, setTotal] = useState(0);
  const [totalSize, setTotalSize] = useState(0);
  const [truncated, setTruncated] = useState(false);
  const [scannedAt, setScannedAt] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<DeviceLibraryError | null>(null);
  const [needsRefresh, setNeedsRefresh] = useState(false);

  const booksRef = useRef<DeviceBook[]>([]);
  const snapshotRef = useRef<string | null>(null);
  const loadedRef = useRef(false);
  const busyRef = useRef(false);

  const replaceBooks = useCallback((next: DeviceBook[]) => {
    booksRef.current = next;
    setBooks(next);
  }, []);

  const setSnapshotState = useCallback((next: string | null) => {
    snapshotRef.current = next;
    setSnapshot(next);
  }, []);

  const refresh = useCallback(async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setLoading(true);
    setError(null);
    try {
      const result = await kindle.listDeviceBooks();
      if (result.ok) {
        setSnapshotState(result.snapshot);
        setDevice(result.device);
        replaceBooks(result.books);
        setTotal(result.total);
        setTotalSize(result.total_size);
        setTruncated(result.truncated);
        setScannedAt(result.scanned_at);
        setNeedsRefresh(false);
        loadedRef.current = true;
        setLoaded(true);
      } else {
        setError({ code: result.code, detail: result.detail });
        if (result.code !== 'device_busy') {
          setSnapshotState(null);
          setDevice(null);
          replaceBooks([]);
          setTotal(0);
          setTotalSize(0);
          setTruncated(false);
          setScannedAt(null);
        }
        loadedRef.current = true;
        setLoaded(true);
      }
    } catch (cause) {
      setError({ code: 'read_failed', detail: cause instanceof Error ? cause.message : String(cause) });
      loadedRef.current = true;
      setLoaded(true);
    } finally {
      busyRef.current = false;
      setLoading(false);
    }
  }, [replaceBooks, setSnapshotState]);

  const ensureLoaded = useCallback(() => {
    if (!loadedRef.current || !snapshotRef.current) {
      void refresh();
    }
  }, [refresh]);

  const deleteBooks = useCallback(
    async (ids: string[]): Promise<DeviceDeleteOutcome> => {
      const token = snapshotRef.current;
      if (!token) {
        return { ok: false, code: 'stale_snapshot' };
      }
      if (busyRef.current) {
        return { ok: false, code: 'device_busy' };
      }
      busyRef.current = true;
      setDeleting(true);
      setError(null);
      try {
        const result = await kindle.deleteDeviceBooks(token, ids);
        if (!result.ok) {
          setError({ code: result.code, detail: result.detail });
          if (result.code === 'stale_snapshot' || result.code === 'device_changed') {
            setNeedsRefresh(true);
          }
          if (result.code === 'device_not_connected') {
            setSnapshotState(null);
            setDevice(null);
            replaceBooks([]);
            setTotal(0);
            setTotalSize(0);
            setTruncated(false);
            setScannedAt(null);
          }
          showToast(
            {
              key: 'library.toast.deleteFailed',
              params: { error: t(deviceLibraryErrorKey(result.code)) },
            },
            'error',
          );
          return { ok: false, code: result.code, detail: result.detail };
        }

        const removed = new Set([...result.deleted, ...result.gone]);
        if (removed.size > 0) {
          const current = booksRef.current;
          const removedSize = current
            .filter((book) => removed.has(book.id))
            .reduce((sum, book) => sum + book.size, 0);
          const next = current.filter((book) => !removed.has(book.id));
          replaceBooks(next);
          setTotal((value) => Math.max(next.length, value - removed.size));
          setTotalSize((value) => Math.max(0, value - removedSize));
        }
        if (result.failed.length > 0) {
          showToast(
            {
              key: 'library.toast.deletePartial',
              params: { deleted: removed.size, failed: result.failed.length },
            },
            'error',
          );
          setNeedsRefresh(true);
        } else if (removed.size > 0) {
          showToast(
            { key: 'library.toast.deleted', params: { count: removed.size } },
            'success',
          );
        }
        return result;
      } catch (cause) {
        setError({
          code: 'delete_failed',
          detail: cause instanceof Error ? cause.message : String(cause),
        });
        showToast(
          {
            key: 'library.toast.deleteFailed',
            params: { error: t(deviceLibraryErrorKey('delete_failed')) },
          },
          'error',
        );
        return { ok: false, code: 'delete_failed' };
      } finally {
        busyRef.current = false;
        setDeleting(false);
      }
    },
    [replaceBooks, setSnapshotState, showToast, t],
  );

  const value = useMemo<DeviceLibraryContextValue>(
    () => ({
      snapshot,
      device,
      books,
      total,
      totalSize,
      truncated,
      scannedAt,
      loading,
      loaded,
      deleting,
      error,
      needsRefresh,
      ensureLoaded,
      refresh,
      deleteBooks,
    }),
    [
      snapshot,
      device,
      books,
      total,
      totalSize,
      truncated,
      scannedAt,
      loading,
      loaded,
      deleting,
      error,
      needsRefresh,
      ensureLoaded,
      refresh,
      deleteBooks,
    ],
  );

  return (
    <DeviceLibraryContext.Provider value={value}>{children}</DeviceLibraryContext.Provider>
  );
}

export function useDeviceLibrary(): DeviceLibraryContextValue {
  const context = useContext(DeviceLibraryContext);
  if (!context) {
    throw new Error('useDeviceLibrary must be used within DeviceLibraryProvider');
  }
  return context;
}
