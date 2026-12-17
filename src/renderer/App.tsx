import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActionBar } from './components/layout/ActionBar';
import { TopBar, type AppView } from './components/layout/TopBar';
import { ToastHost } from './components/common/ToastHost';
import { DeviceLibraryPage } from './components/device-library/DeviceLibraryPage';
import { DevicePanel } from './components/device/DevicePanel';
import { OutputPanel } from './components/output/OutputPanel';
import { PreviewPanel } from './components/preview/PreviewPanel';
import { InspectorPanel } from './components/settings/InspectorPanel';
import { SourcePanel } from './components/source/SourcePanel';
import { useWorkspace } from './features/workspace/WorkspaceProvider';
import { cx } from './utils/cx';
import styles from './App.module.less';

export function App() {
  const { form } = useWorkspace();
  const { t, i18n } = useTranslation();
  const [view, setView] = useState<AppView>('convert');

  // 语言状态保存在表单中（来自独立设置窗口的广播）；这里同步 i18next 与文档元数据。
  useEffect(() => {
    document.documentElement.lang = form.language;
    if (i18n.language !== form.language) {
      void i18n.changeLanguage(form.language);
    }
  }, [form.language, i18n]);

  useEffect(() => {
    document.title = t('app.title');
  }, [t, form.language]);

  return (
    <div className={styles.app}>
      <TopBar view={view} onViewChange={setView} />
      <div
        className={styles.viewPanel}
        id="view-panel-convert"
        role="tabpanel"
        aria-labelledby="view-tab-convert"
        hidden={view !== 'convert'}
      >
        <div className={styles.body}>
          <aside className={styles.sidebar}>
            <SourcePanel />
            <DevicePanel />
            <OutputPanel />
          </aside>
          <PreviewPanel />
          <aside className={cx(styles.sidebar, styles.sidebarRight, styles.inspector)}>
            <InspectorPanel />
          </aside>
        </div>
        <ActionBar />
      </div>
      <div
        className={styles.viewPanel}
        id="view-panel-library"
        role="tabpanel"
        aria-labelledby="view-tab-library"
        hidden={view !== 'library'}
      >
        {view === 'library' ? <DeviceLibraryPage /> : null}
      </div>
      <ToastHost />
    </div>
  );
}
