import type { LanguageCode } from '../types/kindle';
import type { TranslationKey } from './keys';

export const DEFAULT_LANGUAGE: LanguageCode = 'zh-CN';

export const LANGUAGES = [
  { value: 'zh-CN', labelKey: 'preferences.languages.zhCN' },
  { value: 'en', labelKey: 'preferences.languages.en' },
] as const satisfies readonly { value: LanguageCode; labelKey: TranslationKey }[];
