import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  Disc3,
  FileText,
  Loader2,
  Monitor,
  Moon,
  SlidersHorizontal,
  Sun,
} from 'lucide-react';
import { errorCode } from '../lib/api';
import { errorMessage, useI18n, type MessageKey } from '../lib/i18n';
import { useJob } from '../lib/job';
import { useSession } from '../lib/session';
import { useToast } from '../lib/toast';
import type { ThemePref } from '../lib/types';
import { JobOverlay } from './JobOverlay';
import { LogoMark } from './Logo';
import { PlayerDeck } from './PlayerDeck';

interface NavItem {
  to: string;
  key: MessageKey;
  en: string;
  zh: string;
  icon: typeof Disc3;
  testId: string;
  end?: boolean;
}

const NAV: NavItem[] = [
  { to: '/', key: 'nav.library', en: 'Library', zh: '曲库', icon: Disc3, testId: 'nav-library', end: true },
  { to: '/print', key: 'nav.print', en: 'Print', zh: '打印歌单', icon: FileText, testId: 'nav-print' },
  { to: '/settings', key: 'nav.settings', en: 'Settings', zh: '设置', icon: SlidersHorizontal, testId: 'nav-settings' },
];

const NEXT_THEME: Record<ThemePref, ThemePref> = { system: 'light', light: 'dark', dark: 'system' };

export function AppShell() {
  const { t, lang } = useI18n();
  const session = useSession();
  const job = useJob();
  const toast = useToast();
  const location = useLocation();

  const running = job.running;
  const activeJob = job.job;
  const processed = activeJob
    ? activeJob.items.filter(
        (item) => item.status === 'success' || item.status === 'failed' || item.status === 'cancelled',
      ).length
    : 0;

  const toggleLanguage = async () => {
    try {
      await session.setLanguage(session.language === 'en' ? 'zh-CN' : 'en');
    } catch (error) {
      toast.error(errorMessage(t, errorCode(error)));
    }
  };

  const cycleTheme = async () => {
    try {
      await session.setTheme(NEXT_THEME[session.theme]);
    } catch (error) {
      toast.error(errorMessage(t, errorCode(error)));
    }
  };

  const ThemeIcon = session.theme === 'light' ? Sun : session.theme === 'dark' ? Moon : Monitor;
  const themeKey = ('theme.short.' + session.theme) as MessageKey;
  const currentNav = NAV.find((item) =>
    item.end ? location.pathname === '/' : location.pathname.startsWith(item.to),
  );

  return (
    <div className="app">
      <a className="skip-link" href="#main">
        {t('nav.skip')}
      </a>

      <aside className="rail">
        <div className="rail__brand-wrap">
          <NavLink to="/" className="rail__brand" aria-label={t('brand.console')}>
            <LogoMark size={42} className="rail__logo" />
            <span className="rail__brand-text">
              <span className="rail__brand-name">{t('brand.name')}</span>
              <span className="rail__brand-alt">{t('brand.nameAlt')}</span>
            </span>
          </NavLink>
          <p className="rail__est micro">{t('micro.est')}</p>
        </div>

        <nav className="rail__nav" aria-label={t('nav.primary')}>
          {NAV.map((item, index) => {
            const Icon = item.icon;
            const alt = lang === 'zh-CN' ? item.en : item.zh;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                data-testid={item.testId}
                className={({ isActive }) => 'rail-link' + (isActive ? ' is-active' : '')}
              >
                <span className="rail-link__num mono" aria-hidden="true">
                  0{index + 1}
                </span>
                <span className="rail-link__body">
                  <span className="rail-link__label">{t(item.key)}</span>
                  <span className="rail-link__alt">{alt}</span>
                </span>
                <Icon size={18} className="rail-link__icon" aria-hidden="true" />
              </NavLink>
            );
          })}
        </nav>

        <div className="rail__mid" aria-hidden="true">
          <span className="rail__vertical">{t('brand.sideA')} — {t('library.titleAlt')} — {t('brand.ticker')}</span>
        </div>

        <div className="rail__foot">
          <div className="rail__status">
            <span className={'live-dot' + (running ? ' is-live' : '')} aria-hidden="true" />
            <span className="micro">{running ? t('nav.pressing') : t('nav.idle')}</span>
          </div>
          <div className="rail__toggles">
            <button
              type="button"
              className="rail-chip"
              onClick={() => void toggleLanguage()}
              aria-label={t('lang.switchAria')}
              title={t('lang.switchAria')}
              data-testid="lang-toggle"
            >
              {lang === 'zh-CN' ? 'EN' : '中文'}
            </button>
            <button
              type="button"
              className="rail-chip"
              onClick={() => void cycleTheme()}
              aria-label={t('theme.switchAria')}
              title={t('theme.label') + ': ' + t(('theme.' + session.theme) as MessageKey)}
              data-testid="theme-toggle"
            >
              <ThemeIcon size={14} aria-hidden="true" />
              <span>{t(themeKey)}</span>
            </button>
          </div>
          <p className="rail__foot-note micro">{t('nav.railFoot')}</p>
        </div>
      </aside>

      <div className="app__body">
        <header className="topbar">
          <div className="topbar__left">
            <span className={'live-dot' + (running ? ' is-live' : '')} aria-hidden="true" />
            <span className="topbar__kicker micro">
              {running ? t('job.activeBanner') : currentNav ? t('micro.plant') : t('brand.console')}
            </span>
            <span className="topbar__ticker" aria-hidden="true">
              {t('brand.ticker')}
            </span>
          </div>
          <div className="topbar__right">
            {running && activeJob ? (
              <button
                type="button"
                className="job-chip"
                data-testid="active-job-chip"
                onClick={job.openOverlay}
                title={t('job.reopen')}
              >
                <Loader2 size={13} className="spin" aria-hidden="true" />
                <span>{t('job.activeBannerProgress', { done: processed, total: activeJob.total })}</span>
              </button>
            ) : null}
            <span className="topbar__version micro">v{session.version || '0.1.0'}</span>
          </div>
        </header>

        <main id="main" className="main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>

      <PlayerDeck />
      <JobOverlay />
    </div>
  );
}
