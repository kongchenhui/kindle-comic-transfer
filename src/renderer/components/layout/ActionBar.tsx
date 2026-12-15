import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { SwitchField } from '../common/fields';
import { QueueList } from '../queue/QueueList';
import styles from './ActionBar.module.less';

export function ActionBar() {
  const { t } = useTranslation();
  const {
    form,
    files,
    startQueue,
    clearQueue,
    setAutoTransfer,
  } = useWorkspace();

  return (
    <footer className={styles.actionbar}>
      <div className={styles.actionbarQueue}>
        <span className={styles.actionbarLabel}>{t('queue.title')}</span>
        <QueueList />
      </div>
      <div className={styles.actionbarActions}>
        <button
          className="btn btn-ghost"
          id="btnClearQueue"
          type="button"
          onClick={() => void clearQueue()}
        >
          {t('queue.clear')}
        </button>
        <SwitchField
          id="autoTransfer"
          checked={form.autoTransfer}
          onChange={setAutoTransfer}
          label={t('queue.autoTransfer')}
          inline
        />
        <button
          className="btn btn-primary"
          id="btnStart"
          type="button"
          disabled={files.length === 0}
          onClick={() => void startQueue()}
        >
          {t('queue.start')}
        </button>
      </div>
    </footer>
  );
}
