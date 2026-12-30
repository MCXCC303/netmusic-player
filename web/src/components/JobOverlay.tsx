import { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Circle,
  Layers,
  Loader2,
  MinusCircle,
  RotateCcw,
  X,
  XCircle,
} from 'lucide-react';
import { api, isApiError } from '../lib/api';
import { titleFromParts } from '../lib/format';
import { errorMessage, itemStatusKey, jobErrorKey, stageKey, useI18n } from '../lib/i18n';
import { useJob } from '../lib/job';
import { useToast } from '../lib/toast';
import { jobTranscodeInitial, transcodeSummary, validateTranscode } from '../lib/transcode';
import type { JobItem, TranscodeOverride } from '../lib/types';
import { Modal } from './Modal';

function itemFraction(item: JobItem): number {
  if (item.status === 'success' || item.status === 'failed' || item.status === 'cancelled') return 1;
  const value = Number(item.progress);
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

export function JobOverlay() {
  const { t } = useI18n();
  const toast = useToast();
  const { job, overlayOpen, closeOverlay, dismissJob, cancelCurrent, startJob, pollError } = useJob();

  const [cancelling, setCancelling] = useState(false);
  const [retryOpen, setRetryOpen] = useState(false);
  const [retryFormat, setRetryFormat] = useState<'mp3' | 'flac'>('flac');
  const [retryBitrate, setRetryBitrate] = useState('320');
  const [retryRate, setRetryRate] = useState('44100');
  const [retryBits, setRetryBits] = useState<'16' | '24'>('16');
  const [retryError, setRetryError] = useState<string | null>(null);
  const [retryBusy, setRetryBusy] = useState(false);
  const [retryLoading, setRetryLoading] = useState(false);
  const jobIdRef = useRef<string | null>(null);

  const jobId = job?.id ?? null;
  useEffect(() => {
    if (jobIdRef.current !== jobId) {
      jobIdRef.current = jobId;
      setRetryOpen(false);
      setRetryError(null);
      setCancelling(false);
      setRetryBusy(false);
      setRetryLoading(false);
    }
  }, [jobId]);

  if (!job) return null;

  const finished = job.status !== 'running';
  const processed = job.items.filter(
    (item) => item.status === 'success' || item.status === 'failed' || item.status === 'cancelled',
  ).length;
  const overall = job.total > 0 ? Math.min(1, job.items.reduce((sum, item) => sum + itemFraction(item), 0) / job.total) : 0;
  const overallPct = Math.round(overall * 100);
  const failedItems = job.items.filter((item) => item.status === 'failed');
  const cancelledFlag = job.cancel_requested && job.status === 'running';

  const handleClose = () => {
    if (job.status === 'running') closeOverlay();
    else dismissJob();
  };

  const handleCancel = async () => {
    if (cancelling || job.cancel_requested) return;
    setCancelling(true);
    try {
      await cancelCurrent();
    } catch {
      /* toast handled in provider */
    } finally {
      setCancelling(false);
    }
  };

  const openRetry = async () => {
    if (retryLoading) return;
    setRetryLoading(true);
    setRetryError(null);
    let settingsTranscode = null;
    try {
      const res = await api.getSettings();
      settingsTranscode = res.config.transcode;
    } catch {
      settingsTranscode = null;
    }
    const init = jobTranscodeInitial(job.transcode, settingsTranscode);
    setRetryFormat(init.format ?? 'flac');
    setRetryBitrate(String(init.mp3_bitrate_kbps ?? 320));
    setRetryRate(String(init.flac_sample_rate_hz ?? 44100));
    setRetryBits(String(init.flac_bits_per_sample ?? 16) === '24' ? '24' : '16');
    setRetryOpen(true);
    setRetryLoading(false);
  };

  const submitRetry = async (event: React.FormEvent) => {
    event.preventDefault();
    const bitrate = Number(retryBitrate);
    const rate = Number(retryRate);
    const bits = retryBits === '24' ? 24 : 16;
    const override: TranscodeOverride = {
      format: retryFormat,
      mp3_bitrate_kbps: bitrate,
      flac_sample_rate_hz: rate,
      flac_bits_per_sample: bits,
    };
    if (!Number.isInteger(bitrate) || !Number.isInteger(rate) || !validateTranscode(override)) {
      setRetryError(t('job.retryValidate'));
      return;
    }
    setRetryBusy(true);
    setRetryError(null);
    try {
      const failedIds = failedItems.map((item) => item.track_id);
      await startJob(failedIds, { transcode: override, openOverlay: true });
      setRetryOpen(false);
      toast.success(t('job.retryStarted'));
    } catch (error) {
      const code = isApiError(error) ? error.code : 'unknown_error';
      toast.error(errorMessage(t, code));
    } finally {
      setRetryBusy(false);
    }
  };

  const statusHeading =
    job.status === 'running'
      ? t('job.status.running')
      : job.status === 'completed'
        ? t('job.status.completed')
        : t('job.status.cancelled');

  return (
    <Modal
      open={overlayOpen}
      onClose={handleClose}
      size="xl"
      testId="job-overlay"
      labelledBy="job-overlay-title"
      className="job-modal"
      dataAttrs={{ 'data-job-id': job.id, 'data-job-status': job.status }}
    >
      <div className="job">
        <header className="job__head">
          <div className="job__head-text">
            <p className="micro eyebrow">
              {t('micro.press')} · {t('job.jobId')} {job.id.slice(0, 8).toUpperCase()}
            </p>
            <h2 id="job-overlay-title" className="job__title">
              {statusHeading}
              {cancelledFlag ? <span className="job__substate">{t('job.cancelRequested')}</span> : null}
            </h2>
          </div>
          <div className="job__head-side">
            <span className={'chip chip--job-' + job.status}>
              <span className="chip__dot" aria-hidden="true" />
              {statusHeading}
            </span>
            <button
              type="button"
              className="icon-btn"
              data-testid="job-close"
              aria-label={job.status === 'running' ? t('job.hide') : t('job.close')}
              title={job.status === 'running' ? t('job.hide') : t('job.close')}
              onClick={handleClose}
            >
              <X size={18} aria-hidden="true" />
            </button>
          </div>
        </header>

        <div className="job__summary" data-testid="job-summary">
          <div className="job__progress-block">
            <div className="job__progress-top">
              <span className="micro">{t('job.overall')}</span>
              <span className="job__pct">{overallPct}<span>%</span></span>
            </div>
            <div className="job__progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={overallPct} aria-label={t('job.overall')}>
              <span style={{ width: overallPct + '%' }} />
            </div>
            <p className="job__counter mono">{t('job.counter', { done: processed, total: job.total })}</p>
          </div>
          <div className="job__stats">
            <div className="job__stat">
              <span className="job__stat-num">{job.success_count}</span>
              <span className="job__stat-label micro">{t('job.successCount')}</span>
            </div>
            <div className={'job__stat' + (job.failed_count > 0 ? ' is-bad' : '')}>
              <span className="job__stat-num">{job.failed_count}</span>
              <span className="job__stat-label micro">{t('job.failedCount')}</span>
            </div>
            <div className="job__stat">
              <span className="job__stat-num">{job.cancelled_count}</span>
              <span className="job__stat-label micro">{t('job.cancelledCount')}</span>
            </div>
          </div>
        </div>

        <p className="job__recipe mono">
          <Layers size={13} aria-hidden="true" />
          {transcodeSummary(job.transcode, t)}
          {job.transcode.forced ? ' · ' + t('job.forced') : ''}
        </p>

        {pollError ? (
          <p className="notice notice--warn" role="status">
            <Loader2 size={14} className="spin" aria-hidden="true" />
            {t('job.pollError')}
          </p>
        ) : null}

        <ul className="job__items">
          {job.items.map((item, index) => {
            const titleInfo = titleFromParts(item.title, item.source_path, t('library.untitled'));
            const fraction = itemFraction(item);
            const pct = Math.round(fraction * 100);
            const StatusIcon =
              item.status === 'success'
                ? CheckCircle2
                : item.status === 'failed'
                  ? XCircle
                  : item.status === 'cancelled'
                    ? MinusCircle
                    : item.status === 'running'
                      ? Loader2
                      : Circle;
            return (
              <li
                key={item.track_id}
                className={'job-item is-' + item.status}
                data-testid="job-item"
                data-track-id={item.track_id}
                data-status={item.status}
                data-stage={item.stage}
                data-progress={String(item.progress)}
              >
                <span className="job-item__idx mono">{String(index + 1).padStart(2, '0')}</span>
                <div className="job-item__body">
                  <div className="job-item__top">
                    <span className={'job-item__title' + (titleInfo.fallback ? ' title-fallback' : '')}>
                      {titleInfo.title}
                      {item.artist ? <span className="job-item__artist">{item.artist}</span> : null}
                    </span>
                    <span className={'mode-badge ' + (item.will_transcode ? 'mode-badge--transcode' : 'mode-badge--copy')}>
                      {item.will_transcode ? t('publish.transcodeBadge') : t('publish.copyBadge')}
                    </span>
                  </div>
                  <div className="job-item__track">
                    <div className="job-item__bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
                      <span style={{ width: pct + '%' }} />
                    </div>
                    <span className="job-item__stage">
                      {t(stageKey(item.stage))}
                      <span className="job-item__sep">·</span>
                      <span className="mono">{pct}%</span>
                    </span>
                  </div>
                  {item.status === 'failed' ? (
                    <p className="job-item__error">
                      <AlertTriangle size={13} aria-hidden="true" />
                      <span>{t(jobErrorKey(item.error_code))}</span>
                      {item.error_code ? <code>{item.error_code}</code> : null}
                    </p>
                  ) : null}
                  {item.status === 'success' && item.short_hash ? (
                    <p className="job-item__hash mono">/s/{item.short_hash}</p>
                  ) : null}
                </div>
                <span className={'job-item__icon is-' + item.status} title={t(itemStatusKey(item.status))}>
                  <StatusIcon size={19} className={item.status === 'running' ? 'spin' : undefined} aria-hidden="true" />
                  <span className="sr-only">{t(itemStatusKey(item.status))}</span>
                </span>
              </li>
            );
          })}
        </ul>

        {finished && failedItems.length > 0 ? (
          <section className="job-failures" aria-label={t('job.failuresTitle')}>
            <div className="job-failures__head">
              <h3 className="job-failures__title">
                <AlertTriangle size={15} aria-hidden="true" />
                {t('job.failuresTitle')}
                <span className="mono">({failedItems.length})</span>
              </h3>
              {!retryOpen ? (
                <button
                  type="button"
                  className="btn btn--accent btn--sm"
                  data-testid="job-retry-open"
                  onClick={() => void openRetry()}
                  disabled={retryLoading}
                >
                  {retryLoading ? <Loader2 size={14} className="spin" aria-hidden="true" /> : <RotateCcw size={14} aria-hidden="true" />}
                  {t('job.retryOpen')}
                </button>
              ) : null}
            </div>
            {retryOpen ? (
              <form className="retry-form" data-testid="retry-form" onSubmit={submitRetry}>
                <div className="retry-form__intro">
                  <h4>{t('job.retryTitle')}</h4>
                  <p>{t('job.retryLead')}</p>
                  <p className="retry-form__note">{t('job.retryForcedNote')}</p>
                </div>
                <div className="retry-form__grid">
                  <div className="field field--tight">
                    <label className="field__label" htmlFor="retry-format">{t('job.retryFormat')}</label>
                    <select
                      id="retry-format"
                      name="retry.format"
                      className="input"
                      data-testid="retry-format"
                      value={retryFormat}
                      onChange={(event) => setRetryFormat(event.target.value === 'mp3' ? 'mp3' : 'flac')}
                      disabled={retryBusy}
                    >
                      <option value="flac">FLAC</option>
                      <option value="mp3">MP3</option>
                    </select>
                  </div>
                  <div className={'field field--tight' + (retryFormat === 'mp3' ? ' is-active' : ' is-dim')}>
                    <label className="field__label" htmlFor="retry-bitrate">{t('job.retryBitrate')}</label>
                    <input
                      id="retry-bitrate"
                      name="retry.mp3_bitrate_kbps"
                      className="input"
                      data-testid="retry-bitrate"
                      type="number"
                      min={32}
                      max={320}
                      step={1}
                      value={retryBitrate}
                      onChange={(event) => setRetryBitrate(event.target.value)}
                      disabled={retryBusy}
                    />
                  </div>
                  <div className={'field field--tight' + (retryFormat === 'flac' ? ' is-active' : ' is-dim')}>
                    <label className="field__label" htmlFor="retry-rate">{t('job.retrySampleRate')}</label>
                    <input
                      id="retry-rate"
                      name="retry.flac_sample_rate_hz"
                      className="input"
                      data-testid="retry-sample-rate"
                      type="number"
                      min={8000}
                      max={192000}
                      step={1}
                      value={retryRate}
                      onChange={(event) => setRetryRate(event.target.value)}
                      disabled={retryBusy}
                    />
                  </div>
                  <div className={'field field--tight' + (retryFormat === 'flac' ? ' is-active' : ' is-dim')}>
                    <label className="field__label" htmlFor="retry-bits">{t('job.retryBits')}</label>
                    <select
                      id="retry-bits"
                      name="retry.flac_bits_per_sample"
                      className="input"
                      data-testid="retry-bits"
                      value={retryBits}
                      onChange={(event) => setRetryBits(event.target.value === '24' ? '24' : '16')}
                      disabled={retryBusy}
                    >
                      <option value="16">16-bit</option>
                      <option value="24">24-bit</option>
                    </select>
                  </div>
                </div>
                {retryError ? <p className="field__error" role="alert">{retryError}</p> : null}
                <div className="retry-form__actions">
                  <button
                    type="button"
                    className="btn btn--ghost btn--sm"
                    data-testid="retry-cancel"
                    onClick={() => setRetryOpen(false)}
                    disabled={retryBusy}
                  >
                    {t('job.retryCancel')}
                  </button>
                  <button type="submit" className="btn btn--accent btn--sm" data-testid="retry-submit" disabled={retryBusy}>
                    {retryBusy ? <Loader2 size={14} className="spin" aria-hidden="true" /> : <RotateCcw size={14} aria-hidden="true" />}
                    {t('job.retrySubmit')}
                  </button>
                </div>
              </form>
            ) : null}
          </section>
        ) : null}

        <footer className="job__foot">
          {job.status === 'running' ? (
            <>
              <p className="job__hint">{t('job.keepRunningHint')}</p>
              <button
                type="button"
                className="btn btn--danger"
                data-testid="job-cancel"
                onClick={() => void handleCancel()}
                disabled={cancelling || job.cancel_requested}
              >
                {cancelling || job.cancel_requested ? (
                  <Loader2 size={15} className="spin" aria-hidden="true" />
                ) : (
                  <XCircle size={15} aria-hidden="true" />
                )}
                {cancelling || job.cancel_requested ? t('job.cancelling') : t('job.cancelRun')}
              </button>
            </>
          ) : (
            <>
              <div className="job__summary-lines">
                {job.success_count > 0 ? (
                  <p className="job__line job__line--ok">{t('job.summary.success', { n: job.success_count })}</p>
                ) : null}
                {job.failed_count > 0 ? (
                  <p className="job__line job__line--bad">{t('job.summary.failed', { n: job.failed_count })}</p>
                ) : null}
                {job.cancelled_count > 0 ? (
                  <p className="job__line">{t('job.summary.cancelled', { n: job.cancelled_count })}</p>
                ) : null}
              </div>
              <button
                type="button"
                className="btn btn--accent"
                data-testid="job-done"
                onClick={dismissJob}
              >
                {t('job.close')}
              </button>
            </>
          )}
        </footer>
      </div>
    </Modal>
  );
}
