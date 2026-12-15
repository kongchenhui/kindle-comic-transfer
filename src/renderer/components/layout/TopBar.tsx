import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { cx } from '../../utils/cx';
import { BrandIcon, RefreshIcon } from '../common/icons';
import { PreferencesControls } from '../preferences/PreferencesControls';
import styles from './TopBar.module.less';

export function TopBar() {
  const { t } = useTranslation();
  const { deviceStatus, detectDevice } = useWorkspace();
  const dotClasses = deviceStatus.dot.split(' ').map((token) => styles[token]);

  return (
    <header className={styles.topbar}>
      <div className={styles.brand}>
        <BrandIcon />
        <span>{t('app.title')}</span>
      </div>
      <div
        className={styles.deviceStatus}
        id="deviceStatus"
        role="status"
        aria-live="polite"
      >
        <span className={cx(...dotClasses)} id="deviceDot" />
        <span id="deviceText">
          {deviceStatus.message.params
            ? t(deviceStatus.message.key, deviceStatus.message.params)
            : t(deviceStatus.message.key)}
        </span>
      </div>
      <div className={styles.topbarActions}>
        <PreferencesControls />
        <button
          className="btn btn-ghost"
          id="btnDetect"
          type="button"
          onClick={() => void detectDevice()}
        >
          <RefreshIcon />
          {t('topbar.detectAgain')}
        </button>
      </div>
    </header>
  );
}
