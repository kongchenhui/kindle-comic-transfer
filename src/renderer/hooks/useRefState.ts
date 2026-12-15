import { useCallback, useRef, useState } from 'react';

type Updater<T> = T | ((previous: T) => T);

/**
 * 与 React state 同步的可变 ref：set 时先更新 ref 再触发渲染，
 * 供需要“同一事件内立即读到最新值”的异步/命令式逻辑使用。
 */
export function useRefState<T>(
  initial: T,
): readonly [T, (next: Updater<T>) => void, { current: T }] {
  const [value, setValue] = useState<T>(initial);
  const ref = useRef<T>(initial);

  const update = useCallback((next: Updater<T>) => {
    const resolved = typeof next === 'function' ? (next as (previous: T) => T)(ref.current) : next;
    ref.current = resolved;
    setValue(resolved);
  }, []);

  return [value, update, ref] as const;
}
