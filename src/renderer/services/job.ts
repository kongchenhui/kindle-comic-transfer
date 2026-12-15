// 由当前表单与文件构造 sidecar 的 ConvertJob，保持与重构前 currentJob() 完全相同的字段。
import type { ConversionJob, ProbeResult } from '../types/kindle';
import type { FormState } from '../types/form';
import { basename } from '../utils/format';

export interface JobSourceFile {
  path: string;
  probe: ProbeResult;
}

export function buildConversionJob(file: JobSourceFile, form: FormState): ConversionJob {
  const ext = form.format;
  const outDir = form.outputDir || file.path.replace(/[\\/][^\\/]*$/, '');
  const stem = basename(file.path).replace(/\.[^.]+$/, '');
  const probe = file.probe.ok ? file.probe : null;

  return {
    input_path: file.path,
    output_path: `${outDir}/${stem}.${ext}`,
    output_format: ext,
    device: form.device,
    custom_width: form.device === 'custom' ? Number(form.customWidth) : 0,
    custom_height: form.device === 'custom' ? Number(form.customHeight) : 0,
    title: probe?.title || stem,
    author: probe?.author || '',
    right_to_left: form.rightToLeft,
    fit_mode: form.fitMode,
    upscale: form.upscale,
    margin_px: Number(form.marginPx),
    spread_mode: form.spreadMode,
    crop_margins: form.cropMargins,
    crop_page_numbers: form.cropPageNumbers,
    crop_power: Number(form.cropPower),
    grayscale: form.grayscale,
    autocontrast: form.autocontrast,
    autolevel: form.autolevel,
    gamma: Number(form.gamma),
    jpeg_quality: Number(form.jpegQuality),
    virtual_panels: ext === 'kfx' ? form.virtualPanels : 'off',
  };
}

export function previewCacheKey(job: ConversionJob, page: number): string {
  return JSON.stringify([job, page]);
}
