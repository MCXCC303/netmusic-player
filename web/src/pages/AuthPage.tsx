import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Lock,
  ShieldCheck,
} from 'lucide-react';
import { isApiError } from '../lib/api';
import { errorMessage, useI18n } from '../lib/i18n';
import { useSession } from '../lib/session';
import { useToast } from '../lib/toast';
import { LogoMark } from '../components/Logo';

function formatCountdown(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}

export function AuthPage() {
  const { t } = useI18n();
  const session = useSession();
  const toast = useToast();
  const setupMode = !session.initialized;

  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [remember, setRemember] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [lockUntil, setLockUntil] = useState<number | null>(null);
  const [now, setNow] = useState<number>(() => Date.now());
  const passwordRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (setupMode) {
      setPassword('');
      setConfirm('');
      setError(null);
    }
  }, [setupMode]);

  useEffect(() => {
    if (!setupMode && session.notice === 'expired') {
      setInfo(t('auth.sessionExpired'));
    } else if (!setupMode && session.notice === 'initialized') {
      setInfo(t('auth.alreadyInit'));
    }
  }, [setupMode, session.notice, t]);

  useEffect(() => {
    if (lockUntil === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => {
      const current = Date.now();
      setNow(current);
      if (current >= lockUntil) {
        setLockUntil(null);
        setInfo(t('auth.unlock'));
        setError(null);
      }
    }, 250);
    return () => window.clearInterval(timer);
  }, [lockUntil, t]);

  const remainingMs = lockUntil !== null ? Math.max(0, lockUntil - now) : 0;
  const locked = remainingMs > 0;

  const handleSetup = async (event: React.FormEvent) => {
    event.preventDefault();
    setInfo(null);
    if (password.length < 8) {
      setError(t('auth.errTooShort'));
      passwordRef.current?.focus();
      return;
    }
    if (password !== confirm) {
      setError(t('auth.errMismatch'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await session.setupPassword(password);
      toast.success(t('auth.setupDone'));
    } catch (err) {
      if (isApiError(err) && err.code === 'already_initialized') {
        setError(null);
        setInfo(t('auth.alreadyInit'));
        await session.bootstrap();
      } else if (isApiError(err)) {
        setError(errorMessage(t, err.code));
      } else {
        setError(t('common.networkError'));
      }
    } finally {
      setBusy(false);
    }
  };

  const handleLogin = async (event: React.FormEvent) => {
    event.preventDefault();
    if (locked || busy) return;
    if (!password) {
      setError(t('auth.errInvalid'));
      passwordRef.current?.focus();
      return;
    }
    setBusy(true);
    setError(null);
    setInfo(null);
    try {
      await session.login(password, remember);
      toast.success(t('auth.loginDone'));
    } catch (err) {
      if (isApiError(err)) {
        if (err.code === 'login_locked') {
          const details = err.details as { retry_after_seconds?: number; locked_until?: string } | undefined;
          let seconds = 900;
          if (typeof details?.retry_after_seconds === 'number') {
            seconds = Math.max(1, Math.ceil(details.retry_after_seconds));
          } else if (details?.locked_until) {
            const target = Date.parse(details.locked_until);
            if (!Number.isNaN(target)) seconds = Math.max(1, Math.ceil((target - Date.now()) / 1000));
          }
          setLockUntil(Date.now() + seconds * 1000);
          setNow(Date.now());
          setPassword('');
        } else if (err.code === 'invalid_credentials') {
          const details = err.details as { remaining_attempts?: number } | undefined;
          const remaining = details?.remaining_attempts;
          setError(
            typeof remaining === 'number' && remaining > 0
              ? t('auth.errInvalidRemaining', { n: remaining })
              : t('auth.errInvalid'),
          );
        } else {
          setError(errorMessage(t, err.code));
        }
      } else {
        setError(t('common.networkError'));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="auth">
      <section className="auth__poster" aria-hidden="true">
        <div className="auth__poster-grain" />
        <header className="auth__poster-top">
          <span className="micro">{t('auth.posterKicker')}</span>
          <span className="micro">MPR–026 / SIDE A</span>
        </header>

        <div className="auth__poster-title">
          <p className="auth__poster-name">{t('brand.name')}</p>
          <p className="auth__poster-alt">{t('brand.nameAlt')}</p>
        </div>

        <div className="auth__poster-art">
          <div className="poster-vinyl">
            <div className="poster-vinyl__grooves" />
            <div className="poster-vinyl__label">
              <LogoMark size={66} />
            </div>
            <div className="poster-vinyl__hole" />
            <div className="poster-vinyl__sheen" />
          </div>
          <div className="poster-eq">
            {Array.from({ length: 16 }).map((_, index) => (
              <span key={index} style={{ animationDelay: (index * 0.12).toFixed(2) + 's' }} />
            ))}
          </div>
        </div>

        <div className="poster-stamp">
          <span className="poster-stamp__top">MASTER</span>
          <span className="poster-stamp__mid">午夜</span>
          <span className="poster-stamp__bot">PRESSING</span>
        </div>

        <p className="auth__poster-sub">{t('auth.posterSub')}</p>

        <footer className="auth__poster-foot">
          <span className="micro">{t('brand.ticker')}</span>
          <span className="barcode" />
          <span className="micro">{t('auth.posterFoot')}</span>
        </footer>
      </section>

      <section className="auth__panel">
        <div className="auth__card">
          <div className="auth__card-top">
            <span className="auth__card-mark">
              <LogoMark size={36} />
            </span>
            <span className="micro">{t('common.appName')} · v{session.version || '0.1.0'}</span>
          </div>

          {setupMode ? (
            <>
              <p className="micro eyebrow">{t('auth.setupKicker')}</p>
              <h1 className="auth__title">{t('auth.setupTitle')}</h1>
              <p className="auth__lead">{t('auth.setupLead')}</p>
              <form className="auth__form" onSubmit={handleSetup} noValidate>
                <div className="field">
                  <label className="field__label" htmlFor="setup-password">
                    {t('auth.password')}
                  </label>
                  <div className="input-wrap">
                    <input
                      ref={passwordRef}
                      id="setup-password"
                      name="password"
                      data-testid="setup-password"
                      className="input input--auth"
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(event) => {
                        setPassword(event.target.value);
                        setError(null);
                      }}
                      placeholder={t('auth.setupPasswordPlaceholder')}
                      autoComplete="new-password"
                      autoFocus
                      disabled={busy}
                      minLength={8}
                      maxLength={1024}
                    />
                    <button
                      type="button"
                      className="input-wrap__btn"
                      onClick={() => setShowPassword((value) => !value)}
                      aria-label={showPassword ? t('auth.hidePassword') : t('auth.showPassword')}
                      title={showPassword ? t('auth.hidePassword') : t('auth.showPassword')}
                    >
                      {showPassword ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
                    </button>
                  </div>
                </div>
                <div className="field">
                  <label className="field__label" htmlFor="setup-confirm">
                    {t('auth.confirmPassword')}
                  </label>
                  <input
                    id="setup-confirm"
                    name="confirm"
                    data-testid="setup-confirm"
                    className="input input--auth"
                    type={showPassword ? 'text' : 'password'}
                    value={confirm}
                    onChange={(event) => {
                      setConfirm(event.target.value);
                      setError(null);
                    }}
                    placeholder={t('auth.confirmPlaceholder')}
                    autoComplete="new-password"
                    disabled={busy}
                    maxLength={1024}
                  />
                </div>
                {error ? (
                  <p className="auth__error" role="alert">
                    <AlertTriangle size={15} aria-hidden="true" />
                    <span>{error}</span>
                  </p>
                ) : null}
                {info ? (
                  <p className="auth__info" role="status">
                    <ShieldCheck size={15} aria-hidden="true" />
                    <span>{info}</span>
                  </p>
                ) : null}
                <button type="submit" className="btn btn--accent btn--lg auth__submit" data-testid="setup-submit" disabled={busy}>
                  {busy ? <Loader2 size={17} className="spin" aria-hidden="true" /> : <KeyRound size={17} aria-hidden="true" />}
                  <span>{busy ? t('auth.busySetup') : t('auth.setupSubmit')}</span>
                  {!busy ? <ArrowRight size={17} aria-hidden="true" /> : null}
                </button>
              </form>
            </>
          ) : (
            <>
              <p className="micro eyebrow">{t('auth.loginKicker')}</p>
              <h1 className="auth__title">{t('auth.loginTitle')}</h1>
              <p className="auth__lead">{t('auth.loginLead')}</p>
              <form className="auth__form" onSubmit={handleLogin} noValidate>
                {locked ? (
                  <div className="auth__locked" role="alert" data-testid="login-lockout">
                    <span className="auth__locked-icon" aria-hidden="true">
                      <Lock size={18} />
                    </span>
                    <div className="auth__locked-text">
                      <p className="auth__locked-title">{t('auth.lockedTitle')}</p>
                      <p className="auth__locked-body">
                        {t('auth.lockedBody')}{' '}
                        <strong className="mono auth__countdown" data-testid="lockout-countdown">
                          {formatCountdown(remainingMs)}
                        </strong>
                      </p>
                    </div>
                  </div>
                ) : null}
                <div className="field">
                  <label className="field__label" htmlFor="login-password">
                    {t('auth.password')}
                  </label>
                  <div className="input-wrap">
                    <input
                      ref={passwordRef}
                      id="login-password"
                      name="password"
                      data-testid="login-password"
                      className={'input input--auth' + (error ? ' has-error' : '')}
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(event) => {
                        setPassword(event.target.value);
                        setError(null);
                      }}
                      placeholder={t('auth.loginPasswordPlaceholder')}
                      autoComplete="current-password"
                      autoFocus
                      disabled={busy || locked}
                      maxLength={1024}
                      aria-invalid={error ? true : undefined}
                    />
                    <button
                      type="button"
                      className="input-wrap__btn"
                      onClick={() => setShowPassword((value) => !value)}
                      aria-label={showPassword ? t('auth.hidePassword') : t('auth.showPassword')}
                      title={showPassword ? t('auth.hidePassword') : t('auth.showPassword')}
                    >
                      {showPassword ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
                    </button>
                  </div>
                </div>
                <label className="check check--remember" htmlFor="login-remember">
                  <input
                    id="login-remember"
                    name="remember"
                    type="checkbox"
                    data-testid="login-remember"
                    checked={remember}
                    onChange={(event) => setRemember(event.target.checked)}
                    disabled={busy || locked}
                  />
                  <span className="check__box" aria-hidden="true" />
                  <span>{t('auth.remember')}</span>
                </label>
                {error ? (
                  <p className="auth__error" role="alert">
                    <AlertTriangle size={15} aria-hidden="true" />
                    <span>{error}</span>
                  </p>
                ) : null}
                {info ? (
                  <p className="auth__info" role="status">
                    <ShieldCheck size={15} aria-hidden="true" />
                    <span>{info}</span>
                  </p>
                ) : null}
                <button
                  type="submit"
                  className="btn btn--accent btn--lg auth__submit"
                  data-testid="login-submit"
                  disabled={busy || locked}
                >
                  {busy ? <Loader2 size={17} className="spin" aria-hidden="true" /> : <KeyRound size={17} aria-hidden="true" />}
                  <span>{busy ? t('auth.busyLogin') : t('auth.loginSubmit')}</span>
                  {!busy && !locked ? <ArrowRight size={17} aria-hidden="true" /> : null}
                </button>
              </form>
            </>
          )}

          <div className="auth__card-foot">
            <span className="auth__rule" aria-hidden="true" />
            <p className="auth__foot-note">{t('auth.footerNote')}</p>
          </div>
        </div>
      </section>
    </div>
  );
}
