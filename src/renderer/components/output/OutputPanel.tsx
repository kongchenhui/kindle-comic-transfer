import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import type { OutputFormat } from '../../types/kindle';
import { Panel } from '../common/Panel';

const FORMATS = [
  { value: 'kfx', labelKey: 'output.formats.kfx', hintKey: 'output.hints.kfx' },
  { value: 'azw3', labelKey: 'output.formats.azw3', hintKey: 'output.hints.azw3' },
  { value: 'pdf', labelKey: 'output.formats.pdf', hintKey: 'output.hints.pdf' },
] as const satisfies readonly {
  value: OutputFormat;
  labelKey: 'output.formats.kfx' | 'output.formats.azw3' | 'output.formats.pdf';
  hintKey: 'output.hints.kfx' | 'output.hints.azw3' | 'output.hints.pdf';
}[];

export function OutputPanel() {
  const { t } = useTranslation();
  const { form, setFormat, chooseOutputDir } = useWorkspace();
  const activeHint = FORMATS.find((item) => item.value === form.format)?.hintKey ?? 'output.hints.kfx';

  return (
    <Panel title={t('output.panelTitle')}>
      <div
        className="segmented"
        role="radiogroup"
        aria-label={t('output.formatAria')}
      >
        {FORMATS.map((format) => (
          <button
            key={format.value}
            className="seg"
            data-format={format.value}
            role="radio"
            aria-checked={form.format === format.value}
            type="button"
            onClick={() => setFormat(format.value)}
          >
            {t(format.labelKey)}
          </button>
        ))}
      </div>
      <p className="hint" id="formatHint">
        {t(activeHint)}
      </p>
      <label className="field">
        <span className="field-label">{t('output.dirLabel')}</span>
        <div className="input-with-btn">
          <input
            id="outputDir"
            className="input"
            type="text"
            readOnly
            value={form.outputDir}
            placeholder={t('output.dirPlaceholder')}
          />
          <button
            className="btn btn-ghost btn-sm"
            id="btnOutputDir"
            type="button"
            onClick={() => void chooseOutputDir()}
          >
            {t('output.chooseDir')}
          </button>
        </div>
      </label>
    </Panel>
  );
}
