import { useState, type DragEvent, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { cx } from '../../utils/cx';
import { UploadIcon } from '../common/icons';
import styles from './SourcePanel.module.less';

/** Electron 的 File 对象在运行时带有 path 字段，DOM 类型里没有。 */
type FileWithPath = File & { path?: string };

interface DropzoneProps {
  compact?: boolean;
}

export function Dropzone({ compact = false }: DropzoneProps) {
  const { t } = useTranslation();
  const { pickAndAddFiles, addFiles } = useWorkspace();
  const [dragging, setDragging] = useState(false);

  const pick = () => {
    void pickAndAddFiles();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      pick();
    }
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(true);
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    const paths = Array.from(event.dataTransfer.files)
      .map((file) => (file as FileWithPath).path)
      .filter((path): path is string => Boolean(path));
    if (paths.length > 0) void addFiles(paths);
  };

  return (
    <div
      className={cx(styles.dropzone, compact && styles.compact, dragging && styles.dragover)}
      id="dropzone"
      tabIndex={0}
      role="button"
      aria-label={t('source.dropzoneAria')}
      onClick={pick}
      onKeyDown={handleKeyDown}
      onDragOver={handleDragOver}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
    >
      <UploadIcon />
      <p className={styles.dropzoneMain}>{t(compact ? 'source.dropzoneCompact' : 'source.dropzoneMain')}</p>
      <p className={styles.dropzoneHint}>{t('source.dropzoneHint')}</p>
    </div>
  );
}
