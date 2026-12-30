import { AlertTriangle, Layers, Loader2, X } from 'lucide-react';
import { displayTitleFor } from '../lib/format';
import { useI18n } from '../lib/i18n';
import { transcodeSummary } from '../lib/transcode';
import type { Track, TranscodeConfig } from '../lib/types';
import { Modal } from './Modal';

interface PublishConfirmDialogProps {
  open: boolean;
  tracks: Track[];
  transcode: TranscodeConfig | null;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function PublishConfirmDialog({
  open,
  tracks,
  transcode,
  busy,
  onCancel,
  onConfirm,
}: PublishConfirmDialogProps) {
  const { t } = useI18n();
  const invalidCount = tracks.filter((track) => track.source_invalid).length;
  const title = tracks.length === 1 ? t('publish.confirmTitleSingle') : t('publish.confirmTitle');

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!busy) onCancel();
      }}
      dismissible={!busy}
      closeOnBackdrop={!busy}
      size="lg"
      testId="publish-confirm"
      labelledBy="publish-confirm-title"
    >
      <div className="pub-confirm">
        <header className="pub-confirm__head">
          <div>
            <p className="micro eyebrow">PRESS RUN / 压片清单</p>
            <h2 id="publish-confirm-title" className="modal__title">{title}</h2>
          </div>
          <button
            type="button"
            className="icon-btn"
            aria-label={t('common.close')}
            onClick={onCancel}
            disabled={busy}
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>
        <p className="pub-confirm__lead">{t('publish.confirmLead')}</p>

        {tracks.length === 0 ? (
          <p className="pub-confirm__empty">{t('publish.confirmEmpty')}</p>
        ) : (
          <>
            <div className="pub-confirm__meta">
              <span className="pub-confirm__count">
                {t('publish.confirmCount', { n: tracks.length })}
              </span>
              {transcode && (
                <span className="pub-confirm__target mono">
                  {t('publish.transcodeTarget', {
                    format: transcode.format.toUpperCase(),
                    details: transcodeSummary(transcode, t),
                  })}
                </span>
              )}
            </div>
            <ul className="pub-list">
              {tracks.map((track, index) => {
                const titleInfo = displayTitleFor(track, t('library.untitled'));
                const titleText = titleInfo.title;
                const artist = track.metadata.artists.join(', ') || t('library.unknownArtist');
                const needsTranscode = track.publish_mode === 'transcode';
                return (
                  <li
                    className={'pub-list__item' + (needsTranscode ? ' is-transcode' : '')}
                    key={track.id}
                    data-testid="publish-confirm-item"
                    data-track-id={track.id}
                    data-mode={track.publish_mode}
                  >
                    <span className="pub-list__idx mono">{String(index + 1).padStart(2, '0')}</span>
                    <span className="pub-list__text">
                      <span className={'pub-list__title' + (titleInfo.fallback ? ' title-fallback' : '')}>{titleText}</span>
                      <span className="pub-list__artist">{artist}</span>
                    </span>
                    {track.source_invalid ? (
                      <span className="badge badge--invalid">
                        <AlertTriangle size={11} aria-hidden="true" />
                        {t('status.source_invalid')}
                      </span>
                    ) : null}
                    <span
                      className={'mode-badge ' + (needsTranscode ? 'mode-badge--transcode' : 'mode-badge--copy')}
                      title={needsTranscode ? t('library.badgeTranscodeAria') : t('library.badgeCopyAria')}
                    >
                      {needsTranscode ? t('publish.transcodeBadge') : t('publish.copyBadge')}
                    </span>
                  </li>
                );
              })}
            </ul>
            {invalidCount > 0 ? (
              <div className="notice notice--warn" role="alert">
                <AlertTriangle size={15} aria-hidden="true" />
                <span>
                  {t('publish.invalidWarning')}
                  {invalidCount > 1 ? ' (' + String(invalidCount) + ')' : ''}
                </span>
              </div>
            ) : null}
          </>
        )}

        <footer className="pub-confirm__foot">
          <button
            type="button"
            className="btn btn--ghost"
            data-testid="publish-cancel"
            onClick={onCancel}
            disabled={busy}
          >
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className="btn btn--accent"
            data-testid="publish-start"
            onClick={onConfirm}
            disabled={busy || tracks.length === 0}
          >
            {busy ? (
              <Loader2 size={15} className="spin" aria-hidden="true" />
            ) : (
              <Layers size={15} aria-hidden="true" />
            )}
            {busy ? t('publish.starting') : t('publish.start')}
          </button>
        </footer>
      </div>
    </Modal>
  );
}
