import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { isFitMode } from '../../utils/guards';
import { Panel } from '../common/Panel';
import { RangeField, SwitchField } from '../common/fields';

export function LayoutPanel() {
  const { t } = useTranslation();
  const { form, updateOption, updateRangeValue, commitPreview } = useWorkspace();

  return (
    <Panel title={t('settings.layout.title')} subtle>
      <label className="field">
        <span className="field-label">{t('settings.layout.fitLabel')}</span>
        <select
          id="fitMode"
          className="input"
          value={form.fitMode}
          onChange={(event) => {
            const value = event.target.value;
            if (isFitMode(value)) updateOption({ fitMode: value });
          }}
        >
          <option value="auto">{t('settings.layout.fit.auto')}</option>
          <option value="contain">{t('settings.layout.fit.contain')}</option>
          <option value="fill">{t('settings.layout.fit.fill')}</option>
          <option value="stretch">{t('settings.layout.fit.stretch')}</option>
        </select>
      </label>
      <SwitchField
        id="upscale"
        checked={form.upscale}
        onChange={(checked) => updateOption({ upscale: checked })}
        label={t('settings.layout.upscale')}
      />
      <RangeField
        id="marginPx"
        label={t('settings.layout.marginLabel')}
        outputId="marginOut"
        outputValue={form.marginPx}
        unit={t('settings.layout.marginUnit')}
        value={form.marginPx}
        min={0}
        max={120}
        step={4}
        onChange={(value) => updateRangeValue({ marginPx: value })}
        onCommit={commitPreview}
      />
    </Panel>
  );
}
