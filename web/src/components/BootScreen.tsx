import { RefreshCw } from 'lucide-react';
import { useI18n } from '../lib/i18n';
import { LogoMark } from './Logo';

export function BootScreen({ error, onRetry }: { error?: string | null; onRetry?: () => void }) {
  const { t } = useI18n();
  return (
    <div className="boot" role="status" aria-live="polite">
      <div className="boot__mark">
        <LogoMark size={64} />
      </div>
      <p className="boot__kicker micro">MIDNIGHT PRESSING ROOM · 午夜压片厂</p>
      <h1 className="boot__title">{error ? t('auth.bootError') : t('auth.bootTitle')}</h1>
      <p className="boot__body">{error ? error : t('auth.bootBody')}</p>
      {error && onRetry ? (
        <button type="button" className="btn btn--accent" onClick={onRetry}>
          <RefreshCw size={15} aria-hidden="true" />
          {t('common.retry')}
        </button>
      ) : (
        <div className="boot__bar" aria-hidden="true">
          <span />
        </div>
      )}
    </div>
  );
}
