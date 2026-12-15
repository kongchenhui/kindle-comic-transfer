import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import type { PreviewView } from '../../types/kindle';
import { cx } from '../../utils/cx';
import { formatSize } from '../../utils/format';
import { formatCropReason } from '../../utils/preview';
import { EmptyPreviewIcon } from '../common/icons';
import styles from './PreviewPanel.module.less';

const VIEWS = [
  { value: 'split', labelKey: 'preview.tabs.split' },
  { value: 'source', labelKey: 'preview.tabs.source' },
  { value: 'result', labelKey: 'preview.tabs.result' },
] as const satisfies readonly { value: PreviewView; labelKey: 'preview.tabs.split' | 'preview.tabs.source' | 'preview.tabs.result' }[];

export function PreviewPanel() {
  const { t } = useTranslation();
  const {
    form,
    files,
    activeFile,
    activePage,
    preview,
    setView,
    previousPage,
    nextPage,
  } = useWorkspace();

  const activeSource = files[activeFile];
  const pageCount = activeSource && activeSource.probe.ok ? activeSource.probe.pages : 0;
  const pageIndicator = activeSource && activeSource.probe.ok ? `${activePage + 1} / ${pageCount}` : '—';

  const first = preview?.results[0];
  const sourceImage = preview?.source;
  const hasPreview = preview !== null;
  const singleView = form.view !== 'split';

  let previewInfo = '';
  if (preview && first) {
    const layout = first.layout;
    const coverage =
      ((layout.content[0] * layout.content[1]) / (layout.canvas[0] * layout.canvas[1])) * 100;
    const parts = [
      t('preview.info.canvas', { width: layout.canvas[0], height: layout.canvas[1] }),
      t('preview.info.content', { width: layout.content[0], height: layout.content[1] }),
      t('preview.info.offset', { x: layout.offset[0], y: layout.offset[1] }),
      t('preview.info.coverage', { percent: coverage.toFixed(0) }),
      t('preview.info.scale', { scale: layout.scale.toFixed(2) }),
      layout.mode === 'fill' ? t('preview.info.modeFill') : t('preview.info.modeContain'),
    ];
    if (first.crop) parts.push(formatCropReason(first.crop, t));
    previewInfo = parts.join('  ·  ');
  }

  return (
    <main className={styles.main}>
      <div className={styles.previewHeader}>
        <div className={styles.previewTabs} role="tablist">
          {VIEWS.map((view) => (
            <button
              key={view.value}
              className={styles.tab}
              data-view={view.value}
              role="tab"
              aria-selected={form.view === view.value}
              type="button"
              onClick={() => setView(view.value)}
            >
              {t(view.labelKey)}
            </button>
          ))}
        </div>
        <div className={styles.previewNav}>
          <button
            className="btn btn-ghost"
            id="btnPrev"
            type="button"
            aria-label={t('preview.prevPage')}
            onClick={previousPage}
          >
            ‹
          </button>
          <span className={styles.pageIndicator} id="pageIndicator">
            {pageIndicator}
          </span>
          <button
            className="btn btn-ghost"
            id="btnNext"
            type="button"
            aria-label={t('preview.nextPage')}
            onClick={nextPage}
          >
            ›
          </button>
        </div>
      </div>

      <div className={styles.previewStage} id="previewStage">
        <div className={styles.emptyState} id="previewEmpty" hidden={hasPreview}>
          <EmptyPreviewIcon />
          <p>{t('preview.empty')}</p>
        </div>
        <div
          className={cx(styles.previewGrid, singleView && styles.single)}
          id="previewGrid"
          hidden={!hasPreview}
        >
          <figure
            className={styles.previewCard}
            id="cardSource"
            hidden={form.view === 'result'}
          >
            <figcaption>{t('preview.sourceCaption')}</figcaption>
            <div className={styles.previewFrame}>
              <img
                id="imgSource"
                src={sourceImage?.data_url}
                alt={
                  sourceImage
                    ? t('preview.sourceAltNamed', { name: sourceImage.name })
                    : t('preview.sourceAlt')
                }
              />
            </div>
            <p className={styles.previewMeta} id="metaSource">
              {sourceImage
                ? t('preview.sourceMeta', {
                    name: sourceImage.name,
                    width: sourceImage.size[0],
                    height: sourceImage.size[1],
                  })
                : ''}
            </p>
          </figure>
          <figure
            className={styles.previewCard}
            id="cardResult"
            hidden={form.view === 'source'}
          >
            <figcaption>
              {t('preview.resultCaption')}{' '}
              <span className={styles.badge} id="resultBadge">
                {preview && preview.results.length > 1
                  ? t('preview.spreadBadge', { count: preview.results.length })
                  : ''}
              </span>
            </figcaption>
            <div className={styles.previewFrame}>
              <img
                id="imgResult"
                src={first?.data_url}
                alt={
                  preview
                    ? t('preview.resultAltPage', { page: preview.source.index + 1 })
                    : t('preview.resultAlt')
                }
              />
            </div>
            <p className={styles.previewMeta} id="metaResult">
              {first
                ? t('preview.resultMeta', {
                    width: first.width,
                    height: first.height,
                    format: first.format,
                    size: formatSize(first.size),
                  })
                : ''}
            </p>
          </figure>
        </div>
      </div>

      <div className={styles.previewInfo} id="previewInfo" aria-live="polite">
        {previewInfo}
      </div>
    </main>
  );
}
