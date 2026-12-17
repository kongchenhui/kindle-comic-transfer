import {
  Children,
  cloneElement,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
  type MouseEvent,
  type PointerEvent,
  type ReactElement,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import {
  autoUpdate,
  computePosition,
  flip,
  offset,
  shift,
} from '@floating-ui/dom';
import styles from './Tooltip.module.less';

// 窗口重新获得焦点时，之前聚焦的按钮会再收到一次 focus 事件；
// 这是系统恢复焦点，不是用户主动聚焦，不应把 Tooltip 又弹出来。
let focusRestoreGuardUntil = 0;
if (typeof window !== 'undefined') {
  window.addEventListener('focus', () => {
    focusRestoreGuardUntil = Date.now() + 100;
  });
}

interface TriggerProps {
  onPointerEnter?: (event: PointerEvent<Element>) => void;
  onPointerLeave?: (event: PointerEvent<Element>) => void;
  onFocus?: (event: FocusEvent<Element>) => void;
  onBlur?: (event: FocusEvent<Element>) => void;
  onClick?: (event: MouseEvent<Element>) => void;
  'aria-describedby'?: string;
}

interface TooltipProps {
  content: ReactNode;
  children: ReactElement;
  delay?: number;
}

interface TooltipPosition {
  x: number;
  y: number;
}

/**
 * 统一的悬浮提示：通过 Portal 绘制在页面顶层，使用 Floating UI 做
 * 翻转和边缘避让，避免被滚动容器、底栏或窗口边缘裁掉。
 * 直接克隆触发元素而不额外包一层 DOM，所以不会改变省略号布局。
 */
export function Tooltip({ content, children, delay = 300 }: TooltipProps) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<TooltipPosition | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
  const floatingRef = useRef<HTMLDivElement | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const tooltipId = useId();
  const child = Children.only(children) as ReactElement<TriggerProps>;
  const childProps = child.props;

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const hide = useCallback(() => {
    clearTimer();
    setOpen(false);
    setPosition(null);
  }, [clearTimer]);

  const show = useCallback(
    (immediate: boolean) => {
      if (content === null || content === undefined || content === '') return;
      clearTimer();
      const reveal = () => {
        const target = triggerRef.current;
        if (
          !document.hasFocus() ||
          !target ||
          (target.offsetWidth === 0 && target.offsetHeight === 0)
        ) {
          return;
        }
        setOpen(true);
      };
      if (immediate) reveal();
      else timerRef.current = setTimeout(reveal, delay);
    },
    [clearTimer, content, delay],
  );

  useEffect(() => clearTimer, [clearTimer]);

  // 打开后由 Floating UI 计算位置，并在祖先滚动、窗口缩放或元素尺寸变化时跟随。
  useLayoutEffect(() => {
    if (!open) return;
    const reference = triggerRef.current;
    const floating = floatingRef.current;
    if (!reference || !floating) return;
    let cancelled = false;
    const update = () => {
      void computePosition(reference, floating, {
        placement: 'top',
        strategy: 'fixed',
        middleware: [
          offset(8),
          flip({ padding: 12 }),
          shift({ padding: 12, crossAxis: true }),
        ],
      }).then(({ x, y }) => {
        if (!cancelled) setPosition({ x, y });
      });
    };
    const stop = autoUpdate(reference, floating, update);
    return () => {
      cancelled = true;
      stop();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onBlur = () => hide();
    // 关闭设置窗口等场景下焦点回到主窗口时，清掉失去上下文后残留的提示。
    const onFocus = () => hide();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') hide();
    };
    window.addEventListener('blur', onBlur);
    window.addEventListener('focus', onFocus);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('blur', onBlur);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [hide, open]);

  const describedBy = open
    ? [childProps['aria-describedby'], tooltipId].filter(Boolean).join(' ')
    : childProps['aria-describedby'];

  const handlers = {
    onPointerEnter: (event: PointerEvent<Element>) => {
      childProps.onPointerEnter?.(event);
      if (event.pointerType === 'touch') return;
      triggerRef.current = event.currentTarget as HTMLElement;
      show(false);
    },
    onPointerLeave: (event: PointerEvent<Element>) => {
      childProps.onPointerLeave?.(event);
      hide();
    },
    onFocus: (event: FocusEvent<Element>) => {
      childProps.onFocus?.(event);
      if (Date.now() < focusRestoreGuardUntil) return;
      triggerRef.current = event.currentTarget as HTMLElement;
      show(true);
    },
    onBlur: (event: FocusEvent<Element>) => {
      childProps.onBlur?.(event);
      hide();
    },
    onClick: (event: MouseEvent<Element>) => {
      childProps.onClick?.(event);
      // 点击按钮（例如打开设置窗口）后不再保留提示，避免窗口切回来后残留。
      hide();
    },
    'aria-describedby': describedBy,
  };

  // 禁用按钮收不到指针事件；套一层触发容器，让图标按钮在禁用态也能显示提示。
  const disabled = (child.props as { disabled?: boolean }).disabled;
  const trigger = disabled ? (
    <span className={styles.disabledTrigger} {...handlers}>
      {cloneElement(child as ReactElement<TriggerProps & { style?: CSSProperties }>, {
        style: { ...(child.props as { style?: CSSProperties }).style, pointerEvents: 'none' },
      })}
    </span>
  ) : (
    cloneElement(child, handlers)
  );

  return (
    <>
      {trigger}
      {open
        ? createPortal(
            <div
              ref={floatingRef}
              id={tooltipId}
              role="tooltip"
              className={styles.tooltip}
              style={{
                left: position?.x ?? 0,
                top: position?.y ?? 0,
                visibility: position ? 'visible' : 'hidden',
              }}
            >
              {content}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
