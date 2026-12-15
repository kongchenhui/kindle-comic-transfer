import { useTranslation } from 'react-i18next';
import { cx } from '../../utils/cx';
import styles from './ToastHost.module.less';
import { useToast, type ToastMessage } from './ToastProvider';

export function ToastHost() {
  const { t } = useTranslation();
  const { toasts, dismissToast } = useToast();

  const resolveMessage = (message: ToastMessage): string => {
    if ('text' in message) return message.text;
    return message.params ? t(message.key, message.params) : t(message.key);
  };

  return (
    <div className={styles.toastHost} id="toastHost" aria-live="polite">
      {toasts.map((toast) => (
        <div
          className={cx(styles.toast, styles[toast.kind])}
          key={toast.id}
        >
          <span className={styles.toastText}>{resolveMessage(toast.message)}</span>
          <button
            className={styles.toastClose}
            type="button"
            aria-label={t('toast.close')}
            onClick={() => dismissToast(toast.id)}
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
}
