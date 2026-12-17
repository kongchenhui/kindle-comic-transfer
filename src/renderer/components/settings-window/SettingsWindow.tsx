import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type {
  GlobalSettings,
  GlobalSettingsPatch,
  LanguageCode,
  ThemeName,
} from '../../types/kindle';
import { ThemeProvider } from '../../theme/ThemeProvider';
import { errorMessage } from '../../utils/errors';
import { isLanguageCode, isThemeName } from '../../utils/guards';
import styles from './SettingsWindow.module.less';

const THEMES: readonly ThemeName[] = ['dark', 'light', 'system'];
const LANGUAGES: readonly LanguageCode[] = ['zh-CN', 'en'];

function initialTheme(): ThemeName {
  const theme = window.appSettings?.initialTheme;
  return isThemeName(theme) ? theme : 'dark';
}

export function SettingsWindow() {
  const { t, i18n } = useTranslation();
  const [settings, setSettings] = useState<GlobalSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [saveError, setSaveError] = useState('');
  const [reloadKey, setReloadKey] = useState(0);
  const fallbackTheme = initialTheme();
  const theme = settings?.theme ?? fallbackTheme;

  useEffect(() => {
    let disposed = false;
    const unsubscribe = window.appSettings.onChange((next) => {
      if (disposed) return;
      setSettings(next);
      setSaveError('');
    });
    setLoadError('');
    window.appSettings
      .load()
      .then((loaded) => {
        if (disposed) return;
        const next: GlobalSettings = {
          language: isLanguageCode(loaded.language) ? loaded.language : 'zh-CN',
          theme: isThemeName(loaded.theme) ? loaded.theme : fallbackTheme,
        };
        setSettings(next);
      })
      .catch((error) => {
        if (!disposed) setLoadError(errorMessage(error));
      });
    return () => {
      disposed = true;
      unsubscribe();
    };
  }, [fallbackTheme, reloadKey]);

  useEffect(() => {
    if (!settings) return;
    document.documentElement.lang = settings.language;
    if (i18n.language !== settings.language) {
      void i18n.changeLanguage(settings.language);
    }
  }, [i18n, settings]);

  useEffect(() => {
    document.title = t('settingsWindow.title');
  }, [t, settings?.language]);

  const change = useCallback(
    async (patch: GlobalSettingsPatch) => {
      if (!settings || saving) return;
      const previous = settings;
      setSettings({ ...settings, ...patch });
      setSaving(true);
      setSaveError('');
      try {
        const result = await window.appSettings.save(patch);
        if (!result.ok) throw new Error(result.error || '');
        if (result.settings) setSettings(result.settings);
      } catch (error) {
        setSettings(previous);
        setSaveError(errorMessage(error));
      } finally {
        setSaving(false);
      }
    },
    [saving, settings],
  );

  const labelForTheme = useMemo(
    () => ({
      dark: t('globalSettings.themes.dark'),
      light: t('globalSettings.themes.light'),
      system: t('globalSettings.themes.system'),
    }),
    [t],
  );

  return (
    <ThemeProvider theme={theme} onThemeChange={(next) => void change({ theme: next })}>
      <div className={styles.window}>
        <header className={styles.header}>
          <h1 className={styles.title}>{t('settingsWindow.title')}</h1>
          <span className={styles.headerHint}>
            {saving ? t('globalSettings.saving') : t('globalSettings.immediate')}
          </span>
        </header>
        <main className={styles.content}>
          {!settings && !loadError ? (
            <p className={styles.state}>{t('settingsWindow.loading')}</p>
          ) : null}
          {!settings && loadError ? (
            <div className={styles.state} role="alert">
              <p>{t('settingsWindow.loadFailed', { error: loadError })}</p>
              <button
                className="btn btn-ghost"
                type="button"
                onClick={() => setReloadKey((key) => key + 1)}
              >
                {t('settingsWindow.retry')}
              </button>
            </div>
          ) : null}
          {settings ? (
            <>
              {saveError ? (
                <p className={styles.error} role="alert">
                  {t('settingsWindow.saveFailed', { error: saveError })}
                </p>
              ) : null}
              <fieldset className={styles.fieldset} disabled={saving}>
                <legend className={styles.legend}>{t('globalSettings.theme')}</legend>
                <div
                  className="segmented"
                  role="radiogroup"
                  aria-label={t('globalSettings.theme')}
                >
                  {THEMES.map((option) => (
                    <button
                      key={option}
                      className="seg"
                      type="button"
                      role="radio"
                      aria-checked={theme === option}
                      onClick={() => void change({ theme: option })}
                    >
                      {labelForTheme[option]}
                    </button>
                  ))}
                </div>
                <p className={styles.hint}>{t('globalSettings.themeHint')}</p>
              </fieldset>
              <fieldset className={styles.fieldset} disabled={saving}>
                <legend className={styles.legend}>{t('globalSettings.language')}</legend>
                <div
                  className="segmented"
                  role="radiogroup"
                  aria-label={t('globalSettings.language')}
                >
                  {LANGUAGES.map((option) => (
                    <button
                      key={option}
                      className="seg"
                      type="button"
                      role="radio"
                      aria-checked={settings.language === option}
                      onClick={() => void change({ language: option })}
                    >
                      {t(option === 'zh-CN' ? 'preferences.languages.zhCN' : 'preferences.languages.en')}
                    </button>
                  ))}
                </div>
                <p className={styles.hint}>{t('globalSettings.languageHint')}</p>
              </fieldset>
            </>
          ) : null}
        </main>
      </div>
    </ThemeProvider>
  );
}
