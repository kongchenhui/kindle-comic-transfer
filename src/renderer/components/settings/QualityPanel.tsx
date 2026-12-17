import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { Panel } from '../common/Panel';
import { RangeField, SwitchField } from '../common/fields';

export function QualityPanel() {
  const { t } = useTranslation();
  const { form, updateOption, updateRangeValue, commitPreview } = useWorkspace();

  return (
    <Panel title={t('settings.quality.title')} subtle>
      <SwitchField
        id="grayscale"
        checked={form.grayscale}
        onChange={(checked) => updateOption({ grayscale: checked })}
        label={t('settings.quality.grayscale')}
      />
      <SwitchField
        id="autocontrast"
        checked={form.autocontrast}
        onChange={(checked) => updateOption({ autocontrast: checked })}
        label={t('settings.quality.autocontrast')}
      />
      <SwitchField
        id="autolevel"
        checked={form.autolevel}
        onChange={(checked) => updateOption({ autolevel: checked })}
        label={t('settings.quality.autolevel')}
      />
      <RangeField
        id="gamma"
        label={t('settings.quality.gamma')}
        outputId="gammaOut"
        outputValue={Number(form.gamma).toFixed(1)}
        value={form.gamma}
        min={0.6}
        max={2.4}
        step={0.1}
        onChange={(value) => updateRangeValue({ gamma: value })}
        onCommit={commitPreview}
      />
      <RangeField
        id="jpegQuality"
        label={t('settings.quality.jpegQuality')}
        outputId="qualityOut"
        outputValue={form.jpegQuality}
        value={form.jpegQuality}
        min={50}
        max={95}
        step={1}
        onChange={(value) => updateRangeValue({ jpegQuality: value })}
        onCommit={commitPreview}
      />
    </Panel>
  );
}
