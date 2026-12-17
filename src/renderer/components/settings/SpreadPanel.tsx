import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { isSpreadMode } from '../../utils/guards';
import { Panel } from '../common/Panel';
import { SwitchField } from '../common/fields';

export function SpreadPanel() {
  const { t } = useTranslation();
  const { form, updateOption } = useWorkspace();

  return (
    <Panel title={t('settings.spread.title')} subtle>
      <label className="field">
        <span className="field-label">{t('settings.spread.modeLabel')}</span>
        <select
          id="spreadMode"
          className="input"
          value={form.spreadMode}
          onChange={(event) => {
            const value = event.target.value;
            if (isSpreadMode(value)) updateOption({ spreadMode: value });
          }}
        >
          <option value="split">{t('settings.spread.mode.split')}</option>
          <option value="rotate">{t('settings.spread.mode.rotate')}</option>
          <option value="none">{t('settings.spread.mode.none')}</option>
        </select>
      </label>
      <SwitchField
        id="rightToLeft"
        checked={form.rightToLeft}
        onChange={(checked) => updateOption({ rightToLeft: checked })}
        label={t('settings.spread.rightToLeft')}
      />
    </Panel>
  );
}
