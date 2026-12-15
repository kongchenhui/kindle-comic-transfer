import type { TranslationKey } from '../i18n/keys';
import type { ThemeName } from '../types/kindle';
import { isThemeName } from '../utils/guards';

export const DEFAULT_THEME: ThemeName = 'dark';

/** 主题元数据；具体颜色变量集中定义在 styles/themes/*.less。 */
export const THEMES = [
  { value: 'dark', labelKey: 'preferences.themeDark' },
  { value: 'light', labelKey: 'preferences.themeLight' },
  { value: 'system', labelKey: 'preferences.themeSystem' },
] as const satisfies readonly { value: ThemeName; labelKey: TranslationKey }[];

export { isThemeName };
