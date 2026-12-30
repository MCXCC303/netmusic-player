import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { api, setCsrfToken, setUnauthorizedHandler } from './api';
import type { Language, SessionPayload, ThemePref } from './types';

type SessionStatus = 'loading' | 'ready' | 'error';
export type SessionNotice = 'expired' | 'initialized' | null;

interface SessionContextValue {
  status: SessionStatus;
  initialized: boolean;
  authenticated: boolean;
  language: Language;
  theme: ThemePref;
  version: string;
  bootError: string | null;
  notice: SessionNotice;
  bootstrap: () => Promise<void>;
  setupPassword: (password: string) => Promise<void>;
  login: (password: string, remember: boolean) => Promise<void>;
  logout: () => Promise<void>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
  setLanguage: (language: Language) => Promise<void>;
  setTheme: (theme: ThemePref) => Promise<void>;
  clearNotice: () => void;
}

const SessionContext = createContext<SessionContextValue | null>(null);

function readStoredLanguage(): Language {
  try {
    const value = localStorage.getItem('nm.lang');
    if (value === 'en' || value === 'zh-CN') return value;
  } catch {
    /* ignore */
  }
  return 'zh-CN';
}

function readStoredTheme(): ThemePref {
  try {
    const value = localStorage.getItem('nm.theme');
    if (value === 'light' || value === 'dark' || value === 'system') return value;
  } catch {
    /* ignore */
  }
  return 'system';
}

function normalizeLanguage(value: unknown): Language {
  return value === 'en' ? 'en' : 'zh-CN';
}

function normalizeTheme(value: unknown): ThemePref {
  return value === 'light' || value === 'dark' ? value : 'system';
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<SessionStatus>('loading');
  const [initialized, setInitialized] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [version, setVersion] = useState('');
  const [bootError, setBootError] = useState<string | null>(null);
  const [notice, setNotice] = useState<SessionNotice>(null);
  const [language, setLanguageState] = useState<Language>(readStoredLanguage);
  const [theme, setThemeState] = useState<ThemePref>(readStoredTheme);

  const authRef = useRef(false);
  const langRef = useRef(language);
  const themeRef = useRef(theme);
  const expiredRef = useRef(false);

  authRef.current = authenticated;
  langRef.current = language;
  themeRef.current = theme;

  const applyUi = useCallback((ui: { language?: unknown; theme?: unknown } | undefined) => {
    if (!ui) return;
    const nextLang = normalizeLanguage(ui.language);
    const nextTheme = normalizeTheme(ui.theme);
    langRef.current = nextLang;
    themeRef.current = nextTheme;
    setLanguageState(nextLang);
    setThemeState(nextTheme);
  }, []);

  const applySession = useCallback(
    (payload: SessionPayload) => {
      setCsrfToken(payload.csrf_token);
      setInitialized(Boolean(payload.initialized));
      setAuthenticated(Boolean(payload.authenticated));
      if (payload.version) setVersion(payload.version);
      applyUi(payload.ui);
    },
    [applyUi],
  );

  const bootstrap = useCallback(async () => {
    setStatus('loading');
    setBootError(null);
    try {
      const payload = await api.session();
      applySession(payload);
      expiredRef.current = false;
      setStatus('ready');
    } catch (error) {
      setBootError(error instanceof Error ? error.message : 'unknown');
      setStatus('error');
    }
  }, [applySession]);

  useEffect(() => {
    void bootstrap();
  }, [bootstrap]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      if (expiredRef.current) return;
      expiredRef.current = true;
      setNotice('expired');
      setAuthenticated(false);
      void api
        .session()
        .then((payload) => {
          setCsrfToken(payload.csrf_token);
          setInitialized(Boolean(payload.initialized));
          setAuthenticated(Boolean(payload.authenticated));
          if (payload.authenticated) {
            expiredRef.current = false;
            setNotice(null);
          }
        })
        .catch(() => {
          /* bootstrap-level failure is shown on the auth page */
        });
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const apply = () => {
      const effective: 'dark' | 'light' = theme === 'system' ? (media.matches ? 'dark' : 'light') : theme;
      const root = document.documentElement;
      root.dataset.theme = effective;
      root.dataset.themePref = theme;
      root.style.backgroundColor = effective === 'dark' ? '#0e0c0b' : '#f1e9da';
      try {
        localStorage.setItem('nm.theme', theme);
      } catch {
        /* ignore */
      }
    };
    apply();
    media.addEventListener('change', apply);
    return () => media.removeEventListener('change', apply);
  }, [theme]);

  useEffect(() => {
    document.documentElement.lang = language;
    document.title = language === 'en' ? 'Midnight Pressing Room' : '午夜压片厂 · Midnight Pressing Room';
    try {
      localStorage.setItem('nm.lang', language);
    } catch {
      /* ignore */
    }
  }, [language]);

  const persistUi = useCallback(async (next: { language: Language; theme: ThemePref }) => {
    const previous = { language: langRef.current, theme: themeRef.current };
    langRef.current = next.language;
    themeRef.current = next.theme;
    setLanguageState(next.language);
    setThemeState(next.theme);
    if (!authRef.current) return;
    try {
      await api.putSettings({ ui: next });
    } catch (error) {
      if (langRef.current === next.language && themeRef.current === next.theme) {
        langRef.current = previous.language;
        themeRef.current = previous.theme;
        setLanguageState(previous.language);
        setThemeState(previous.theme);
      }
      throw error;
    }
  }, []);

  const setLanguage = useCallback(
    async (next: Language) => {
      await persistUi({ language: next, theme: themeRef.current });
    },
    [persistUi],
  );

  const setTheme = useCallback(
    async (next: ThemePref) => {
      await persistUi({ language: langRef.current, theme: next });
    },
    [persistUi],
  );

  const setupPassword = useCallback(
    async (password: string) => {
      const payload = await api.setupPassword(password);
      applySession(payload);
      expiredRef.current = false;
      setNotice(null);
    },
    [applySession],
  );

  const login = useCallback(
    async (password: string, remember: boolean) => {
      const payload = await api.login(password, remember);
      applySession(payload);
      expiredRef.current = false;
      setNotice(null);
    },
    [applySession],
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } finally {
      setAuthenticated(false);
      setNotice(null);
      expiredRef.current = false;
      try {
        const payload = await api.session();
        setCsrfToken(payload.csrf_token);
        setInitialized(Boolean(payload.initialized));
        setAuthenticated(Boolean(payload.authenticated));
        applyUi(payload.ui);
      } catch {
        /* keep logged-out state */
      }
    }
  }, [applyUi]);

  const changePassword = useCallback(
    async (currentPassword: string, newPassword: string) => {
      const payload = await api.changePassword(currentPassword, newPassword);
      applySession(payload);
      expiredRef.current = false;
      setNotice(null);
    },
    [applySession],
  );

  const value = useMemo<SessionContextValue>(
    () => ({
      status,
      initialized,
      authenticated,
      language,
      theme,
      version,
      bootError,
      notice,
      bootstrap,
      setupPassword,
      login,
      logout,
      changePassword,
      setLanguage,
      setTheme,
      clearNotice: () => setNotice(null),
    }),
    [
      status,
      initialized,
      authenticated,
      language,
      theme,
      version,
      bootError,
      notice,
      bootstrap,
      setupPassword,
      login,
      logout,
      changePassword,
      setLanguage,
      setTheme,
    ],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error('useSession must be used inside SessionProvider');
  return ctx;
}
