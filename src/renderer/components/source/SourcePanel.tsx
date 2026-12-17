import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { Panel } from '../common/Panel';
import { Tooltip } from '../common/Tooltip';
import { Dropzone } from './Dropzone';
import { FileList } from './FileList';
import styles from './SourcePanel.module.less';

export function SourcePanel() {
  const { t } = useTranslation();
  const {
    files,
    clearFiles,
    pickAndAddFiles,
    pickAndAddFolder,
    scanFolder,
  } = useWorkspace();

  return (
    <Panel title={t('source.panelTitle')} className={styles.sourcePanel}>
      <Dropzone compact={files.length > 0} />
      <div className={styles.sourceActions}>
        <button
          className="btn btn-ghost btn-sm"
          id="btnPickFiles"
          type="button"
          onClick={() => void pickAndAddFiles()}
        >
          {t('source.addFiles')}
        </button>
        <button
          className="btn btn-ghost btn-sm"
          id="btnPickFolder"
          type="button"
          onClick={() => void pickAndAddFolder()}
        >
          {t('source.addFolder')}
        </button>
        <Tooltip content={t('source.scanFolderTitle')}>
          <button
            className="btn btn-ghost btn-sm"
            id="btnScanFolder"
            type="button"
            onClick={() => void scanFolder()}
          >
            {t('source.scanFolder')}
          </button>
        </Tooltip>
        <button
          className="btn btn-ghost btn-sm"
          id="btnClearFiles"
          type="button"
          disabled={files.length === 0}
          onClick={clearFiles}
        >
          {t('source.clear')}
        </button>
      </div>
      <FileList />
    </Panel>
  );
}
