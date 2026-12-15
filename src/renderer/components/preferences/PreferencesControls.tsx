import { useTranslation } from 'react-i18next';
import { useWorkspace } from '../../features/workspace/WorkspaceProvider';
import { LANGUAGES } from '../../i18n/languages';
import { THEMES } from '../../theme/themes';
import { useTheme } from '../../theme/ThemeProvider';
import { cx } from '../../utils/cx';
import { isLanguageCode, isThemeName } from '../../utils/guards';
import topbarStyles from '../layout/TopBar.module.less';

/** 顶栏中的语言与主题切换控件，选择会通过 settings.json 持久化。 */
export function PreferencesControls() {
  const { t } = useTranslation();
  const { form, setLanguage } = useWorkspace();
  const { theme, setTheme } = useTheme();

  return (
    <div className={topbarStyles.topbarPreferences}>
      <select
        id="languageSelect"
        className={cx('input', topbarStyles.topbarSelect)}
        aria-label={t('preferences.language')}
        title={t('preferences.language')}
        value={form.language}
        onChange={(event) => {
          const value = event.target.value;
          if (isLanguageCode(value)) setLanguage(value);
        }}
      >
        {LANGUAGES.map((option) => (
          <option key={option.value} value={option.value}>
            {t(option.labelKey)}
          </option>
        ))}
      </select>
      <select
        id="themeSelect"
        className={cx('input', topbarStyles.topbarSelect)}
        aria-label={t('preferences.theme')}
        title={t('preferences.theme')}
        value={theme}
        onChange={(event) => {
          const value = event.target.value;
          if (isThemeName(value)) setTheme(value);
        }}
      >
        {THEMES.map((option) => (
          <option key={option.value} value={option.value}>
            {t(option.labelKey)}
          </option>
        ))}
      </select>
    </div>
  );
}
