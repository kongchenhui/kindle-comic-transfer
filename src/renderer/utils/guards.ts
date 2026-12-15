import type {
  FitMode,
  LanguageCode,
  OutputFormat,
  PreviewView,
  SpreadMode,
  ThemeName,
  VirtualPanelsMode,
} from '../types/kindle';

const OUTPUT_FORMATS: readonly OutputFormat[] = ['kfx', 'azw3', 'pdf'];
const FIT_MODES: readonly FitMode[] = ['auto', 'contain', 'fill', 'stretch'];
const SPREAD_MODES: readonly SpreadMode[] = ['split', 'rotate', 'none'];
const VIRTUAL_PANELS_MODES: readonly VirtualPanelsMode[] = [
  'off',
  'horizontal',
  'vertical',
];
const PREVIEW_VIEWS: readonly PreviewView[] = ['split', 'source', 'result'];
const LANGUAGES: readonly LanguageCode[] = ['zh-CN', 'en'];
const THEMES: readonly ThemeName[] = ['dark', 'light', 'system'];

function includes<T extends string>(values: readonly T[], value: unknown): value is T {
  return typeof value === 'string' && (values as readonly string[]).includes(value);
}

export function isOutputFormat(value: unknown): value is OutputFormat {
  return includes(OUTPUT_FORMATS, value);
}

export function isFitMode(value: unknown): value is FitMode {
  return includes(FIT_MODES, value);
}

export function isSpreadMode(value: unknown): value is SpreadMode {
  return includes(SPREAD_MODES, value);
}

export function isVirtualPanelsMode(value: unknown): value is VirtualPanelsMode {
  return includes(VIRTUAL_PANELS_MODES, value);
}

export function isPreviewView(value: unknown): value is PreviewView {
  return includes(PREVIEW_VIEWS, value);
}

export function isLanguageCode(value: unknown): value is LanguageCode {
  return includes(LANGUAGES, value);
}

export function isThemeName(value: unknown): value is ThemeName {
  return includes(THEMES, value);
}
