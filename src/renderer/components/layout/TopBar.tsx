import { useRef, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import * as kindle from '../../services/kindle';
import { cx } from '../../utils/cx';
import { BrandIcon, RefreshIcon, SettingsIcon } from '../common/icons';
import { Tooltip } from '../common/Tooltip';
import styles from './TopBar.module.less';

export type AppView = 'convert' | 'library';

interface TopBarProps {
  view: AppView;
  onViewChange: (view: AppView) => void;
}

const VIEW_IDS: readonly AppView[] = ['convert', 'library'];

export function TopBar({ view, onViewChange }: TopBarProps) {
  const { t } = useTranslation();
  const { deviceStatus, detectDevice } = useWorkspace();
  const dotClasses = deviceStatus.dot.split(' ').map((token) => styles[token]);
  const statusText = deviceStatus.message.params
    ? t(deviceStatus.message.key, deviceStatus.message.params)
    : t(deviceStatus.message.key);
  const viewRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const views: readonly { value: AppView; label: string }[] = [
    { value: 'convert', label: t('views.convert') },
    { value: 'library', label: t('views.library') },
  ];

  const moveView = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let next = -1;
    if (event.key === 'ArrowRight') next = (index + 1) % VIEW_IDS.length;
    else if (event.key === 'ArrowLeft') next = (index - 1 + VIEW_IDS.length) % VIEW_IDS.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = VIEW_IDS.length - 1;
    if (next < 0) return;
    event.preventDefault();
    const target = VIEW_IDS[next];
    if (!target) return;
    onViewChange(target);
    viewRefs.current[next]?.focus();
  };

  return (
    <header className={styles.topbar}>
      <div className={styles.brand}>
        <BrandIcon />
        <span className={styles.brandText}>{t('app.title')}</span>
      </div>
      <div className={styles.viewTabs} role="tablist" aria-label={t('views.aria')}>
        {views.map((item, index) => {
          const selected = item.value === view;
          return (
            <button
              key={item.value}
              ref={(node) => {
                viewRefs.current[index] = node;
              }}
              id={`view-tab-${item.value}`}
              className={styles.viewTab}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`view-panel-${item.value}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => onViewChange(item.value)}
              onKeyDown={(event) => moveView(event, index)}
            >
              {item.label}
            </button>
          );
        })}
      </div>
      <div
        className={styles.deviceStatus}
        id="deviceStatus"
        role="status"
        aria-live="polite"
      >
        <span className={cx(...dotClasses)} id="deviceDot" />
        <Tooltip content={statusText}>
          <span id="deviceText">{statusText}</span>
        </Tooltip>
        <Tooltip content={t('topbar.detectAgain')}>
          <button
            className={styles.capsuleButton}
            id="btnDetect"
            type="button"
            aria-label={t('topbar.detectAgain')}
            onClick={() => void detectDevice()}
          >
            <RefreshIcon />
          </button>
        </Tooltip>
      </div>
      <div className={styles.topbarActions}>
        <Tooltip content={t('topbar.settings')}>
          <button
            className={cx('btn', 'btn-ghost', styles.iconButton)}
            id="btnSettings"
            type="button"
            aria-label={t('topbar.settings')}
            onClick={() => void kindle.openSettingsWindow()}
          >
            <SettingsIcon />
          </button>
        </Tooltip>
      </div>
    </header>
  );
}
