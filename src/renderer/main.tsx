import './styles/index.less';
import { createRoot } from 'react-dom/client';
import { I18nextProvider } from 'react-i18next';
import i18n from './i18n';
import { App } from './App';
import { ToastProvider } from './components/common/ToastProvider';
import { DeviceLibraryProvider } from './features/device-library/DeviceLibraryProvider';
import { RawTransferProvider } from './features/raw-transfer/RawTransferProvider';
import { WorkspaceProvider } from './features/workspace/WorkspaceProvider';

const container = document.getElementById('root');
if (!container) {
  throw new Error('Root element #root not found');
}

createRoot(container).render(
  <I18nextProvider i18n={i18n}>
    <ToastProvider>
      <WorkspaceProvider>
        <RawTransferProvider>
          <DeviceLibraryProvider>
            <App />
          </DeviceLibraryProvider>
        </RawTransferProvider>
      </WorkspaceProvider>
    </ToastProvider>
  </I18nextProvider>,
);
