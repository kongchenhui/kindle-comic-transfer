import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { Panel } from '../common/Panel';

export function DevicePanel() {
  const { t } = useTranslation();
  const { devices, form, setDevice, setCustomSize } = useWorkspace();

  const device = devices.find((item) => item.key === form.device);
  const info = device
    ? [
        t('device.info', { width: device.width, height: device.height, ppi: device.ppi }),
        ...(device.color ? [t('device.colorNote')] : []),
        device.mtp ? t('device.mtpNote') : t('device.storageNote'),
      ].join(' · ')
    : t('device.customInfo');

  return (
    <Panel title={t('device.panelTitle')}>
      <label className="field">
        <span className="field-label">{t('device.model')}</span>
        <select
          id="deviceSelect"
          className="input"
          value={form.device}
          onChange={(event) => setDevice(event.target.value)}
        >
          {devices.map((item) => (
            <option key={item.key} value={item.key}>
              {item.name}
            </option>
          ))}
          <option value="custom">{t('device.custom')}</option>
        </select>
      </label>
      <div
        className="field-row"
        id="customRes"
        hidden={form.device !== 'custom'}
      >
        <label className="field">
          <span className="field-label">{t('device.width')}</span>
          <input
            id="customW"
            className="input"
            type="number"
            min={100}
            max={4000}
            value={form.customWidth}
            onChange={(event) => setCustomSize('customWidth', event.target.value)}
          />
        </label>
        <label className="field">
          <span className="field-label">{t('device.height')}</span>
          <input
            id="customH"
            className="input"
            type="number"
            min={100}
            max={4000}
            value={form.customHeight}
            onChange={(event) => setCustomSize('customHeight', event.target.value)}
          />
        </label>
      </div>
      <p className="hint" id="deviceInfo">
        {info}
      </p>
    </Panel>
  );
}
