import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import { DEFAULT_LANGUAGE } from './languages';
import { resources } from './resources';

export { DEFAULT_LANGUAGE, LANGUAGES } from './languages';
export type { TranslationKey } from './keys';

void i18n.use(initReactI18next).init({
  resources,
  lng: DEFAULT_LANGUAGE,
  fallbackLng: DEFAULT_LANGUAGE,
  supportedLngs: ['zh-CN', 'en'],
  load: 'currentOnly',
  interpolation: {
    escapeValue: false,
  },
  returnNull: false,
});

export default i18n;
