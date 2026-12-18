import { useState, type DragEvent, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useRawTransfer } from '../../features/raw-transfer/RawTransferProvider';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { cx } from '../../utils/cx';
import { formatSize } from '../../utils/format';
import { UploadIcon } from '../common/icons';
import { Tooltip } from '../common/Tooltip';
import styles from './RawTransferPanel.module.less';

/** Electron 的 File 对象在运行时带有 path 字段，DOM 类型里没有。 */
type FileWithPath = File & { path?: string };

function formatLabel(name: string, fallback: string): string {
  const dot = name.lastIndexOf('.');
  if (dot <= 0 || dot === name.length - 1) return fallback;
  return name.slice(dot + 1).toUpperCase();
}

/** 设备书籍页右侧常驻的原始数据直传面板：只复制用户选中的文件，不做转换。 */
export function RawTransferPanel() {
  const { t } = useTranslation();
  const { deviceStatus } = useWorkspace();
  const {
    files,
    totalSize,
    transferring,
    progress,
    lastError,
    addPaths,
    pickFiles,
    removeFile,
    clearFiles,
    startTransfer,
  } = useRawTransfer();
  const [dragging, setDragging] = useState(false);

  const connected = deviceStatus.dot === 'dot connected';
  const detecting = deviceStatus.message.key === 'deviceStatus.detecting';
  const progressPercent = Math.min(100, Math.max(0, progress?.percent ?? 0));

  const handlePick = () => {
    if (!transferring) void pickFiles();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    handlePick();
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    if (transferring) return;
    const paths = Array.from(event.dataTransfer.files)
      .map((file) => (file as FileWithPath).path)
      .filter((path): path is string => Boolean(path));
    if (paths.length > 0) void addPaths(paths);
  };

  const progressFile = progress?.file
    ? t('raw.transferringFile', {
        file: progress.file,
        current: progress.index + 1,
        total: progress.total || files.length,
      })
    : t('raw.transferring');

  return (
    <section className={styles.panel} aria-label={t('raw.title')}>
      <header className={styles.panelHeader}>
        <h2 className={styles.panelTitle}>{t('raw.title')}</h2>
        <p className={styles.subtitle}>{t('raw.subtitle')}</p>
      </header>

      {!connected && !detecting ? (
        <p className={cx(styles.banner, styles.warning)} role="status">
          {t('raw.noDevice')}
        </p>
      ) : null}
      {lastError !== null && !transferring ? (
        <p className={styles.banner} role="alert">
          {t('raw.lastError', { error: lastError || t('raw.unknownError') })}
        </p>
      ) : null}

      <div
        className={cx(
          styles.dropzone,
          files.length > 0 && styles.compact,
          dragging && styles.dragover,
        )}
        tabIndex={transferring ? -1 : 0}
        role="button"
        aria-disabled={transferring}
        aria-label={t('raw.dropAria')}
        onClick={handlePick}
        onKeyDown={handleKeyDown}
        onDragOver={(event) => {
          event.preventDefault();
          if (!transferring) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <UploadIcon />
        <p className={styles.dropzoneMain}>
          {t(files.length > 0 ? 'raw.dropCompact' : 'raw.dropMain')}
        </p>
        <p className={styles.dropzoneHint}>{t('raw.dropHint')}</p>
      </div>

      <div className={styles.toolbar}>
        <div className={styles.toolbarMeta}>
          <span className={styles.summary} aria-live="polite">
            {t('raw.total', { count: files.length, size: formatSize(totalSize) })}
          </span>
          <button
            className="btn btn-ghost btn-sm"
            type="button"
            disabled={files.length === 0 || transferring}
            onClick={clearFiles}
          >
            {t('raw.clear')}
          </button>
        </div>
        <div className={styles.toolbarActions}>
          <button
            className="btn btn-ghost"
            type="button"
            disabled={transferring}
            onClick={handlePick}
          >
            {t('raw.addFiles')}
          </button>
          <button
            className="btn btn-primary"
            type="button"
            disabled={!connected || files.length === 0 || transferring}
            onClick={() => void startTransfer()}
          >
            {transferring ? t('raw.transferringButton') : t('raw.start')}
          </button>
        </div>
      </div>

      {transferring ? (
        <div className={styles.transferStatus} role="status" aria-live="polite">
          <div className={styles.transferLine}>
            <span className={styles.transferFile}>{progressFile}</span>
            <span className={styles.transferPercent}>
              {Math.round(progressPercent)}%
            </span>
          </div>
          <div
            className={styles.progress}
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(progressPercent)}
          >
            <div
              className={styles.progressBar}
              style={{ width: `${progressPercent}%` }}
            />
          </div>
        </div>
      ) : null}

      {files.length === 0 ? (
        <div className={styles.emptyState}>
          <p className={styles.emptyTitle}>{t('raw.empty')}</p>
          <p>{t('raw.emptyHint')}</p>
        </div>
      ) : (
        <ul className={styles.fileList} aria-label={t('raw.listAria')}>
          {files.map((file) => (
            <li key={file.path} className={styles.fileItem}>
              <span className={styles.fileBadge}>
                {formatLabel(file.name, t('raw.unknownFormat'))}
              </span>
              <div className={styles.fileMain}>
                <Tooltip content={file.name}>
                  <span className={styles.fileName}>{file.name}</span>
                </Tooltip>
                <div className={styles.fileMeta}>
                  <span className={styles.fileSize}>{formatSize(file.size)}</span>
                  <Tooltip content={file.path}>
                    <span className={styles.filePath}>{file.path}</span>
                  </Tooltip>
                </div>
              </div>
              <Tooltip content={t('raw.removeFile')}>
                <button
                  className="icon-btn"
                  type="button"
                  disabled={transferring}
                  aria-label={t('raw.removeFileAria', { name: file.name })}
                  onClick={() => removeFile(file.path)}
                >
                  ×
                </button>
              </Tooltip>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
