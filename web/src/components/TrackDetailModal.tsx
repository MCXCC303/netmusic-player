import type { ReactNode } from 'react';
import { X } from 'lucide-react';
import { Sleeve, sleeveSeedForTrack } from '../lib/covers';
import {
  displayTitleFor,
  formatBitrate,
  formatBytes,
  formatDuration,
  formatLocalDateSeconds,
  formatSampleRate,
  pluralizeArtists,
} from '../lib/format';
import { useI18n } from '../lib/i18n';
import type { Track } from '../lib/types';
import { CopyButton } from './CopyButton';
import { Modal } from './Modal';
import { InvalidBadge, StatusChip } from './StatusChip';

function Kv({
  label,
  children,
  copy,
  mono,
}: {
  label: string;
  children: ReactNode;
  copy?: string;
  mono?: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className="kv">
      <dt className="kv__label">{label}</dt>
      <dd className={'kv__value' + (mono ? ' kv__value--mono' : '')}>
        <span className="kv__text">{children}</span>
        {copy ? (
          <CopyButton
            text={copy}
            ariaLabel={t('detail.copyField', { label })}
            toastMessage={t('common.copied')}
          />
        ) : null}
      </dd>
    </div>
  );
}

export function TrackDetailModal({ track, onClose }: { track: Track | null; onClose: () => void }) {
  const { t, lang } = useI18n();
  if (!track) return null;
  const meta = track.metadata;
  const titleInfo = displayTitleFor(track, t('library.untitled'));
  const title = titleInfo.title;
  const artist = pluralizeArtists(meta.artists) || t('library.unknownArtist');
  const seed = sleeveSeedForTrack(track);
  const hasTags = Boolean(
    meta.title ||
      meta.artists.length > 0 ||
      meta.album ||
      meta.album_artist ||
      meta.track_number ||
      meta.disc_number ||
      meta.year ||
      meta.genre ||
      meta.comment,
  );
  const publishedFile = track.short_hash
    ? 'published/' + track.short_hash + (track.published_ext ? '.' + track.published_ext : '')
    : '—';
  const publishedDuration = track.duration_seconds ?? meta.duration_seconds;

  return (
    <Modal
      open={Boolean(track)}
      onClose={onClose}
      size="lg"
      testId="detail-modal"
      labelledBy="detail-modal-title"
      className="detail-modal"
    >
      <div className="detail">
        <header className="detail__head">
          <p className="micro eyebrow">{t('detail.kicker')}</p>
          <h2 id="detail-modal-title" className="modal__title">{t('detail.title', { id: track.id })}</h2>
          <button
            type="button"
            className="icon-btn detail__close"
            aria-label={t('common.close')}
            data-testid="detail-close"
            onClick={onClose}
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <div className="detail__hero">
          <Sleeve
            seed={seed}
            coverUrl={track.cover_url}
            hasCover={track.has_cover}
            alt={t('library.coverAlt', { title })}
            className="detail__sleeve"
            eager
          />
          <div className="detail__hero-text">
            <h3 className={'detail__title' + (titleInfo.fallback ? ' title-fallback' : '')}>{title}</h3>
            <p className="detail__artist">{artist}</p>
            <p className="detail__album">{track.metadata.album || t('library.noAlbum')}</p>
            <div className="detail__chips">
              <StatusChip status={track.status} />
              {track.source_invalid ? <InvalidBadge /> : null}
              <span className={'mode-badge ' + (track.publish_mode === 'transcode' ? 'mode-badge--transcode' : 'mode-badge--copy')}>
                {track.publish_mode === 'transcode' ? t('library.badgeTranscode') : t('library.badgeCopy')}
              </span>
            </div>
            <p className={'detail__preview' + (track.preview_available ? ' is-ok' : '')}>
              {track.preview_available ? t('detail.previewAvailable') : t('detail.previewUnavailable')}
            </p>
          </div>
        </div>

        <section className="detail__section">
          <h3 className="detail__section-title micro">{t('detail.metaSection')}</h3>
          {hasTags ? (
            <dl className="kv-grid">
              <Kv label={t('detail.titleField')}>{meta.title || '—'}</Kv>
              <Kv label={t('detail.artists')}>{meta.artists.length > 0 ? meta.artists.join(', ') : '—'}</Kv>
              <Kv label={t('detail.album')}>{meta.album || '—'}</Kv>
              <Kv label={t('detail.albumArtist')}>{meta.album_artist || '—'}</Kv>
              <Kv label={t('detail.trackNo')}>
                {(meta.track_number || '—') + ' / ' + (meta.disc_number || '—')}
              </Kv>
              <Kv label={t('detail.year')}>{meta.year || '—'}</Kv>
              <Kv label={t('detail.genre')}>{meta.genre || '—'}</Kv>
              <Kv label={t('detail.comment')}>{meta.comment || '—'}</Kv>
            </dl>
          ) : (
            <p className="detail__muted">{t('detail.noTags')}</p>
          )}
        </section>

        <section className="detail__section">
          <h3 className="detail__section-title micro">{t('detail.technical')} · {t('detail.sourceSection')}</h3>
          <dl className="kv-grid">
            <Kv label={t('detail.sourceFormat')} mono>
              {(track.source_ext || '?').toUpperCase()}
              {track.source_format ? ' · ' + track.source_format : ''}
              {track.source_codec ? ' / ' + track.source_codec : ''}
            </Kv>
            <Kv label={t('detail.duration')}>{formatDuration(publishedDuration)}</Kv>
            <Kv label={t('detail.sourceDuration')}>{formatDuration(meta.source_duration)}</Kv>
            <Kv label={t('detail.bitrate')}>{formatBitrate(meta.bit_rate) || '—'}</Kv>
            <Kv label={t('detail.sampleRate')}>{formatSampleRate(meta.sample_rate) || '—'}</Kv>
            <Kv label={t('detail.channels')}>{meta.channels ? String(meta.channels) : '—'}</Kv>
            <Kv label={t('detail.size')}>{formatBytes(track.source_size)}</Kv>
            <Kv label={t('detail.publishMode')}>
              {track.publish_mode === 'transcode' ? t('library.badgeTranscode') : t('library.badgeCopy')}
            </Kv>
            <Kv label={t('detail.sourcePath')} copy={track.source_path} mono>
              {track.source_path}
            </Kv>
            <Kv label={t('detail.sourceHash')} copy={track.source_sha256} mono>
              {track.source_sha256}
            </Kv>
            <Kv label={t('detail.publishedFile')} mono>{publishedFile}</Kv>
            <Kv label={t('detail.publishedHash')} copy={track.published_sha256 ?? undefined} mono>
              {track.published_sha256 || '—'}
            </Kv>
            <Kv label={t('detail.shortHash')} copy={track.short_hash ?? undefined} mono>
              {track.short_hash || '—'}
            </Kv>
            <Kv label={t('detail.publicUrl')} copy={track.public_url ?? undefined} mono>
              {track.public_url || '—'}
            </Kv>
          </dl>
        </section>

        <section className="detail__section">
          <h3 className="detail__section-title micro">{t('detail.timesSection')}</h3>
          <dl className="kv-grid">
            <Kv label={t('detail.added')}>{formatLocalDateSeconds(track.created_at, lang)}</Kv>
            <Kv label={t('detail.updated')}>{formatLocalDateSeconds(track.updated_at, lang)}</Kv>
            <Kv label={t('detail.publishedAt')}>{formatLocalDateSeconds(track.published_at, lang)}</Kv>
            <Kv label={t('detail.withdrawnAt')}>{formatLocalDateSeconds(track.withdrawn_at, lang)}</Kv>
            <Kv label={t('detail.expiresAt')}>{formatLocalDateSeconds(track.expires_at, lang)}</Kv>
          </dl>
        </section>
      </div>
    </Modal>
  );
}
