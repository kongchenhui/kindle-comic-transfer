import './styles/index.less';
import { createRoot } from 'react-dom/client';
import { I18nextProvider } from 'react-i18next';
import i18n from './i18n';
import { SettingsWindow } from './components/settings-window/SettingsWindow';

const container = document.getElementById('root');
if (!container) {
  throw new Error('Root element #root not found');
}

createRoot(container).render(
  <I18nextProvider i18n={i18n}>
    <SettingsWindow />
  </I18nextProvider>,
);
