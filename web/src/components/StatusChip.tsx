import { AlertTriangle } from 'lucide-react';
import { useI18n, statusKey } from '../lib/i18n';
import type { TrackStatus } from '../lib/types';

export function StatusChip({ status, small }: { status: TrackStatus; small?: boolean }) {
  const { t } = useI18n();
  return (
    <span className={'chip chip--' + status + (small ? ' chip--sm' : '')}>
      <span className="chip__dot" aria-hidden="true" />
      <span>{t(statusKey(status))}</span>
    </span>
  );
}

export function InvalidBadge({ small }: { small?: boolean }) {
  const { t } = useI18n();
  return (
    <span className={'invalid-badge' + (small ? ' invalid-badge--sm' : '')}>
      <AlertTriangle size={small ? 10 : 12} strokeWidth={2.6} aria-hidden="true" />
      <span>{t('status.source_invalid')}</span>
    </span>
  );
}
