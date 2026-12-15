// 表单 <-> settings.json 的转换与加载校验。
import type {
  DevicePreset,
  RendererSettings,
  SettingsLoadResult,
} from '../types/kindle';
import type { FormState } from '../types/form';
import {
  isFitMode,
  isLanguageCode,
  isOutputFormat,
  isPreviewView,
  isSpreadMode,
  isThemeName,
  isVirtualPanelsMode,
} from '../utils/guards';

export const DEFAULT_FORM: FormState = {
  device: 'kpw6',
  customWidth: '1272',
  customHeight: '1696',
  format: 'kfx',
  outputDir: '',
  rightToLeft: true,
  fitMode: 'auto',
  upscale: true,
  marginPx: '0',
  spreadMode: 'split',
  cropMargins: true,
  cropPageNumbers: true,
  cropPower: '1',
  grayscale: true,
  autocontrast: true,
  autolevel: false,
  gamma: '1',
  jpegQuality: '85',
  virtualPanels: 'off',
  autoTransfer: true,
  view: 'split',
  language: 'zh-CN',
  theme: 'dark',
};

/** 表单 -> 持久化设置；数值规则与原来 collectSettings() 一致（见原实现）。 */
export function toRendererSettings(form: FormState): RendererSettings {
  return {
    device: form.device,
    customWidth: Number(form.customWidth) || 1272,
    customHeight: Number(form.customHeight) || 1696,
    format: form.format,
    outputDir: form.outputDir,
    rightToLeft: form.rightToLeft,
    fitMode: form.fitMode,
    upscale: form.upscale,
    marginPx: Number(form.marginPx),
    spreadMode: form.spreadMode,
    cropMargins: form.cropMargins,
    cropPageNumbers: form.cropPageNumbers,
    cropPower: Number(form.cropPower),
    grayscale: form.grayscale,
    autocontrast: form.autocontrast,
    autolevel: form.autolevel,
    gamma: Number(form.gamma),
    jpegQuality: Number(form.jpegQuality),
    virtualPanels: form.virtualPanels,
    autoTransfer: form.autoTransfer,
    view: form.view,
    language: form.language,
    theme: form.theme,
  };
}

function numberToString(value: unknown): string | null {
  return typeof value === 'number' && Number.isFinite(value) ? String(value) : null;
}

/**
 * 将已加载的设置回填到表单。只在字段存在且合法时覆盖，保留默认值；
 * 设备必须存在于设备预设或 custom 中（与原 applySettings 的行为一致）。
 */
export function applyLoadedSettings(
  current: FormState,
  loaded: Partial<SettingsLoadResult> | null | undefined,
  devices: readonly DevicePreset[],
): FormState {
  if (!loaded) return current;

  const next: FormState = { ...current };

  if (
    typeof loaded.device === 'string' &&
    (loaded.device === 'custom' || devices.some((device) => device.key === loaded.device))
  ) {
    next.device = loaded.device;
  }

  const customWidth = numberToString(loaded.customWidth);
  if (customWidth !== null) next.customWidth = customWidth;
  const customHeight = numberToString(loaded.customHeight);
  if (customHeight !== null) next.customHeight = customHeight;

  if (isOutputFormat(loaded.format)) next.format = loaded.format;
  if (typeof loaded.outputDir === 'string' && loaded.outputDir) {
    next.outputDir = loaded.outputDir;
  }

  if (typeof loaded.rightToLeft === 'boolean') next.rightToLeft = loaded.rightToLeft;
  if (isFitMode(loaded.fitMode)) next.fitMode = loaded.fitMode;
  if (typeof loaded.upscale === 'boolean') next.upscale = loaded.upscale;

  const marginPx = numberToString(loaded.marginPx);
  if (marginPx !== null) next.marginPx = marginPx;
  if (isSpreadMode(loaded.spreadMode)) next.spreadMode = loaded.spreadMode;

  if (typeof loaded.cropMargins === 'boolean') next.cropMargins = loaded.cropMargins;
  if (typeof loaded.cropPageNumbers === 'boolean') {
    next.cropPageNumbers = loaded.cropPageNumbers;
  }
  const cropPower = numberToString(loaded.cropPower);
  if (cropPower !== null) next.cropPower = cropPower;

  if (typeof loaded.grayscale === 'boolean') next.grayscale = loaded.grayscale;
  if (typeof loaded.autocontrast === 'boolean') next.autocontrast = loaded.autocontrast;
  if (typeof loaded.autolevel === 'boolean') next.autolevel = loaded.autolevel;
  const gamma = numberToString(loaded.gamma);
  if (gamma !== null) next.gamma = gamma;
  const jpegQuality = numberToString(loaded.jpegQuality);
  if (jpegQuality !== null) next.jpegQuality = jpegQuality;
  if (isVirtualPanelsMode(loaded.virtualPanels)) {
    next.virtualPanels = loaded.virtualPanels;
  }
  if (typeof loaded.autoTransfer === 'boolean') next.autoTransfer = loaded.autoTransfer;
  if (isPreviewView(loaded.view)) next.view = loaded.view;

  if (isLanguageCode(loaded.language)) next.language = loaded.language;
  if (isThemeName(loaded.theme)) next.theme = loaded.theme;

  return next;
}
