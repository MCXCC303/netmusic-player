import { useEffect, type ReactNode } from 'react';
import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { BootScreen } from './components/BootScreen';
import { ErrorBoundary } from './components/ErrorBoundary';
import { I18nProvider } from './lib/i18n';
import { JobProvider } from './lib/job';
import { PlayerProvider } from './lib/player';
import { SessionProvider, useSession } from './lib/session';
import { ToastProvider } from './lib/toast';
import { AuthPage } from './pages/AuthPage';
import { LibraryPage } from './pages/LibraryPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { PrintPage } from './pages/PrintPage';
import { SettingsPage } from './pages/SettingsPage';

function dismissBootSplash(): void {
  const boot = document.getElementById('boot');
  if (!boot) return;
  boot.style.opacity = '0';
  window.setTimeout(() => boot.remove(), 380);
}

function AppContent() {
  const session = useSession();

  useEffect(() => {
    if (session.status !== 'loading') {
      const timer = window.setTimeout(dismissBootSplash, 60);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [session.status]);

  let content: ReactNode;
  if (session.status === 'loading') {
    content = <BootScreen />;
  } else if (session.status === 'error') {
    content = <BootScreen error={session.bootError} onRetry={() => void session.bootstrap()} />;
  } else if (!session.initialized || !session.authenticated) {
    content = <AuthPage />;
  } else {
    content = (
      <PlayerProvider>
        <JobProvider>
          <BrowserRouter basename="/admin">
            <Routes>
              <Route element={<AppShell />}>
                <Route index element={<LibraryPage />} />
                <Route path="print" element={<PrintPage />} />
                <Route path="settings" element={<SettingsPage />} />
                <Route path="*" element={<NotFoundPage />} />
              </Route>
            </Routes>
          </BrowserRouter>
        </JobProvider>
      </PlayerProvider>
    );
  }

  return (
    <I18nProvider language={session.language}>
      <ToastProvider>{content}</ToastProvider>
    </I18nProvider>
  );
}

export function App() {
  return (
    <ErrorBoundary>
      <SessionProvider>
        <AppContent />
      </SessionProvider>
    </ErrorBoundary>
  );
}
