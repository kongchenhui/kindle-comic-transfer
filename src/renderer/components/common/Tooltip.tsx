import {
  Children,
  cloneElement,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type FocusEvent,
  type PointerEvent,
  type ReactElement,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { cx } from '../../utils/cx';
import styles from './Tooltip.module.less';

interface TriggerProps {
  onPointerEnter?: (event: PointerEvent<Element>) => void;
  onPointerLeave?: (event: PointerEvent<Element>) => void;
  onFocus?: (event: FocusEvent<Element>) => void;
  onBlur?: (event: FocusEvent<Element>) => void;
  'aria-describedby'?: string;
}

type TooltipPlacement = 'auto' | 'top' | 'bottom';

interface TooltipProps {
  content: ReactNode;
  children: ReactElement;
  placement?: TooltipPlacement;
  delay?: number;
}

interface TooltipPosition {
  left: number;
  top: number;
  above: boolean;
}

/**
 * 统一的悬浮提示：通过 Portal 绘制在页面顶层，避免被滚动容器和底栏裁掉。
 * 直接克隆触发元素而不额外包一层 DOM，所以不会改变省略号布局。
 */
export function Tooltip({ content, children, placement = 'auto', delay = 300 }: TooltipProps) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<TooltipPosition | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);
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
  }, [clearTimer]);

  const show = useCallback(
    (immediate: boolean) => {
      if (content === null || content === undefined || content === '') return;
      const target = triggerRef.current;
      if (!target) return;
      clearTimer();
      const reveal = () => {
        const rect = target.getBoundingClientRect();
        if (rect.width === 0 && rect.height === 0) return;
        const above = placement === 'top' || (placement === 'auto' && rect.top > 72);
        // 按最大宽度留出居中空间，防止提示在窗口左右边缘被裁掉。
        const half = Math.min(180, (window.innerWidth - 24) / 2);
        const left = Math.min(
          Math.max(rect.left + rect.width / 2, 12 + half),
          window.innerWidth - 12 - half,
        );
        setPosition({
          left,
          top: above ? rect.top - 8 : rect.bottom + 8,
          above,
        });
        setOpen(true);
      };
      if (immediate) reveal();
      else timerRef.current = setTimeout(reveal, delay);
    },
    [clearTimer, content, delay, placement],
  );

  useEffect(() => clearTimer, [clearTimer]);

  useEffect(() => {
    if (!open) return;
    const hideOnMotion = () => hide();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') hide();
    };
    window.addEventListener('scroll', hideOnMotion, true);
    window.addEventListener('resize', hideOnMotion);
    window.addEventListener('blur', hideOnMotion);
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('scroll', hideOnMotion, true);
      window.removeEventListener('resize', hideOnMotion);
      window.removeEventListener('blur', hideOnMotion);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [hide, open]);

  const describedBy = open
    ? [childProps['aria-describedby'], tooltipId].filter(Boolean).join(' ')
    : childProps['aria-describedby'];

  return (
    <>
      {cloneElement(child, {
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
          triggerRef.current = event.currentTarget as HTMLElement;
          show(true);
        },
        onBlur: (event: FocusEvent<Element>) => {
          childProps.onBlur?.(event);
          hide();
        },
        'aria-describedby': describedBy,
      })}
      {open && position
        ? createPortal(
            <div
              id={tooltipId}
              role="tooltip"
              className={cx(styles.tooltip, position.above ? styles.above : styles.below)}
              style={{ left: position.left, top: position.top }}
            >
              {content}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
