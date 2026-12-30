import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Copy,
  Download,
  FileText,
  Loader2,
  Printer,
  RefreshCw,
  Trash2,
  X,
} from 'lucide-react';
import { api, errorCode } from '../lib/api';
import { copyText } from '../lib/clipboard';
import { Sleeve, sleeveSeedForTrack } from '../lib/covers';
import {
  displayTitleFor,
  formatDuration,
  formatLocalDateSeconds,
  pluralizeArtists,
  titleFromParts,
} from '../lib/format';
import { errorMessage, jobErrorKey, useI18n, type MessageKey } from '../lib/i18n';
import { useJob } from '../lib/job';
import { useToast } from '../lib/toast';
import type { Job, PrintResult, Track } from '../lib/types';
import { EmptyState } from '../components/EmptyState';
import { Skeleton, SkeletonList } from '../components/Skeleton';
import { InvalidBadge, StatusChip } from '../components/StatusChip';

type Stage = 'select' | 'publishing' | 'failed' | 'rendering' | 'done';

interface FailedEntry {
  id: number;
  code: string | null;
}

const PRINT_STORAGE_KEY = 'nm.printIds';

function readPrintIds(): number[] {
  try {
    const raw = sessionStorage.getItem(PRINT_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const ids: number[] = [];
    for (const value of parsed) {
      const num = Number(value);
      if (Number.isInteger(num) && num > 0 && !ids.includes(num)) ids.push(num);
    }
    return ids;
  } catch {
    return [];
  }
}

function writePrintIds(ids: number[]): void {
  try {
    if (ids.length === 0) sessionStorage.removeItem(PRINT_STORAGE_KEY);
    else sessionStorage.setItem(PRINT_STORAGE_KEY, JSON.stringify(ids));
  } catch {
    /* ignore */
  }
}

function jobFraction(job: Job): number {
  if (job.total <= 0) return 0;
  let sum = 0;
  for (const item of job.items) {
    if (item.status === 'success' || item.status === 'failed' || item.status === 'cancelled') sum += 1;
    else sum += Math.min(1, Math.max(0, Number(item.progress) || 0));
  }
  return Math.min(1, sum / job.total);
}

export function PrintPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const jobCtx = useJob();

  const [selectedIds, setSelectedIds] = useState<number[]>(() => readPrintIds());
  const [tracks, setTracks] = useState<Track[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [include, setInclude] = useState<Record<number, boolean>>({});
  const [publishChoice, setPublishChoice] = useState<Record<number, boolean>>({});
  const [stage, setStage] = useState<Stage>('select');
  const [printJobId, setPrintJobId] = useState<string | null>(null);
  const [publishIds, setPublishIds] = useState<number[]>([]);
  const [expectedIdsRef] = useState<{ current: number[] }>(() => ({ current: [] }));
  const [failedList, setFailedList] = useState<FailedEntry[]>([]);
  const [result, setResult] = useState<PrintResult | null>(null);
  const [resultIds, setResultIds] = useState<number[] | null>(null);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | undefined>(undefined);

  const tRef = useRef(t);
  const toastRef = useRef(toast);
  const resultRef = useRef<PrintResult | null>(null);
  const loadTracksRef = useRef<() => Promise<void>>(async () => undefined);
  tRef.current = t;
  toastRef.current = toast;
  resultRef.current = result;

  const loadTracks = useCallback(async () => {
    try {
      const data = await api.tracks();
      setTracks(data.tracks);
      setLoadError(false);
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);
  loadTracksRef.current = loadTracks;

  useEffect(() => {
    void loadTracksRef.current();
  }, []);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== undefined) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const trackById = useMemo(() => {
    const map = new Map<number, Track>();
    for (const track of tracks) map.set(track.id, track);
    return map;
  }, [tracks]);

  const slips = useMemo(
    () => selectedIds.map((id) => trackById.get(id)).filter((track): track is Track => Boolean(track)),
    [selectedIds, trackById],
  );

  useEffect(() => {
    if (loading || loadError) return;
    const validIds = new Set(slips.map((track) => track.id));
    if (validIds.size !== selectedIds.length) {
      const next = selectedIds.filter((id) => validIds.has(id));
      setSelectedIds(next);
      writePrintIds(next);
    }
  }, [loading, loadError, slips, selectedIds]);

  const includedSlips = useMemo(() => slips.filter((track) => include[track.id] !== false), [slips, include]);
  const publishTargets = useMemo(
    () => includedSlips.filter((track) => track.status === 'unpublished' && publishChoice[track.id] !== false),
    [includedSlips, publishChoice],
  );
  const readyCount = includedSlips.filter((track) => track.status !== 'unpublished').length;
  const unpublishedPlanned = publishTargets.length;

  const eligibleNowIds = useMemo(
    () =>
      includedSlips
        .filter(
          (track) =>
            track.status === 'published' ||
            track.status === 'withdrawn' ||
            (track.status === 'unpublished' && publishChoice[track.id] !== false && resultIds !== null && resultIds.includes(track.id)),
        )
        .map((track) => track.id),
    [includedSlips, publishChoice, resultIds],
  );

  const stale = useMemo(() => {
    if (!result || !resultIds) return false;
    const a = [...eligibleNowIds].sort((x, y) => x - y);
    const b = [...resultIds].sort((x, y) => x - y);
    if (a.length !== b.length) return true;
    for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) return true;
    return false;
  }, [result, resultIds, eligibleNowIds]);

  const doRender = useCallback(async (ids: number[]) => {
    if (ids.length === 0) {
      toastRef.current.error(tRef.current('print.emptyResult'));
      setStage('select');
      return;
    }
    setStage('rendering');
    setRenderError(null);
    try {
      const res = await api.renderPrint(ids);
      setResult(res);
      setResultIds(ids);
      setStage('done');
      void loadTracksRef.current();
    } catch (error) {
      setRenderError(errorMessage(tRef.current, errorCode(error)));
      toastRef.current.error(tRef.current('print.renderError'));
      setStage(resultRef.current ? 'done' : 'select');
    }
  }, []);

  const handleStart = async () => {
    if (stage === 'publishing' || stage === 'rendering') return;
    if (slips.length === 0) return;
    const targets = publishTargets;
    const baseIds = includedSlips
      .filter((track) => track.status === 'published' || track.status === 'withdrawn')
      .map((track) => track.id);
    setFailedList([]);
    setRenderError(null);
    if (targets.length === 0) {
      if (baseIds.length === 0) {
        toast.error(t('print.emptyResult'));
        return;
      }
      await doRender(baseIds);
      return;
    }
    const expected = includedSlips
      .filter((track) => track.status !== 'unpublished' || publishChoice[track.id] !== false)
      .map((track) => track.id);
    expectedIdsRef.current = expected;
    setPublishIds(targets.map((track) => track.id));
    setStage('publishing');
    try {
      const created = await jobCtx.startJob(
        targets.map((track) => track.id),
        { openOverlay: false },
      );
      setPrintJobId(created.id);
    } catch (error) {
      setStage('select');
      toast.error(errorMessage(t, errorCode(error)));
    }
  };

  const job = jobCtx.job;
  useEffect(() => {
    if (stage !== 'publishing' || !printJobId) return;
    if (!job || job.id !== printJobId || job.status === 'running') return;
    const itemById = new Map(job.items.map((item) => [item.track_id, item]));
    const failed: FailedEntry[] = [];
    for (const id of publishIds) {
      const item = itemById.get(id);
      if (!item || item.status !== 'success') {
        failed.push({
          id,
          code: item?.error_code ?? (item?.status === 'cancelled' || job.status === 'cancelled' ? 'cancelled' : null),
        });
      }
    }
    if (failed.length > 0) {
      setFailedList(failed);
      setStage('failed');
      return;
    }
    void doRender(expectedIdsRef.current);
  }, [stage, printJobId, job, publishIds, doRender]);

  const removeFailedAndContinue = () => {
    if (failedList.length === 0) return;
    const failedSet = new Set(failedList.map((entry) => entry.id));
    setInclude((prev) => {
      const next = { ...prev };
      for (const id of failedSet) next[id] = false;
      return next;
    });
    setPublishChoice((prev) => {
      const next = { ...prev };
      for (const id of failedSet) next[id] = false;
      return next;
    });
    const remaining = expectedIdsRef.current.filter((id) => !failedSet.has(id));
    setFailedList([]);
    setPrintJobId(null);
    if (remaining.length === 0) {
      setStage('select');
      toast.error(t('print.emptyResult'));
      return;
    }
    void doRender(remaining);
  };

  const stopPrinting = () => {
    setFailedList([]);
    setPrintJobId(null);
    setStage('select');
  };

  const removeSlip = (id: number) => {
    const next = selectedIds.filter((value) => value !== id);
    setSelectedIds(next);
    writePrintIds(next);
  };

  const clearSelection = () => {
    setSelectedIds([]);
    writePrintIds([]);
    setInclude({});
    setPublishChoice({});
    setResult(null);
    setResultIds(null);
    setFailedList([]);
    setRenderError(null);
    setPrintJobId(null);
    setStage('select');
    toast.info(t('print.clearedToast'));
  };

  const handleCopy = async () => {
    if (!result) return;
    const ok = await copyText(result.text);
    if (ok) {
      setCopied(true);
      toast.success(t('print.copied'));
      if (copyTimerRef.current !== undefined) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => setCopied(false), 1800);
    } else {
      toast.error(t('print.copyFailed'));
    }
  };

  const handleDownload = () => {
    if (!result) return;
    const blob = new Blob([result.text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'netmusic-playlist-' + result.rendered_at.replace(/[:]/g, '-') + '.txt';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const busy = stage === 'publishing' || stage === 'rendering';
  const failedTracks = failedList
    .map((entry) => ({ entry, track: trackById.get(entry.id) }))
    .filter((item) => Boolean(item.track));
  const hasResult = result !== null;
  const step1State = hasResult || busy || stage === 'failed' ? 'done' : 'current';
  const step2State = hasResult && stage !== 'rendering' ? 'done' : busy || stage === 'failed' ? 'current' : 'pending';
  const step3State = hasResult && stage !== 'rendering' ? 'done' : stage === 'rendering' ? 'current' : 'pending';
  const jobProgress = job && job.id === printJobId ? jobFraction(job) : 0;
  const jobProcessed = job && job.id === printJobId
    ? job.items.filter((item) => item.status === 'success' || item.status === 'failed' || item.status === 'cancelled').length
    : 0;
  const startLabel = publishTargets.length > 0 ? t('print.start') : t('print.startNoPublish');
  const startDisabled = busy || slips.length === 0 || includedSlips.length === 0;

  const steps: { key: MessageKey; state: string }[] = [
    { key: 'print.flowStep1', state: step1State },
    { key: 'print.flowStep2', state: step2State },
    { key: 'print.flowStep3', state: step3State },
  ];

  return (
    <section className="page print-page" data-testid="print-page">
      <header className="page-head">
        <div className="page-head__main">
          <p className="micro eyebrow">
            <span className="eyebrow__mark" aria-hidden="true" />
            {t('micro.print')}
          </p>
          <h1 className="page-title">
            {t('print.title')}
            <span className="page-title__alt">{t('print.titleAlt')}</span>
          </h1>
          <p className="page-lede">{t('print.lede')}</p>
        </div>
        <ol className="print-steps" aria-label={t('print.flowStepAria')}>
          {steps.map((step, index) => (
            <li key={step.key} className={'print-step is-' + step.state}>
              <span className="print-step__dot" aria-hidden="true">
                {step.state === 'done' ? <Check size={12} /> : String(index + 1)}
              </span>
              <span className="print-step__label">{t(step.key)}</span>
            </li>
          ))}
        </ol>
      </header>

      {loading ? (
        <div className="print-layout">
          <div className="print-col">
            <Skeleton className="skeleton--line skeleton--w40" />
            <SkeletonList rows={3} />
          </div>
          <div className="print-col">
            <Skeleton className="skeleton--paper" />
          </div>
        </div>
      ) : loadError ? (
        <EmptyState
          tone="error"
          index="ERR"
          icon={<AlertTriangle size={30} />}
          title={t('library.errorTitle')}
          body={t('library.errorBody')}
          action={
            <button
              type="button"
              className="btn btn--accent"
              onClick={() => {
                setLoading(true);
                void loadTracks();
              }}
            >
              <RefreshCw size={15} aria-hidden="true" />
              {t('common.retry')}
            </button>
          }
        />
      ) : slips.length === 0 ? (
        <div className="print-empty-wrap">
          <EmptyState
            icon={<Printer size={34} />}
            title={t('print.emptyTitle')}
            body={t('print.emptyBody')}
            testId="print-empty"
            action={
              <Link to="/" className="btn btn--accent">
                <ArrowLeft size={15} aria-hidden="true" />
                {t('print.emptyCta')}
              </Link>
            }
          />
        </div>
      ) : (
        <div className="print-layout">
          <div className="print-col print-col--slips">
            <div className="print-col__head">
              <div>
                <p className="micro eyebrow">SLIPS / 入单</p>
                <h2 className="section-title">{t('print.selectionTitle')}</h2>
              </div>
              <p className="print-meta mono">
                {t('print.selectionMeta', {
                  n: slips.length,
                  ready: readyCount,
                  unpublished: unpublishedPlanned,
                })}
              </p>
            </div>

            {stage === 'failed' && failedTracks.length > 0 ? (
              <div className="print-failed" role="alert" data-testid="print-failed-panel">
                <div className="print-failed__head">
                  <AlertTriangle size={18} aria-hidden="true" />
                  <h3>{t('print.failedTitle', { n: failedTracks.length })}</h3>
                </div>
                <p className="print-failed__lead">{t('print.failedLead')}</p>
                <ul className="print-failed__list">
                  {failedTracks.map(({ entry, track }) => {
                    const tr = track as Track;
                    const titleInfo = displayTitleFor(tr, t('library.untitled'));
                    return (
                      <li key={entry.id}>
                        <span className={'print-failed__title' + (titleInfo.fallback ? ' title-fallback' : '')}>
                          {titleInfo.title}
                        </span>
                        <span className="print-failed__err">
                          {t(jobErrorKey(entry.code))}
                          {entry.code ? <code>{entry.code}</code> : null}
                        </span>
                      </li>
                    );
                  })}
                </ul>
                <div className="print-failed__actions">
                  <button
                    type="button"
                    className="btn btn--ghost btn--sm"
                    data-testid="print-stop"
                    onClick={stopPrinting}
                  >
                    {t('print.stop')}
                  </button>
                  <button
                    type="button"
                    className="btn btn--accent btn--sm"
                    data-testid="print-remove-failed"
                    onClick={removeFailedAndContinue}
                  >
                    {t('print.removeFailed')}
                  </button>
                </div>
              </div>
            ) : null}

            {stage === 'publishing' ? (
              <div className="print-progress" data-testid="print-progress" role="status" aria-live="polite">
                <div className="print-progress__head">
                  <Loader2 size={16} className="spin" aria-hidden="true" />
                  <span>{t('print.publishingTitle')}</span>
                  <strong className="mono">
                    {jobProcessed}/{publishIds.length}
                  </strong>
                </div>
                <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(jobProgress * 100)}>
                  <span style={{ width: Math.round(jobProgress * 100) + '%' }} />
                </div>
                <p className="print-progress__note micro">{t('print.waiting')}</p>
                {job && job.id === printJobId ? (
                  <ul className="print-progress__items">
                    {job.items
                      .filter((item) => publishIds.includes(item.track_id))
                      .map((item) => {
                        const titleInfo = titleFromParts(item.title, item.source_path, t('library.untitled'));
                        return (
                        <li key={item.track_id} className={'is-' + item.status}>
                          <span className={'print-progress__title' + (titleInfo.fallback ? ' title-fallback' : '')}>
                            {titleInfo.title}
                          </span>
                          <span className="print-progress__stage micro">
                            {item.status === 'success'
                              ? t('job.itemStatus.success')
                              : item.status === 'failed'
                                ? t('job.itemStatus.failed')
                                : item.status === 'cancelled'
                                  ? t('job.itemStatus.cancelled')
                                  : Math.round(Math.min(1, Math.max(0, Number(item.progress) || 0)) * 100) + '%'}
                          </span>
                        </li>
                        );
                      })}
                  </ul>
                ) : null}
              </div>
            ) : null}

            <ul className="slip-list">
              {slips.map((track, index) => {
                const meta = track.metadata;
                const titleInfo = displayTitleFor(track, t('library.untitled'));
                const title = titleInfo.title;
                const artist = pluralizeArtists(meta.artists) || t('library.unknownArtist');
                const isIncluded = include[track.id] !== false;
                const publishOff = track.status === 'unpublished' && publishChoice[track.id] === false;
                const effectivelyIncluded = isIncluded && !publishOff;
                const seed = sleeveSeedForTrack(track);
                const failedEntry = failedList.find((entry) => entry.id === track.id);
                let note: string;
                if (track.status === 'unpublished') {
                  note = publishOff || !isIncluded ? t('print.slipExcludedUnpublished') : t('print.slipWillPublish');
                } else if (!isIncluded) {
                  note = t('print.slipExcluded');
                } else {
                  note = track.status === 'published' ? t('print.slipPublished') : t('print.slipWithdrawn');
                }
                return (
                  <li
                    key={track.id}
                    className={
                      'slip slip--' + track.status +
                      (effectivelyIncluded ? '' : ' is-excluded') +
                      (failedEntry ? ' is-failed' : '')
                    }
                    data-testid="print-item"
                    data-track-id={track.id}
                    data-kind={track.status}
                    data-status={track.status}
                    data-included={effectivelyIncluded ? 'true' : 'false'}
                  >
                    <span className="slip__no mono" aria-hidden="true">
                      {String(index + 1).padStart(2, '0')}
                    </span>
                    <Sleeve
                      seed={seed}
                      coverUrl={track.cover_url}
                      hasCover={track.has_cover}
                      alt={t('library.coverAlt', { title })}
                      className="slip__sleeve"
                    />
                    <div className="slip__body">
                      <p className={'slip__title' + (titleInfo.fallback ? ' title-fallback' : '')}>{title}</p>
                      <p className="slip__sub">
                        {artist}
                        <span aria-hidden="true"> · </span>
                        {meta.album || t('library.noAlbum')}
                        <span aria-hidden="true"> · </span>
                        <span className="mono">{formatDuration(track.duration_seconds ?? meta.duration_seconds)}</span>
                      </p>
                      <div className="slip__tags">
                        <StatusChip status={track.status} small />
                        {track.source_invalid ? <InvalidBadge small /> : null}
                        {track.status === 'unpublished' ? (
                          <span
                            className={
                              'mode-badge ' +
                              (track.publish_mode === 'transcode' ? 'mode-badge--transcode' : 'mode-badge--copy')
                            }
                          >
                            {track.publish_mode === 'transcode' ? t('publish.transcodeBadge') : t('publish.copyBadge')}
                          </span>
                        ) : null}
                        {track.short_hash ? <code className="slip__hash">/{track.short_hash}</code> : null}
                      </div>
                      <p className="slip__note">
                        {failedEntry ? (
                          <>
                            <AlertTriangle size={12} aria-hidden="true" />
                            {t(jobErrorKey(failedEntry.code))}
                          </>
                        ) : (
                          note
                        )}
                        {track.source_invalid && track.status !== 'unpublished' ? (
                          <span className="slip__invalid-note"> · {t('print.slipInvalid')}</span>
                        ) : null}
                      </p>
                    </div>
                    <div className="slip__controls">
                      {track.status === 'unpublished' ? (
                        <label className="check check--sm">
                          <input
                            type="checkbox"
                            data-testid="print-publish-checkbox"
                            checked={publishChoice[track.id] !== false}
                            onChange={(event) =>
                              setPublishChoice((prev) => ({ ...prev, [track.id]: event.target.checked }))
                            }
                            aria-label={t('print.publishCheckboxAria', { title })}
                            disabled={busy}
                          />
                          <span className="check__box" aria-hidden="true" />
                          <span className="check__label">{t('print.publishCheckbox')}</span>
                        </label>
                      ) : (
                        <label className="check check--sm">
                          <input
                            type="checkbox"
                            data-testid="print-include-checkbox"
                            checked={include[track.id] !== false}
                            onChange={(event) =>
                              setInclude((prev) => ({ ...prev, [track.id]: event.target.checked }))
                            }
                            aria-label={t('print.includeAria', { title })}
                            disabled={busy}
                          />
                          <span className="check__box" aria-hidden="true" />
                          <span className="check__label">{t('print.include')}</span>
                        </label>
                      )}
                      <button
                        type="button"
                        className="mini-btn"
                        data-testid="print-remove"
                        aria-label={t('print.removeAria', { title })}
                        onClick={() => removeSlip(track.id)}
                        disabled={busy}
                      >
                        <X size={13} aria-hidden="true" />
                        {t('print.remove')}
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>

            <div className="print-actions">
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                data-testid="print-clear"
                onClick={clearSelection}
                disabled={busy}
              >
                <Trash2 size={14} aria-hidden="true" />
                {t('print.clear')}
              </button>
              <button
                type="button"
                className="btn btn--accent btn--lg"
                data-testid="print-start"
                onClick={() => void handleStart()}
                disabled={startDisabled}
              >
                {busy ? (
                  <Loader2 size={16} className="spin" aria-hidden="true" />
                ) : (
                  <FileText size={16} aria-hidden="true" />
                )}
                {stage === 'rendering' ? t('print.rendering') : stage === 'publishing' ? t('print.starting') : startLabel}
              </button>
            </div>
          </div>

          <div className="print-col print-col--sheet">
            {hasResult && result ? (
              <>
                <div className="sheet-bar">
                  <div className="sheet-bar__left">
                    <p className="micro eyebrow">SHEET / 纸质歌单</p>
                    {stale ? null : (
                      <p className="sheet-bar__stamp-label mono">
                        {t('print.snapshot')} · {formatLocalDateSeconds(result.rendered_at, lang)}
                      </p>
                    )}
                  </div>
                  <div className="sheet-bar__actions">
                    <button
                      type="button"
                      className="btn btn--ghost btn--sm"
                      data-testid="print-regenerate"
                      onClick={() => void handleStart()}
                      disabled={busy}
                    >
                      <RefreshCw size={14} className={busy ? 'spin' : undefined} aria-hidden="true" />
                      {busy ? t('print.regenerating') : t('print.regenerate')}
                    </button>
                    <button
                      type="button"
                      className="btn btn--ghost btn--sm"
                      data-testid="print-download"
                      onClick={handleDownload}
                    >
                      <Download size={14} aria-hidden="true" />
                      {t('print.download')}
                    </button>
                    <button
                      type="button"
                      className="btn btn--accent btn--sm"
                      data-testid="print-copy"
                      onClick={() => void handleCopy()}
                    >
                      {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
                      {copied ? t('common.copied') : t('print.copy')}
                    </button>
                  </div>
                </div>
                {stale ? (
                  <p className="notice notice--info" role="status">
                    {t('print.staleHint')}
                  </p>
                ) : null}
                {renderError ? (
                  <p className="notice notice--warn" role="alert">
                    {t('print.keptSnapshot')}
                  </p>
                ) : null}
                {result.excluded.length > 0 ? (
                  <p className="notice notice--warn" role="status">
                    {t('print.excludedNote', { n: result.excluded.length })}
                  </p>
                ) : null}
                <article
                  className={'paper' + (busy ? ' is-busy' : '')}
                  data-testid="print-sheet"
                  aria-label={t('print.paperAria')}
                  aria-busy={busy}
                >
                  <div className="paper__perf paper__perf--top" aria-hidden="true" />
                  <header className="paper__head">
                    <div className="paper__head-left">
                      <p className="paper__kicker">{t('print.sheetKicker')}</p>
                      <h2 className="paper__title">{t('print.sheetTitle')}</h2>
                    </div>
                    <div className="paper__stamp" aria-hidden="true">
                      <span className="paper__stamp-top">{t('print.snapshot')}</span>
                      <span className="paper__stamp-mid">午夜</span>
                      <span className="paper__stamp-bot">VERIFIED</span>
                    </div>
                  </header>
                  <p className="paper__meta">
                    <span>{t('print.count', { n: result.included_track_ids.length })}</span>
                    <span aria-hidden="true">·</span>
                    <span>{t('print.renderedAt', { time: formatLocalDateSeconds(result.rendered_at, lang) })}</span>
                    <span aria-hidden="true">·</span>
                    <span>{t('print.language', { lang: result.language })}</span>
                  </p>
                  <div className="paper__rule" aria-hidden="true" />
                  <pre className="paper__text" data-testid="print-text">{result.text}</pre>
                  <footer className="paper__foot">
                    <div className="paper__barcode" aria-hidden="true" />
                    <p className="paper__foot-line mono">
                      {result.rendered_at} · /s/ · MPR
                    </p>
                  </footer>
                  <div className="paper__perf paper__perf--bottom" aria-hidden="true" />
                  {busy ? (
                    <div className="paper__veil" role="status">
                      <Loader2 size={20} className="spin" aria-hidden="true" />
                      <span>{t('print.regenerating')}</span>
                    </div>
                  ) : null}
                </article>
              </>
            ) : (
              <div className="paper paper--empty" aria-hidden="true">
                <div className="paper__perf paper__perf--top" />
                <p className="paper__kicker">{t('print.sheetKicker')}</p>
                <h2 className="paper__title">{t('print.sheetTitle')}</h2>
                <div className="paper__ghost-lines">
                  <span />
                  <span />
                  <span />
                  <span />
                  <span />
                </div>
                <p className="paper__awaiting mono">
                  {stage === 'rendering' ? t('print.rendering') : t('print.awaitingPress')}
                </p>
                <div className="paper__perf paper__perf--bottom" />
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
