import type { TFunction } from 'i18next';
import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import type { QueueItem } from '../../features/workspace/types';
import { cx } from '../../utils/cx';
import { formatSize } from '../../utils/format';
import { Tooltip } from '../common/Tooltip';
import styles from './QueueList.module.less';

function progressPercent(item: QueueItem): number {
  let percent = item.progress.pages_total
    ? (item.progress.pages_done / item.progress.pages_total) * 100
    : 0;
  if (item.status === 'transferring') {
    percent = item.transferPercent ?? 0;
  } else if (item.status === 'done') {
    percent = 100;
  }
  return percent;
}

function queueMeta(item: QueueItem, t: TFunction): string {
  const progress = item.progress;
  switch (item.status) {
    case 'queued':
      return t('queue.waiting');
    case 'running':
      if (progress.stage === 'write') return t('queue.writing');
      return progress.eta
        ? t('queue.runningWithEta', {
            done: progress.pages_done,
            total: progress.pages_total,
            seconds: Math.ceil(progress.eta),
          })
        : t('queue.running', { done: progress.pages_done, total: progress.pages_total });
    case 'transferring':
      return item.transferFile
        ? t('queue.transferringWithFile', {
            percent: item.transferPercent ?? 0,
            file: item.transferFile,
          })
        : t('queue.transferring', { percent: item.transferPercent ?? 0 });
    case 'done': {
      if (item.transferFailed) {
        return t('queue.doneTransferFailed', {
          size: formatSize(item.result?.size || 0),
        });
      }
      if (item.result) {
        const size = formatSize(item.result.size ?? 0);
        return item.transferred
          ? t('queue.doneTransferred', { size })
          : t('queue.doneWithSize', { size });
      }
      return t('queue.done');
    }
    case 'error': {
      const errorText = item.errorKey ? t(item.errorKey) : item.error;
      return t('queue.failed', { error: errorText });
    }
    case 'cancelled':
      return t('queue.cancelled');
    default:
      return '';
  }
}

export function QueueList() {
  const { t } = useTranslation();
  const { queue, toggleQueueItem } = useWorkspace();

  return (
    <ul
      className={cx(styles.queueList, styles.queueListInline)}
      id="queueList"
      aria-label={t('queue.listAria')}
    >
      {queue.length === 0 ? (
        <li className={styles.queueEmpty}>{t('queue.empty')}</li>
      ) : (
        queue.map((item) => {
          const terminal =
            item.status === 'done' || item.status === 'error' || item.status === 'cancelled';
          const meta = queueMeta(item, t);
          const actionTitle = terminal
            ? t('queue.removeItemTitle')
            : t('queue.cancelItemTitle');
          return (
            <li
              key={item.id}
              className={cx(styles.queueItem, styles[item.status])}
            >
              <div className={styles.queueItemMain}>
                <Tooltip content={item.name}>
                  <span className={styles.queueName}>{item.name}</span>
                </Tooltip>
                <div className={styles.progress}>
                  <div
                    className={styles.progressBar}
                    style={{ width: `${progressPercent(item)}%` }}
                  />
                </div>
                <Tooltip content={meta}>
                  <span className={styles.queueMeta}>{meta}</span>
                </Tooltip>
              </div>
              <Tooltip content={actionTitle}>
                <button
                  className="icon-btn"
                  type="button"
                  aria-label={
                    terminal
                      ? t('queue.removeItemAria', { name: item.name })
                      : t('queue.cancelItemAria', { name: item.name })
                  }
                  onClick={() => void toggleQueueItem(item.id)}
                >
                  ×
                </button>
              </Tooltip>
            </li>
          );
        })
      )}
    </ul>
  );
}
