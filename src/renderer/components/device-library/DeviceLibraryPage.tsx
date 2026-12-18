import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import {
  deviceLibraryErrorKey,
  useDeviceLibrary,
} from '../../features/device-library/DeviceLibraryProvider';
import { useRawTransfer } from '../../features/raw-transfer/RawTransferProvider';
import type { DeviceBook } from '../../types/kindle';
import { cx } from '../../utils/cx';
import { formatDateTime, formatSize } from '../../utils/format';
import { ConfirmDialog } from '../common/ConfirmDialog';
import { RefreshIcon, TrashIcon } from '../common/icons';
import { Tooltip } from '../common/Tooltip';
import { RawTransferPanel } from '../raw-transfer/RawTransferPanel';
import styles from './DeviceLibraryPage.module.less';

type SortKey = 'name' | 'size' | 'modified' | 'format';


export function DeviceLibraryPage() {
  const { t, i18n } = useTranslation();
  const { queue, lastTransferAt, detectDevice, deviceStatus } = useWorkspace();
  const { transferring: rawTransferring } = useRawTransfer();
  const {
    device,
    books,
    total,
    totalSize,
    truncated,
    scannedAt,
    loading,
    loaded,
    deleting,
    error,
    needsRefresh,
    refresh,
    deleteBooks,
  } = useDeviceLibrary();

  const [search, setSearch] = useState('');
  const [formatFilter, setFormatFilter] = useState('all');
  const [sort, setSort] = useState<SortKey>('name');
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmOpen, setConfirmOpen] = useState(false);
  const selectAllRef = useRef<HTMLInputElement>(null);
  const initialLoadRef = useRef(false);

  // 设备页的列表结果就是当前连接状态；同步顶栏。它是被动检测，不会打开 MTP 会话。
  useEffect(() => {
    if (loaded) void detectDevice();
  }, [device, detectDevice, loaded]);

  // 新快照或刷新后，旧选择自然失效。
  useEffect(() => {
    setSelected(new Set());
  }, [scannedAt]);

  const transferActive =
    queue.some((item) => item.status === 'transferring') || rawTransferring;
  const stale = needsRefresh || (scannedAt !== null && lastTransferAt > scannedAt);
  const busy = loading || deleting || transferActive;
  const hasDevice = device !== null;
  const showInitialLoading = loading && !hasDevice;
  const connected = deviceStatus.dot === 'dot connected';

  // 进入页面先扫描一次；之后只要快照过期（例如原始数据直传完成），
  // 或顶栏已检测到设备而本页还没有快照，就自动刷新。
  useEffect(() => {
    if (transferActive) return;
    if (!initialLoadRef.current) {
      initialLoadRef.current = true;
      void refresh();
      return;
    }
    if (stale || (!hasDevice && connected)) void refresh();
  }, [connected, hasDevice, refresh, stale, transferActive]);

  const formats = useMemo(
    () =>
      [...new Set(books.map((book) => book.format))].sort((a, b) =>
        a.localeCompare(b, i18n.language),
      ),
    [books, i18n.language],
  );

  const filtered = useMemo(() => {
    const query = search.trim().toLocaleLowerCase(i18n.language);
    return books.filter((book) => {
      if (formatFilter !== 'all' && book.format !== formatFilter) return false;
      if (!query) return true;
      return (
        book.name.toLocaleLowerCase(i18n.language).includes(query) ||
        book.location.toLocaleLowerCase(i18n.language).includes(query)
      );
    });
  }, [books, formatFilter, i18n.language, search]);

  const sorted = useMemo(() => {
    const collator = new Intl.Collator(i18n.language, { numeric: true, sensitivity: 'base' });
    return [...filtered].sort((a, b) => {
      switch (sort) {
        case 'size':
          return b.size - a.size || collator.compare(a.name, b.name);
        case 'modified':
          if (a.modified === null && b.modified === null) return collator.compare(a.name, b.name);
          if (a.modified === null) return 1;
          if (b.modified === null) return -1;
          return b.modified - a.modified || collator.compare(a.name, b.name);
        case 'format':
          return (
            a.format.localeCompare(b.format, i18n.language) ||
            collator.compare(a.name, b.name)
          );
        default:
          return (
            collator.compare(a.name, b.name) ||
            collator.compare(a.location, b.location)
          );
      }
    });
  }, [filtered, i18n.language, sort]);

  const allVisibleSelected =
    sorted.length > 0 && sorted.every((book) => selected.has(book.id));
  const partiallySelected = selected.size > 0 && !allVisibleSelected;

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = partiallySelected;
    }
  }, [partiallySelected]);

  const selectedBooks = books.filter((book) => selected.has(book.id));
  const errorKey = error ? deviceLibraryErrorKey(error.code) : null;
  const filtersActive = search.trim() !== '' || formatFilter !== 'all';

  const updateFilter = (next: { search?: string; format?: string }) => {
    if (next.search !== undefined) setSearch(next.search);
    if (next.format !== undefined) setFormatFilter(next.format);
    setSelected(new Set());
  };

  const clearFilters = () => {
    setSearch('');
    setFormatFilter('all');
    setSelected(new Set());
  };

  const toggleBook = (id: string, checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  const toggleAllVisible = (checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      for (const book of sorted) {
        if (checked) next.add(book.id);
        else next.delete(book.id);
      }
      return next;
    });
  };

  const handleRefresh = async () => {
    setSelected(new Set());
    await refresh();
  };

  const handleDelete = async () => {
    if (selected.size === 0) return;
    const outcome = await deleteBooks([...selected]);
    if (outcome.ok) {
      const removed = new Set([...outcome.deleted, ...outcome.gone]);
      setSelected((current) => new Set([...current].filter((id) => !removed.has(id))));
    }
    setConfirmOpen(false);
  };

  const renderBookMeta = (book: DeviceBook) =>
    book.modified === null ? '—' : formatDateTime(book.modified, i18n.language);

  return (
    <main className={styles.page} aria-busy={showInitialLoading || deleting}>
      <div className={styles.inner}>
        <header className={styles.pageHeader}>
          <div className={styles.heading}>
            <h1 className={styles.title}>{t('library.title')}</h1>
            <p className={styles.subtitle}>
              {hasDevice
                ? t('library.deviceLine', {
                    name: device.name,
                    kind: t(
                      device.kind === 'mounted'
                        ? 'library.kind.mounted'
                        : 'library.kind.mtp',
                    ),
                  })
                : t('library.subtitle')}
            </p>
          </div>
          <button
            className="btn btn-ghost"
            type="button"
            disabled={busy}
            onClick={() => void handleRefresh()}
          >
            <RefreshIcon />
            {loading ? t('library.refreshing') : t('library.refresh')}
          </button>
        </header>

        <div className={styles.layout}>
          <div className={styles.booksColumn}>
        {transferActive ? (
          <p className={cx(styles.banner, styles.info)} role="status">
            {t('library.transferHint')}
          </p>
        ) : null}
        {stale && hasDevice && !loading && !transferActive ? (
          <p className={cx(styles.banner, styles.warning)} role="status">
            {t('library.stale')}
          </p>
        ) : null}
        {truncated ? (
          <p className={cx(styles.banner, styles.info)} role="status">
            {t('library.truncated', { count: books.length, total })}
          </p>
        ) : null}
        {error && hasDevice ? (
          <p className={styles.banner} role="alert">
            {t(errorKey ?? 'library.errors.unknown')}
            {error.detail ? <span className={styles.detail}> {error.detail}</span> : null}
          </p>
        ) : null}

        {showInitialLoading ? (
          <div className={styles.state} role="status">
            <p>{t('library.loading')}</p>
          </div>
        ) : null}

        {loaded && !loading && !hasDevice ? (
          <div className={styles.state}>
            <h2>{t('library.noDevice')}</h2>
            <p>
              {error
                ? t(errorKey ?? 'library.errors.unknown')
                : t('library.noDeviceHint')}
            </p>
            {error?.detail ? <p className={styles.detail}>{error.detail}</p> : null}
            <button
              className="btn btn-primary"
              type="button"
              disabled={busy}
              onClick={() => void handleRefresh()}
            >
              {t('library.scanAgain')}
            </button>
          </div>
        ) : null}

        {hasDevice && loaded && !showInitialLoading ? (
          <>
            <div className={styles.libraryCard}>
            <div className={styles.libraryControls}>
            <section className={styles.summary} aria-label={t('library.summaryAria')}>
              <div>
                <p className={styles.summaryValue}>
                  {t('library.total', { count: total, size: formatSize(totalSize) })}
                </p>
                {scannedAt !== null ? (
                  <p className={styles.summaryMeta}>
                    {t('library.scannedAt', {
                      time: formatDateTime(scannedAt, i18n.language),
                    })}
                  </p>
                ) : null}
              </div>
            </section>

            <div className={styles.toolbar}>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>{t('library.searchLabel')}</span>
                <input
                  className="input"
                  type="search"
                  value={search}
                  placeholder={t('library.searchPlaceholder')}
                  disabled={books.length === 0}
                  onChange={(event) => updateFilter({ search: event.target.value })}
                />
              </label>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>{t('library.formatLabel')}</span>
                <select
                  className="input"
                  value={formatFilter}
                  disabled={books.length === 0}
                  onChange={(event) => updateFilter({ format: event.target.value })}
                >
                  <option value="all">{t('library.allFormats')}</option>
                  {formats.map((format) => (
                    <option key={format} value={format}>
                      {format.toUpperCase()}
                    </option>
                  ))}
                </select>
              </label>
              <label className={styles.field}>
                <span className={styles.fieldLabel}>{t('library.sortLabel')}</span>
                <select
                  className="input"
                  value={sort}
                  disabled={books.length === 0}
                  onChange={(event) => setSort(event.target.value as SortKey)}
                >
                  <option value="name">{t('library.sort.name')}</option>
                  <option value="size">{t('library.sort.size')}</option>
                  <option value="modified">{t('library.sort.modified')}</option>
                  <option value="format">{t('library.sort.format')}</option>
                </select>
              </label>
            </div>

            {books.length > 0 ? (
              <div className={styles.selectionBar}>
                <label className={cx('switch', 'switch-sm', styles.selectAll)}>
                  <input
                    ref={selectAllRef}
                    type="checkbox"
                    checked={allVisibleSelected}
                    disabled={sorted.length === 0}
                    onChange={(event) => toggleAllVisible(event.target.checked)}
                  />
                  <span>{t('library.selectAll')}</span>
                </label>
                <span className={styles.selectionCount} aria-live="polite">
                  {t('library.selected', { count: selected.size })}
                </span>
                <button
                  className="btn btn-danger btn-sm"
                  type="button"
                  disabled={selected.size === 0 || busy || stale || loading}
                  onClick={() => setConfirmOpen(true)}
                >
                  <TrashIcon />
                  {t('library.deleteSelected')}
                </button>
              </div>
            ) : null}
            </div>

            {books.length === 0 ? (
              <div className={cx(styles.state, styles.libraryState)}>
                <h2>{t('library.empty')}</h2>
                <p>{t('library.emptyHint')}</p>
              </div>
            ) : sorted.length === 0 ? (
                  <div className={cx(styles.state, styles.libraryState)}>
                    <h2>{t('library.noMatches')}</h2>
                    <p>{t('library.noMatchesHint')}</p>
                    {filtersActive ? (
                      <button className="btn btn-ghost" type="button" onClick={clearFilters}>
                        {t('library.clearFilters')}
                      </button>
                    ) : null}
                  </div>
                ) : (
                  <div className={styles.tableWrap}>
                    <table className={styles.table}>
                      <thead>
                        <tr>
                          <th className={styles.checkCell}>
                            <span className={styles.srOnly}>{t('library.columns.select')}</span>
                          </th>
                          <th>{t('library.columns.name')}</th>
                          <th>{t('library.columns.format')}</th>
                          <th>{t('library.columns.size')}</th>
                          <th>{t('library.columns.modified')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {sorted.map((book) => {
                          const checked = selected.has(book.id);
                          return (
                            <tr key={book.id} className={checked ? styles.selectedRow : undefined}>
                              <td className={styles.checkCell}>
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  aria-label={t('library.selectBookAria', { name: book.name })}
                                  onChange={(event) => toggleBook(book.id, event.target.checked)}
                                />
                              </td>
                              <td className={styles.nameCell}>
                                <Tooltip content={book.name}>
                                  <span className={styles.bookName}>{book.name}</span>
                                </Tooltip>
                                <Tooltip content={book.location}>
                                  <span className={styles.location}>{book.location}</span>
                                </Tooltip>
                              </td>
                              <td>
                                <span className={styles.format}>{book.format.toUpperCase()}</span>
                              </td>
                              <td className={styles.size}>{formatSize(book.size)}</td>
                              <td className={styles.modified}>{renderBookMeta(book)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
            </div>
          </>
        ) : null}
          </div>

          <aside className={styles.transferColumn}>
            <RawTransferPanel />
          </aside>
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title={t('library.deleteTitle', { count: selectedBooks.length })}
        confirmLabel={t('library.confirmDelete', { count: selectedBooks.length })}
        busy={deleting}
        busyLabel={t('library.deleting')}
        danger
        onConfirm={() => void handleDelete()}
        onCancel={() => setConfirmOpen(false)}
      >
        <p>{t('library.deleteBody')}</p>
        <ul className={styles.confirmList}>
          {selectedBooks.slice(0, 6).map((book) => (
            <li key={book.id}>
              {book.name}
              <span className={styles.confirmLocation}>{book.location}</span>
            </li>
          ))}
        </ul>
        {selectedBooks.length > 6 ? (
          <p className={styles.confirmMore}>
            {t('library.deleteMore', { count: selectedBooks.length - 6 })}
          </p>
        ) : null}
        <p className={styles.confirmNote}>{t('library.deleteNote')}</p>
      </ConfirmDialog>
    </main>
  );
}
