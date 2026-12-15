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
import type { TranslationKey } from '../../i18n/keys';

export type ToastKind = 'info' | 'error' | 'success';

/**
 * 文案描述符：toast 保存 key + 参数，由 ToastHost 在渲染时翻译，
 * 因此切换语言后仍在屏幕上的 toast 也会跟着变化。
 */
export type ToastMessage =
  | { key: TranslationKey; params?: Record<string, string | number> }
  | { text: string };

export interface ToastEntry {
  id: number;
  kind: ToastKind;
  message: ToastMessage;
}

interface ToastContextValue {
  toasts: ToastEntry[];
  showToast: (message: ToastMessage, kind?: ToastKind, duration?: number) => void;
  dismissToast: (id: number) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastEntry[]>([]);
  const nextIdRef = useRef(0);
  const timersRef = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismissToast = useCallback((id: number) => {
    setToasts((previous) => previous.filter((toast) => toast.id !== id));
    const timer = timersRef.current.get(id);
    if (timer !== undefined) {
      clearTimeout(timer);
      timersRef.current.delete(id);
    }
  }, []);

  const showToast = useCallback(
    (message: ToastMessage, kind: ToastKind = 'info', duration = 0) => {
      const id = (nextIdRef.current += 1);
      setToasts((previous) => [...previous, { id, kind, message }]);
      // 与旧实现一致：显式 duration 优先，否则 error 7s、其余 4s。
      const ms = duration || (kind === 'error' ? 7000 : 4000);
      const timer = setTimeout(() => {
        timersRef.current.delete(id);
        setToasts((previous) => previous.filter((toast) => toast.id !== id));
      }, ms);
      timersRef.current.set(id, timer);
    },
    [],
  );

  useEffect(
    () => () => {
      for (const timer of timersRef.current.values()) clearTimeout(timer);
      timersRef.current.clear();
    },
    [],
  );

  const value = useMemo<ToastContextValue>(
    () => ({ toasts, showToast, dismissToast }),
    [toasts, showToast, dismissToast],
  );

  return <ToastContext.Provider value={value}>{children}</ToastContext.Provider>;
}

export function useToast(): ToastContextValue {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error('useToast must be used within ToastProvider');
  }
  return context;
}
