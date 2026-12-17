import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { isVirtualPanelsMode } from '../../utils/guards';
import { Panel } from '../common/Panel';

export function ReadingPanel() {
  const { t } = useTranslation();
  const { form, updateOption } = useWorkspace();
  const isKfx = form.format === 'kfx';

  return (
    <Panel title={t('settings.reading.title')} subtle>
      <label className="field">
        <span className="field-label">{t('settings.reading.virtualPanels')}</span>
        <select
          id="virtualPanels"
          className="input"
          value={form.virtualPanels}
          disabled={!isKfx}
          onChange={(event) => {
            const value = event.target.value;
            if (isVirtualPanelsMode(value)) updateOption({ virtualPanels: value });
          }}
        >
          <option value="off">{t('settings.reading.modes.off')}</option>
          <option value="horizontal">{t('settings.reading.modes.horizontal')}</option>
          <option value="vertical">{t('settings.reading.modes.vertical')}</option>
        </select>
      </label>
      <p className="hint" id="panelHint">
        {isKfx
          ? t('settings.reading.hintKfx')
          : t('settings.reading.hintUnsupported', { format: form.format.toUpperCase() })}
      </p>
    </Panel>
  );
}
