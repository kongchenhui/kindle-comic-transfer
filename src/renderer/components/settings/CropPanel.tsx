import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { Panel } from '../common/Panel';
import { RangeField, SwitchField } from '../common/fields';

export function CropPanel() {
  const { t } = useTranslation();
  const { form, updateOption, updateRangeValue, commitPreview } = useWorkspace();

  return (
    <Panel title={t('settings.crop.title')} subtle>
      <SwitchField
        id="cropMargins"
        checked={form.cropMargins}
        onChange={(checked) => updateOption({ cropMargins: checked })}
        label={t('settings.crop.margins')}
      />
      <SwitchField
        id="cropPageNumbers"
        checked={form.cropPageNumbers}
        onChange={(checked) => updateOption({ cropPageNumbers: checked })}
        label={t('settings.crop.pageNumbers')}
      />
      <RangeField
        id="cropPower"
        label={t('settings.crop.power')}
        outputId="cropPowerOut"
        outputValue={Number(form.cropPower).toFixed(1)}
        value={form.cropPower}
        min={0}
        max={3}
        step={0.1}
        onChange={(value) => updateRangeValue({ cropPower: value })}
        onCommit={commitPreview}
      />
    </Panel>
  );
}
