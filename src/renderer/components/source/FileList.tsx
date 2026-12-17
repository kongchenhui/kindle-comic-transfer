import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { cx } from '../../utils/cx';
import { Tooltip } from '../common/Tooltip';
import { TrashIcon } from '../common/icons';
import styles from './SourcePanel.module.less';

export function FileList() {
  const { t } = useTranslation();
  const {
    files,
    activeFile,
    selectFile,
    toggleFileChecked,
    selectAllFiles,
    removeFile,
    removeSelectedFiles,
  } = useWorkspace();
  const selectAllRef = useRef<HTMLInputElement>(null);

  const total = files.length;
  const selected = files.filter((file) => file.checked).length;
  const allSelected = total > 0 && selected === total;
  const partiallySelected = selected > 0 && selected < total;
  const countText =
    selected > 0
      ? t('files.selectedCount', { selected, total })
      : t(total === 1 ? 'files.totalCountOne' : 'files.totalCount', { total });

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = partiallySelected;
    }
  }, [partiallySelected]);

  return (
    <>
      <div className={styles.fileToolbar} id="fileToolbar" hidden={total === 0}>
        <label className="switch switch-inline switch-sm">
          <input
            ref={selectAllRef}
            type="checkbox"
            id="selectAll"
            checked={allSelected}
            onChange={(event) => selectAllFiles(event.target.checked)}
          />
          <span>{t('source.selectAll')}</span>
        </label>
        <div className={styles.fileCount} id="fileCount">
          <Tooltip content={countText}>
            <span className={styles.fileCountText}>{countText}</span>
          </Tooltip>
        </div>
        <Tooltip content={t('source.removeSelected')}>
          <button
            className={`btn btn-ghost btn-sm ${styles.toolbarIconButton}`}
            id="btnRemoveSelected"
            type="button"
            disabled={selected === 0}
            aria-label={t('source.removeSelected')}
            onClick={removeSelectedFiles}
          >
            <TrashIcon />
          </button>
        </Tooltip>
      </div>
      <ul className={styles.fileList} id="fileList" aria-label={t('source.fileListAria')}>
        {files.map((file, index) => {
          const meta = file.probe.ok
            ? file.probe.author
              ? t('files.metaPagesWithAuthor', {
                  pages: file.probe.pages,
                  author: file.probe.author,
                })
              : t('files.metaPages', { pages: file.probe.pages })
            : t('files.unreadable');
          const active = index === activeFile;
          return (
            <li
              key={file.path}
              className={cx(styles.fileItem, active && styles.active)}
              onClick={() => selectFile(index)}
            >
              <input
                type="checkbox"
                className={styles.fileCheck}
                checked={file.checked}
                aria-label={t('files.selectAria', { name: file.name })}
                onClick={(event) => event.stopPropagation()}
                onChange={(event) => toggleFileChecked(index, event.target.checked)}
              />
              <div className={styles.fileItemMain}>
                <Tooltip content={file.path}>
                  <span className={styles.fileName}>{file.name}</span>
                </Tooltip>
                <span className={styles.fileMeta}>{meta}</span>
              </div>
              <Tooltip content={t('files.removeAria', { name: file.name })}>
                <button
                  className="icon-btn"
                  type="button"
                  aria-label={t('files.removeAria', { name: file.name })}
                  onClick={(event) => {
                    event.stopPropagation();
                    removeFile(index);
                  }}
                >
                  ×
                </button>
              </Tooltip>
            </li>
          );
        })}
      </ul>
    </>
  );
}
