import { useEffect, useId, useRef, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  busy?: boolean;
  busyLabel?: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** 基于原生 dialog 的确认框：焦点约束、Escape 和关闭后的焦点恢复交给浏览器。 */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  busy = false,
  busyLabel,
  danger = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const { t } = useTranslation();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog
      ref={dialogRef}
      className="confirm-dialog"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onCancel();
      }}
      onClose={() => {
        if (open && !busy) onCancel();
      }}
    >
      <h2 className="confirm-dialog-title" id={titleId}>
        {title}
      </h2>
      <div className="confirm-dialog-body" id={descriptionId}>
        {children}
      </div>
      <div className="confirm-dialog-actions">
        <button
          className="btn btn-ghost"
          type="button"
          disabled={busy}
          autoFocus
          onClick={onCancel}
        >
          {t('common.cancel')}
        </button>
        <button
          className={danger ? 'btn btn-danger' : 'btn btn-primary'}
          type="button"
          disabled={busy}
          onClick={onConfirm}
        >
          {busy ? busyLabel ?? t('common.processing') : confirmLabel}
        </button>
      </div>
    </dialog>
  );
}
