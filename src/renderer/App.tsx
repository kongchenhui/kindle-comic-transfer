import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { ActionBar } from './components/layout/ActionBar';
import { TopBar } from './components/layout/TopBar';
import { ToastHost } from './components/common/ToastHost';
import { DevicePanel } from './components/device/DevicePanel';
import { OutputPanel } from './components/output/OutputPanel';
import { PreviewPanel } from './components/preview/PreviewPanel';
import { CropPanel } from './components/settings/CropPanel';
import { LayoutPanel } from './components/settings/LayoutPanel';
import { QualityPanel } from './components/settings/QualityPanel';
import { ReadingPanel } from './components/settings/ReadingPanel';
import { SpreadPanel } from './components/settings/SpreadPanel';
import { SourcePanel } from './components/source/SourcePanel';
import { useWorkspace } from './features/workspace/WorkspaceProvider';
import { cx } from './utils/cx';
import styles from './App.module.less';

export function App() {
  const { form } = useWorkspace();
  const { t, i18n } = useTranslation();

  // 语言状态由表单保存（并写入 settings.json）；这里同步 i18next 与文档元数据。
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
      <TopBar />
      <div className={styles.body}>
        <aside className={styles.sidebar}>
          <SourcePanel />
          <DevicePanel />
          <OutputPanel />
        </aside>
        <PreviewPanel />
        <aside className={cx(styles.sidebar, styles.sidebarRight)}>
          <LayoutPanel />
          <CropPanel />
          <SpreadPanel />
          <QualityPanel />
          <ReadingPanel />
        </aside>
      </div>
      <ActionBar />
      <ToastHost />
    </div>
  );
}
