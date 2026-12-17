import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { isConversionDefault } from '../../services/settings';
import { useToast } from '../common/ToastProvider';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { Tabs, type TabOption } from '../common/Tabs';
import { Tooltip } from '../common/Tooltip';
import { ResetIcon } from '../common/icons';
import { CropPanel } from './CropPanel';
import { LayoutPanel } from './LayoutPanel';
import { QualityPanel } from './QualityPanel';
import { ReadingPanel } from './ReadingPanel';
import { SpreadPanel } from './SpreadPanel';
import styles from './InspectorPanel.module.less';

type InspectorTab = 'layout' | 'quality' | 'reading';

export function InspectorPanel() {
  const { t } = useTranslation();
  const { form, resetConversion } = useWorkspace();
  const { showToast } = useToast();
  const [tab, setTab] = useState<InspectorTab>('layout');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const atDefault = isConversionDefault(form);
  const panelId = 'inspector-panel';
  const options: readonly TabOption<InspectorTab>[] = [
    { value: 'layout', label: t('inspector.tabs.layout') },
    { value: 'quality', label: t('inspector.tabs.quality') },
    { value: 'reading', label: t('inspector.tabs.reading') },
  ];

  return (
    <div className={styles.inspector}>
      <div className={styles.header}>
        <Tabs
          label={t('inspector.tabsAria')}
          options={options}
          value={tab}
          onChange={setTab}
          panelId={panelId}
          idPrefix="inspector"
        />
        <Tooltip content={atDefault ? t('inspector.resetDisabled') : t('inspector.reset')}>
          <button
            className={`btn btn-ghost btn-sm ${styles.iconButton}`}
            type="button"
            disabled={atDefault}
            aria-label={t('inspector.reset')}
            onClick={() => setConfirmOpen(true)}
          >
            <ResetIcon />
          </button>
        </Tooltip>
      </div>
      <div className={styles.scroll}>
        <div
          className={styles.card}
          id={panelId}
          role="tabpanel"
          aria-labelledby={`inspector-tab-${tab}`}
          tabIndex={0}
        >
          {tab === 'layout' ? (
            <>
              <LayoutPanel />
              <CropPanel />
              <SpreadPanel />
            </>
          ) : null}
          {tab === 'quality' ? <QualityPanel /> : null}
          {tab === 'reading' ? <ReadingPanel /> : null}
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title={t('inspector.resetTitle')}
        confirmLabel={t('inspector.resetConfirm')}
        onConfirm={() => {
          resetConversion();
          setConfirmOpen(false);
          showToast({ key: 'inspector.resetDone' }, 'success');
        }}
        onCancel={() => setConfirmOpen(false)}
      >
        <p>{t('inspector.resetDescription')}</p>
        <p>{t('inspector.resetKeep')}</p>
      </ConfirmDialog>
    </div>
  );
}
