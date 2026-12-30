import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  Archive,
  ArrowUpDown,
  Copy,
  Disc3,
  Eye,
  FilePlus2,
  FolderSearch,
  Layers,
  Loader2,
  MoreHorizontal,
  Pause,
  Play,
  Printer,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import { api, errorCode } from '../lib/api';
import { copyText } from '../lib/clipboard';
import { Sleeve, sleeveSeedForTrack } from '../lib/covers';
import {
  displayTitleFor,
  formatDuration,
  formatLocalDate,
  formatLocalDay,
  pluralizeArtists,
  sortTitleFor,
} from '../lib/format';
import { errorMessage, statusKey, useI18n, type MessageKey } from '../lib/i18n';
import { useJob } from '../lib/job';
import { queueTrackFromTrack, usePlayer } from '../lib/player';
import { useToast } from '../lib/toast';
import type {
  SettingsResponse,
  Track,
  TrackCounts,
  TrackStatus,
} from '../lib/types';
import { AddTrackModal } from '../components/AddTrackModal';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { CopyButton } from '../components/CopyButton';
import { EmptyState } from '../components/EmptyState';
import { PublishConfirmDialog } from '../components/PublishConfirmDialog';
import { ScanModal } from '../components/ScanModal';
import { Skeleton, SkeletonList } from '../components/Skeleton';
import { InvalidBadge, StatusChip } from '../components/StatusChip';
import { TrackDetailModal } from '../components/TrackDetailModal';

type SortKey = 'added' | 'title' | 'artist' | 'album' | 'duration' | 'status';
type FilterKey = 'all' | 'unpublished' | 'published' | 'withdrawn' | 'invalid';
type ConfirmKind = 'withdraw' | 'restore' | 'deleteArchive' | 'delete';
type MenuAction =
  | 'details'
  | 'publish'
  | 'withdraw'
  | 'restore'
  | 'deleteArchive'
  | 'print'
  | 'copyUrl'
  | 'delete';

const FILTERS: FilterKey[] = ['all', 'unpublished', 'published', 'withdrawn', 'invalid'];
const SORTS: SortKey[] = ['added', 'title', 'artist', 'album', 'duration', 'status'];
const STATUS_ORDER: Record<TrackStatus, number> = { published: 0, withdrawn: 1, unpublished: 2 };

function filterLabel(t: (key: MessageKey, vars?: Record<string, string | number>) => string, key: FilterKey): string {
  if (key === 'all') return t('common.all');
  if (key === 'invalid') return t('status.source_invalid');
  return t(statusKey(key));
}

function trackTitle(track: Track, t: (key: MessageKey) => string): string {
  return displayTitleFor(track, t('library.untitled')).title;
}

export function LibraryPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const player = usePlayer();
  const { setQueue, playTrack, dropCurrentIfMissing } = player;
  const navigate = useNavigate();
  const jobCtx = useJob();

  const [tracks, setTracks] = useState<Track[]>([]);
  const [counts, setCounts] = useState<TrackCounts>({
    all: 0,
    unpublished: 0,
    published: 0,
    withdrawn: 0,
    source_invalid: 0,
  });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FilterKey>('all');
  const [sortKey, setSortKey] = useState<SortKey>('added');
  const [selected, setSelected] = useState<Set<number>>(() => new Set<number>());
  const [checking, setChecking] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [scanOpen, setScanOpen] = useState(false);
  const [publishTargets, setPublishTargets] = useState<number[] | null>(null);
  const [publishBusy, setPublishBusy] = useState(false);
  const [confirm, setConfirm] = useState<{ kind: ConfirmKind; ids: number[] } | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [menuState, setMenuState] = useState<{ trackId: number; top: number; left: number } | null>(null);
  const selectAllRef = useRef<HTMLInputElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const loadTracksRef = useRef<(mode: 'initial' | 'refresh' | 'silent') => Promise<void>>(async () => undefined);

  const loadTracks = useCallback(
    async (mode: 'initial' | 'refresh' | 'silent') => {
      if (mode === 'initial') setLoading(true);
      if (mode === 'refresh') setRefreshing(true);
      try {
        const data = await api.tracks();
        setTracks(data.tracks);
        setCounts(data.counts);
        setLoadError(false);
        // Only stop playback when the current entry no longer exists in the
        // library at all; filtering/searching merely detaches it from the list.
        dropCurrentIfMissing(data.tracks.map((track) => track.id));
        setSelected((prev) => {
          if (prev.size === 0) return prev;
          const ids = new Set(data.tracks.map((track) => track.id));
          const next = new Set<number>();
          for (const id of prev) if (ids.has(id)) next.add(id);
          return next.size === prev.size ? prev : next;
        });
      } catch (error) {
        if (mode === 'initial') setLoadError(true);
        else toast.error(errorMessage(t, errorCode(error)));
      } finally {
        if (mode === 'initial') setLoading(false);
        if (mode === 'refresh') setRefreshing(false);
      }
    },
    [t, toast, dropCurrentIfMissing],
  );
  loadTracksRef.current = loadTracks;

  useEffect(() => {
    void loadTracksRef.current('initial');
    api
      .getSettings()
      .then((res) => setSettings(res))
      .catch(() => undefined);
  }, []);

  const lastJobRef = useRef<{ id: string; status: string } | null>(null);
  useEffect(() => {
    const currentJob = jobCtx.job;
    if (!currentJob) {
      lastJobRef.current = null;
      return;
    }
    const previous = lastJobRef.current;
    if (previous && previous.id === currentJob.id && previous.status === 'running' && currentJob.status !== 'running') {
      void loadTracksRef.current('silent');
    }
    lastJobRef.current = { id: currentJob.id, status: currentJob.status };
  }, [jobCtx.job]);

  const trackById = useMemo(() => {
    const map = new Map<number, Track>();
    for (const track of tracks) map.set(track.id, track);
    return map;
  }, [tracks]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    let list = tracks;
    if (filter !== 'all') {
      if (filter === 'invalid') list = list.filter((track) => track.source_invalid);
      else list = list.filter((track) => track.status === filter);
    }
    if (needle) {
      const terms = needle.split(/\s+/).filter(Boolean);
      list = list.filter((track) => {
        const meta = track.metadata;
        const haystack = [
          meta.title,
          meta.artists.join(' '),
          meta.album,
          meta.album_artist,
          meta.genre,
          track.source_path,
          track.short_hash ?? '',
          track.published_sha256 ?? '',
          track.source_sha256,
          String(track.id),
        ]
          .join(' ')
          .toLowerCase();
        return terms.every((term) => haystack.includes(term));
      });
    }
    const collator = new Intl.Collator(lang === 'en' ? 'en' : 'zh-CN', { sensitivity: 'base', numeric: true });
    const sorted = [...list];
    const byTitle = (a: Track, b: Track) =>
      collator.compare(sortTitleFor(a), sortTitleFor(b)) || a.id - b.id;
    switch (sortKey) {
      case 'added':
        sorted.sort((a, b) => {
          const diff = Date.parse(b.created_at) - Date.parse(a.created_at);
          return (Number.isNaN(diff) ? 0 : diff) || b.id - a.id;
        });
        break;
      case 'title':
        sorted.sort(byTitle);
        break;
      case 'artist':
        sorted.sort(
          (a, b) =>
            collator.compare(a.metadata.artists.join(' '), b.metadata.artists.join(' ')) || byTitle(a, b),
        );
        break;
      case 'album':
        sorted.sort(
          (a, b) => collator.compare(a.metadata.album, b.metadata.album) || byTitle(a, b),
        );
        break;
      case 'duration':
        sorted.sort((a, b) => {
          const da = a.duration_seconds ?? a.metadata.duration_seconds ?? -1;
          const db = b.duration_seconds ?? b.metadata.duration_seconds ?? -1;
          return db - da || byTitle(a, b);
        });
        break;
      case 'status':
        sorted.sort(
          (a, b) =>
            STATUS_ORDER[a.status] - STATUS_ORDER[b.status] ||
            Number(b.source_invalid) - Number(a.source_invalid) ||
            byTitle(a, b),
        );
        break;
      default:
        break;
    }
    return sorted;
  }, [tracks, query, filter, sortKey, lang]);

  const selectedIds = useMemo(
    () => filtered.filter((track) => selected.has(track.id)).map((track) => track.id),
    [filtered, selected],
  );
  const selectedTracks = useMemo(
    () => selectedIds.map((id) => trackById.get(id)).filter((track): track is Track => Boolean(track)),
    [selectedIds, trackById],
  );

  const queueTracks = useMemo(() => filtered.map(queueTrackFromTrack), [filtered]);
  useEffect(() => {
    // Do not replace the playing queue with the transient empty list while the
    // page reloads its tracks on mount (e.g. navigating back from Print or
    // Settings); otherwise playback is interrupted even though the current
    // track is still in the library.
    if (loading || loadError) return;
    setQueue(queueTracks);
  }, [queueTracks, setQueue, loading, loadError]);

  const allSelected = filtered.length > 0 && filtered.every((track) => selected.has(track.id));
  const someSelected = filtered.some((track) => selected.has(track.id));

  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someSelected && !allSelected;
    }
  }, [someSelected, allSelected]);

  useEffect(() => {
    if (!menuState) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Element | null;
      if (menuRef.current && target && menuRef.current.contains(target)) return;
      if (target && target.closest('[data-menu-trigger]')) return;
      setMenuState(null);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenuState(null);
    };
    const onDismiss = () => setMenuState(null);
    document.addEventListener('pointerdown', onPointerDown, true);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', onDismiss);
    window.addEventListener('scroll', onDismiss, true);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown, true);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onDismiss);
      window.removeEventListener('scroll', onDismiss, true);
    };
  }, [menuState]);

  const toggleSelect = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (allSelected) {
      setSelected((prev) => {
        const next = new Set(prev);
        for (const track of filtered) next.delete(track.id);
        return next;
      });
    } else {
      setSelected((prev) => {
        const next = new Set(prev);
        for (const track of filtered) next.add(track.id);
        return next;
      });
    }
  };

  const openMenu = (track: Track, event: React.MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    if (menuState?.trackId === track.id) {
      setMenuState(null);
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    const width = 232;
    const itemCount = menuItemsFor(track).length;
    const estimatedHeight = itemCount * 36 + 62;
    const left = Math.max(10, Math.min(rect.right - width, window.innerWidth - width - 10));
    let top = rect.bottom + 6;
    if (top + estimatedHeight > window.innerHeight - 8) {
      top = Math.max(8, rect.top - estimatedHeight - 6);
    }
    setMenuState({ trackId: track.id, top, left });
  };

  const goPrint = (ids: number[]) => {
    try {
      sessionStorage.setItem('nm.printIds', JSON.stringify(ids));
    } catch {
      /* ignore */
    }
    navigate('/print');
  };

  const runMenuAction = async (action: MenuAction, track: Track) => {
    setMenuState(null);
    if (action === 'details') {
      setDetailId(track.id);
    } else if (action === 'publish') {
      setPublishTargets([track.id]);
    } else if (action === 'withdraw') {
      setConfirm({ kind: 'withdraw', ids: [track.id] });
    } else if (action === 'restore') {
      setConfirm({ kind: 'restore', ids: [track.id] });
    } else if (action === 'deleteArchive') {
      setConfirm({ kind: 'deleteArchive', ids: [track.id] });
    } else if (action === 'delete') {
      setConfirm({ kind: 'delete', ids: [track.id] });
    } else if (action === 'print') {
      goPrint([track.id]);
    } else if (action === 'copyUrl') {
      if (!track.public_url) {
        toast.info(t('library.noUrl'));
        return;
      }
      const ok = await copyText(track.public_url);
      if (ok) toast.success(t('library.copiedUrl'));
      else toast.error(t('common.copyFailed'));
    }
  };

  const runCheck = async () => {
    if (checking) return;
    setChecking(true);
    try {
      const res = await api.checkSources();
      const changed =
        res.invalidated_track_ids.length + res.recovered_track_ids.length + res.removed_track_ids.length;
      const message =
        changed === 0
          ? t('check.resultClean', { checked: res.checked })
          : t('check.result', {
              checked: res.checked,
              invalid: res.invalidated_track_ids.length,
              recovered: res.recovered_track_ids.length,
              removed: res.removed_track_ids.length,
            });
      if (changed === 0 && res.errors.length === 0) toast.success(message);
      else toast.info(message);
      if (res.skipped_publishing.length > 0) toast.info(t('check.skipped', { n: res.skipped_publishing.length }));
      if (res.errors.length > 0) toast.error(t('check.errors', { n: res.errors.length }));
      await loadTracks('silent');
    } catch (error) {
      toast.error(errorMessage(t, errorCode(error)));
    } finally {
      setChecking(false);
    }
  };

  const publishTracks = useMemo(() => {
    if (publishTargets === null) return [];
    return publishTargets
      .map((id) => trackById.get(id))
      .filter((track): track is Track => Boolean(track && track.status === 'unpublished'));
  }, [publishTargets, trackById]);

  const handlePublishConfirm = async () => {
    if (publishBusy || publishTracks.length === 0) return;
    setPublishBusy(true);
    const ids = publishTracks.map((track) => track.id);
    try {
      await jobCtx.startJob(ids, { openOverlay: true });
      setPublishTargets(null);
      setSelected((prev) => {
        const next = new Set(prev);
        for (const id of ids) next.delete(id);
        return next;
      });
    } catch (error) {
      const code = errorCode(error);
      if (code === 'publish_in_progress') toast.error(t('job.busy'));
      else toast.error(errorMessage(t, code));
    } finally {
      setPublishBusy(false);
    }
  };

  const confirmTracks = useMemo(() => {
    if (!confirm) return [];
    return confirm.ids
      .map((id) => trackById.get(id))
      .filter((track): track is Track => Boolean(track));
  }, [confirm, trackById]);

  const confirmSingle = confirmTracks.length === 1 ? confirmTracks[0] : null;
  const confirmSingleTitle = confirmSingle ? trackTitle(confirmSingle, t) : '';

  const runConfirm = async () => {
    if (!confirm || confirmBusy) return;
    setConfirmBusy(true);
    const { kind, ids } = confirm;
    const singleTitleSnapshot = confirmSingle ? confirmSingleTitle : null;
    let okCount = 0;
    let failCount = 0;
    let entryDeletedCount = 0;
    for (const id of ids) {
      try {
        if (kind === 'withdraw') await api.withdraw(id);
        else if (kind === 'restore') await api.restore(id);
        else if (kind === 'deleteArchive') {
          const res = await api.deleteArchive(id);
          if (res.entry_deleted) entryDeletedCount += 1;
        } else if (kind === 'delete') await api.deleteTrack(id);
        okCount += 1;
      } catch (error) {
        failCount += 1;
        toast.error(errorMessage(t, errorCode(error)));
      }
    }
    setConfirmBusy(false);
    setConfirm(null);
    setDetailId(null);
    if (kind === 'delete') setSelected(new Set<number>());
    await loadTracks('silent');
    if (failCount === 0 && okCount > 0) {
      const single = ids.length === 1 && singleTitleSnapshot;
      if (kind === 'withdraw') {
        toast.success(single ? t('action.withdrew', { title: singleTitleSnapshot }) : t('action.withdrewBatch', { n: ids.length }));
      } else if (kind === 'restore') {
        toast.success(single ? t('action.restored', { title: singleTitleSnapshot }) : t('action.restoredBatch', { n: ids.length }));
      } else if (kind === 'deleteArchive') {
        if (single && entryDeletedCount > 0) toast.info(t('action.archiveDeletedEntry'));
        else if (single) toast.success(t('action.archiveDeleted', { title: singleTitleSnapshot }));
        else if (entryDeletedCount > 0) toast.info(t('action.archiveDeletedEntry'));
        else toast.success(t('action.archiveDeletedBatch', { n: ids.length }));
      } else {
        toast.success(single ? t('action.deleted', { title: singleTitleSnapshot }) : t('action.deletedBatch', { n: ids.length }));
      }
    } else if (okCount > 0) {
      toast.info(t('action.deletedBatch', { n: okCount }));
    }
  };

  const confirmDialogProps = useMemo(() => {
    if (!confirm) return null;
    const n = confirm.ids.length;
    const single = confirmSingle !== null;
    if (confirm.kind === 'withdraw') {
      return {
        title: single ? t('confirm.withdrawTitle', { title: confirmSingleTitle }) : t('confirm.withdrawBatchTitle', { n }),
        body: <p>{single ? t('confirm.withdrawBody') : t('confirm.withdrawBatchBody')}</p>,
        ok: t('confirm.withdrawOk'),
        tone: 'accent' as const,
      };
    }
    if (confirm.kind === 'restore') {
      return {
        title: single ? t('confirm.restoreTitle', { title: confirmSingleTitle }) : t('confirm.restoreBatchTitle', { n }),
        body: <p>{single ? t('confirm.restoreBody') : t('confirm.restoreBatchBody')}</p>,
        ok: t('confirm.restoreOk'),
        tone: 'accent' as const,
      };
    }
    if (confirm.kind === 'deleteArchive') {
      return {
        title: single
          ? t('confirm.deleteArchiveTitle', { title: confirmSingleTitle })
          : t('confirm.deleteArchiveBatchTitle', { n }),
        body: <p>{single ? t('confirm.deleteArchiveBody') : t('confirm.deleteArchiveBatchBody')}</p>,
        ok: t('confirm.deleteArchiveOk'),
        tone: 'danger' as const,
      };
    }
    return {
      title: single ? t('confirm.deleteTitle', { title: confirmSingleTitle }) : t('confirm.deleteBatchTitle', { n }),
      body: (
        <>
          <p>{single ? t('confirm.deleteBody') : t('confirm.deleteBatchBody')}</p>
          <p className="confirm__warn">{t('confirm.deletePermanent')}</p>
        </>
      ),
      ok: t('confirm.deleteOk'),
      tone: 'danger' as const,
    };
  }, [confirm, confirmSingle, confirmSingleTitle, t]);

  const menuTrack = menuState ? trackById.get(menuState.trackId) ?? null : null;
  const menuItemsFor = useCallback(
    (track: Track): { action: MenuAction; label: string; icon: typeof Eye; danger?: boolean }[] => {
      const items: { action: MenuAction; label: string; icon: typeof Eye; danger?: boolean }[] = [
        { action: 'details', label: t('library.actionDetails'), icon: Eye },
      ];
      if (track.status === 'unpublished') {
        items.push({ action: 'publish', label: t('library.actionPublish'), icon: Layers });
      }
      if (track.status === 'published') {
        items.push({ action: 'withdraw', label: t('library.actionWithdraw'), icon: Archive });
      }
      if (track.status === 'withdrawn') {
        items.push({ action: 'restore', label: t('library.actionRestore'), icon: Undo2 });
        items.push({ action: 'deleteArchive', label: t('library.actionDeleteArchive'), icon: RotateCcw });
      }
      items.push({ action: 'print', label: t('library.actionPrint'), icon: Printer });
      if (track.public_url) {
        items.push({ action: 'copyUrl', label: t('library.actionCopyUrl'), icon: Copy });
      }
      items.push({ action: 'delete', label: t('library.actionDelete'), icon: Trash2, danger: true });
      return items;
    },
    [t],
  );
  const menuItems = useMemo(() => (menuTrack ? menuItemsFor(menuTrack) : []), [menuTrack, menuItemsFor]);

  const batchCounts = useMemo(() => {
    const result = { unpublished: 0, published: 0, withdrawn: 0 };
    for (const track of selectedTracks) result[track.status] += 1;
    return result;
  }, [selectedTracks]);

  const detailTrack = detailId !== null ? trackById.get(detailId) ?? null : null;
  const publicBase = settings?.runtime.public_base_url ?? null;
  const transcode = settings?.config.transcode ?? null;
  const hasTracks = tracks.length > 0;

  return (
    <section className="page library-page" data-testid="library-page">
      <header className="page-head">
        <div className="page-head__main">
          <p className="micro eyebrow">
            <span className="eyebrow__mark" aria-hidden="true" />
            {t('micro.library')}
          </p>
          <h1 className="page-title">
            {t('library.title')}
            <span className="page-title__alt">{t('library.titleAlt')}</span>
          </h1>
          <p className="page-lede">{t('library.lede')}</p>
        </div>
        <aside className="page-head__side base-card" aria-label={t('library.publicBase')}>
          <p className="micro">{t('library.publicBase')}</p>
          {settings ? (
            <code className="base-card__url" data-testid="public-base-url">{publicBase}</code>
          ) : (
            <Skeleton className="skeleton--line skeleton--w70" />
          )}
          <p className="base-card__hint">{t('library.publicBaseHint')}</p>
        </aside>
      </header>

      <div className="counters" role="group" aria-label={t('status.filterLabel')}>
        {FILTERS.map((key) => {
          const value =
            key === 'all'
              ? counts.all
              : key === 'invalid'
                ? counts.source_invalid
                : counts[key as Exclude<FilterKey, 'all' | 'invalid'>];
          const label = filterLabel(t, key);
          return (
            <button
              key={key}
              type="button"
              className={'counter counter--' + key + (filter === key ? ' is-active' : '')}
              data-testid="count"
              data-count={key}
              aria-pressed={filter === key}
              aria-label={t('library.countFilterAria', { label })}
              onClick={() => setFilter(filter === key ? 'all' : key)}
            >
              <span className="counter__label micro">{label}</span>
              <span className="counter__num">{loading ? '—' : value}</span>
              <span className="counter__rule" aria-hidden="true" />
            </button>
          );
        })}
      </div>

      <div className="toolbar" role="search">
        <div className="toolbar__search">
          <Search size={16} className="toolbar__search-icon" aria-hidden="true" />
          <input
            className="input toolbar__search-input"
            data-testid="search-input"
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t('library.searchPlaceholder')}
            aria-label={t('library.searchAria')}
            autoComplete="off"
            spellCheck={false}
          />
          {query ? (
            <button
              type="button"
              className="toolbar__search-clear"
              aria-label={t('library.clearSearch')}
              onClick={() => setQuery('')}
            >
              <X size={14} aria-hidden="true" />
            </button>
          ) : null}
        </div>
        <div
          className="segmented toolbar__filter"
          role="group"
          aria-label={t('status.filterLabel')}
          data-testid="status-filter"
        >
          {FILTERS.map((key) => (
            <button
              key={key}
              type="button"
              data-testid={'status-filter-' + key}
              data-status={key}
              className={filter === key ? 'is-active' : ''}
              aria-pressed={filter === key}
              onClick={() => setFilter(key)}
            >
              {key === 'all' ? t('common.all') : key === 'invalid' ? t('status.invalidShort') : t(statusKey(key))}
            </button>
          ))}
        </div>
        <label className="toolbar__sortwrap">
          <span className="sr-only">{t('library.sortLabel')}</span>
          <ArrowUpDown size={14} className="toolbar__sort-icon" aria-hidden="true" />
          <select
            className="input select toolbar__sort"
            data-testid="sort-select"
            aria-label={t('library.sortLabel')}
            value={sortKey}
            onChange={(event) => setSortKey(event.target.value as SortKey)}
          >
            {SORTS.map((key) => (
              <option key={key} value={key}>
                {t(('library.sort.' + key) as MessageKey)}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="btn btn--ghost btn--icon"
          data-testid="refresh-button"
          aria-label={t('library.refresh')}
          title={t('library.refresh')}
          onClick={() => void loadTracks('refresh')}
          disabled={refreshing || loading}
        >
          <RefreshCw size={16} className={refreshing ? 'spin' : undefined} aria-hidden="true" />
        </button>
      </div>

      <div className="lib-actions">
        <p className="lib-actions__result micro" aria-live="polite">
          {loading ? t('common.loading') : t('library.showing', { shown: filtered.length, total: tracks.length })}
        </p>
        <div className="lib-actions__buttons">
          <button
            type="button"
            className="btn btn--ghost"
            data-testid="check-sources-button"
            onClick={() => void runCheck()}
            disabled={checking || loading}
          >
            {checking ? (
              <Loader2 size={15} className="spin" aria-hidden="true" />
            ) : (
              <ShieldCheck size={15} aria-hidden="true" />
            )}
            {checking ? t('library.checking') : t('library.checkSources')}
          </button>
          <button
            type="button"
            className="btn btn--outline"
            data-testid="add-track-button"
            onClick={() => setAddOpen(true)}
          >
            <FilePlus2 size={15} aria-hidden="true" />
            {t('library.addTrack')}
          </button>
          <button
            type="button"
            className="btn btn--accent"
            data-testid="scan-folder-button"
            onClick={() => setScanOpen(true)}
          >
            <FolderSearch size={15} aria-hidden="true" />
            {t('library.scanFolder')}
          </button>
        </div>
      </div>

      {loading ? (
        <div className="track-panel">
          <div className="counters-skel">
            <Skeleton className="skeleton--stat" />
            <Skeleton className="skeleton--stat" />
            <Skeleton className="skeleton--stat" />
          </div>
          <SkeletonList rows={6} />
        </div>
      ) : loadError && !hasTracks ? (
        <EmptyState
          tone="error"
          index="ERR"
          icon={<AlertTriangle size={30} />}
          title={t('library.errorTitle')}
          body={t('library.errorBody')}
          testId="library-error"
          action={
            <button type="button" className="btn btn--accent" onClick={() => void loadTracks('initial')}>
              <RefreshCw size={15} aria-hidden="true" />
              {t('common.retry')}
            </button>
          }
        />
      ) : !hasTracks ? (
        <div className="track-panel track-panel--empty">
          <EmptyState
            icon={<Disc3 size={34} />}
            title={t('library.emptyTitle')}
            body={t('library.emptyBody')}
            testId="library-empty"
            action={
              <div className="empty__actions">
                <button
                  type="button"
                  className="btn btn--accent"
                  data-testid="empty-scan"
                  onClick={() => setScanOpen(true)}
                >
                  <FolderSearch size={15} aria-hidden="true" />
                  {t('library.emptyScan')}
                </button>
                <button
                  type="button"
                  className="btn btn--outline"
                  data-testid="empty-add"
                  onClick={() => setAddOpen(true)}
                >
                  <FilePlus2 size={15} aria-hidden="true" />
                  {t('library.emptyAdd')}
                </button>
              </div>
            }
          />
        </div>
      ) : filtered.length === 0 ? (
        <div className="track-panel track-panel--empty">
          <EmptyState
            index="0"
            icon={<Search size={30} />}
            title={t('library.noResultsTitle')}
            body={t('library.noResultsBody')}
            testId="library-no-results"
            action={
              <button
                type="button"
                className="btn btn--accent"
                data-testid="clear-filters"
                onClick={() => {
                  setQuery('');
                  setFilter('all');
                }}
              >
                <X size={15} aria-hidden="true" />
                {t('library.clearFilters')}
              </button>
            }
          />
        </div>
      ) : (
        <div className="track-panel">
          <div className="track-head" aria-hidden="true">
            <span className="cell-check">
              <input
                ref={selectAllRef}
                type="checkbox"
                className="check-input"
                data-testid="select-all-checkbox"
                checked={allSelected}
                onChange={toggleSelectAll}
                aria-label={t('library.selectAll')}
                aria-hidden="true"
                tabIndex={-1}
              />
            </span>
            <span className="cell-idx mono">#</span>
            <span className="cell-track">{t('library.colTrack')}</span>
            <span className="cell-format">{t('library.colFormat')}</span>
            <span className="cell-length">{t('library.colDuration')}</span>
            <span className="cell-status">{t('library.colStatus')}</span>
            <span className="cell-hash">{t('library.colHash')}</span>
            <span className="cell-actions" />
          </div>

          <div className="track-list">
            {filtered.map((track, index) => {
              const meta = track.metadata;
              const rawTitle = meta.title?.trim() || '';
              const titleInfo = displayTitleFor(track, t('library.untitled'));
              const titleText = titleInfo.title;
              const artistText = pluralizeArtists(meta.artists);
              const albumText = meta.album?.trim() || '';
              const seed = sleeveSeedForTrack(track);
              const isCurrent = player.currentId === track.id;
              const isPlaying = isCurrent && player.playing;
              const isSelected = selected.has(track.id);
              const duration = track.duration_seconds ?? meta.duration_seconds;
              const ext = (track.status === 'unpublished' ? track.source_ext : track.published_ext || track.source_ext || '?').toUpperCase();
              const statusTip =
                track.status === 'published' && track.published_at
                  ? t('library.publishedAt', { date: formatLocalDate(track.published_at, lang) })
                  : track.status === 'withdrawn' && track.withdrawn_at
                    ? t('library.withdrawnAt', { date: formatLocalDate(track.withdrawn_at, lang) })
                    : undefined;
              return (
                <div
                  key={track.id}
                  className={
                    'track-row' +
                    (isSelected ? ' is-selected' : '') +
                    (isCurrent ? ' is-current' : '') +
                    (isPlaying ? ' is-playing' : '') +
                    (track.source_invalid ? ' is-invalid' : '')
                  }
                  data-testid="track-row"
                  data-track-id={track.id}
                  data-status={track.status}
                  data-source-invalid={track.source_invalid ? 'true' : 'false'}
                  data-selected={isSelected ? 'true' : 'false'}
                  title={track.source_path}
                  onDoubleClick={(event) => {
                    const target = event.target as HTMLElement;
                    if (target.closest('button, input, a, [role="menu"]')) return;
                    playTrack(queueTrackFromTrack(track));
                  }}
                >
                  <span className="cell-check">
                    <input
                      type="checkbox"
                      className="check-input"
                      data-testid="track-checkbox"
                      checked={isSelected}
                      onChange={() => toggleSelect(track.id)}
                      aria-label={t('library.selectRow', { title: titleText })}
                    />
                  </span>
                  <span className="cell-idx mono" aria-hidden="true">
                    {isCurrent ? (
                      <span className={'row-eq' + (isPlaying ? ' is-animating' : '')}>
                        <i />
                        <i />
                        <i />
                      </span>
                    ) : (
                      String(index + 1).padStart(2, '0')
                    )}
                  </span>
                  <div className="cell-track">
                    <Sleeve
                      seed={seed}
                      coverUrl={track.cover_url}
                      hasCover={track.has_cover}
                      alt={t('library.coverAlt', { title: titleText })}
                      className="row-sleeve"
                    />
                    <div className="row-text">
                      <p className="row-title">
                        {rawTitle ? titleInfo.title : <span className="row-title__empty">{titleInfo.title}</span>}
                      </p>
                      <p className="row-sub">
                        <span className={artistText ? '' : 'is-muted'}>
                          {artistText || t('library.unknownArtist')}
                        </span>
                        <span className="row-sub__sep" aria-hidden="true">·</span>
                        <span className={'row-sub__album' + (albumText ? '' : ' is-muted')}>
                          {albumText || t('library.noAlbum')}
                        </span>
                        {meta.year ? (
                          <>
                            <span className="row-sub__sep" aria-hidden="true">·</span>
                            <span className="mono">{meta.year}</span>
                          </>
                        ) : null}
                      </p>
                    </div>
                  </div>
                  <span className="cell-format">
                    <span className="fmt-badge mono">{ext}</span>
                    {track.status === 'unpublished' ? (
                      <span
                        className={
                          'mode-badge ' +
                          (track.publish_mode === 'transcode' ? 'mode-badge--transcode' : 'mode-badge--copy')
                        }
                        title={
                          track.publish_mode === 'transcode'
                            ? t('library.badgeTranscodeAria')
                            : t('library.badgeCopyAria')
                        }
                      >
                        {track.publish_mode === 'transcode' ? t('library.badgeTranscode') : t('library.badgeCopy')}
                      </span>
                    ) : null}
                  </span>
                  <span className="cell-length mono">{formatDuration(duration)}</span>
                  <span className="cell-status">
                    <span className="cell-status__chips" title={statusTip}>
                      <StatusChip status={track.status} small />
                      {track.source_invalid ? <InvalidBadge small /> : null}
                    </span>
                    {track.status === 'withdrawn' && track.expires_at ? (
                      <span className="row-expiry mono">
                        {t('library.expires', { date: formatLocalDay(track.expires_at, lang) })}
                      </span>
                    ) : null}
                  </span>
                  <span className="cell-hash">
                    {track.short_hash ? (
                      <>
                        <code className="hash-code" title={track.short_hash}>
                          {track.short_hash}
                        </code>
                        {track.public_url ? (
                          <CopyButton
                            text={track.public_url}
                            ariaLabel={t('library.copyUrlAria', { title: titleText })}
                            toastMessage={t('library.copiedUrl')}
                            className="copy-btn--cell"
                            testId="copy-url"
                          />
                        ) : null}
                      </>
                    ) : (
                      <span className="hash-empty mono" aria-hidden="true">—</span>
                    )}
                  </span>
                  <span className="cell-actions">
                    <button
                      type="button"
                      className="icon-btn icon-btn--play"
                      data-testid="track-play"
                      aria-label={
                        isPlaying ? t('library.pauseAria', { title: titleText }) : t('library.playAria', { title: titleText })
                      }
                      title={
                        !track.preview_available || !track.preview_url
                          ? t('library.noPreview')
                          : isPlaying
                            ? t('library.pauseAria', { title: titleText })
                            : t('library.playAria', { title: titleText })
                      }
                      disabled={!track.preview_available || !track.preview_url}
                      onClick={() => playTrack(queueTrackFromTrack(track))}
                    >
                      {isPlaying ? (
                        <Pause size={15} fill="currentColor" aria-hidden="true" />
                      ) : (
                        <Play size={15} fill="currentColor" aria-hidden="true" />
                      )}
                    </button>
                    <button
                      type="button"
                      className="icon-btn icon-btn--menu"
                      data-testid="row-actions"
                      data-menu-trigger={track.id}
                      aria-haspopup="menu"
                      aria-expanded={menuState?.trackId === track.id}
                      aria-label={t('library.rowActions', { title: titleText })}
                      onClick={(event) => openMenu(track, event)}
                    >
                      <MoreHorizontal size={18} aria-hidden="true" />
                    </button>
                  </span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {selectedIds.length > 0 ? (
        <div className="batch-bar" role="region" aria-label={t('library.batchBar')} data-testid="batch-bar">
          <div className="batch-bar__info">
            <span className="batch-bar__count">{t('library.selectedCount', { n: selectedIds.length })}</span>
            <span className="batch-bar__hint micro">{t('library.batchHint')}</span>
          </div>
          <div className="batch-bar__actions">
            {batchCounts.unpublished > 0 ? (
              <button
                type="button"
                className="btn btn--accent btn--sm"
                data-testid="batch-publish"
                onClick={() => setPublishTargets(selectedTracks.filter((tr) => tr.status === 'unpublished').map((tr) => tr.id))}
              >
                <Layers size={14} aria-hidden="true" />
                {t('library.batchPublish')}
                <span className="btn__count mono">{batchCounts.unpublished}</span>
              </button>
            ) : null}
            {batchCounts.published > 0 ? (
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                data-testid="batch-withdraw"
                onClick={() => setConfirm({ kind: 'withdraw', ids: selectedTracks.filter((tr) => tr.status === 'published').map((tr) => tr.id) })}
              >
                <Archive size={14} aria-hidden="true" />
                {t('library.batchWithdraw')}
                <span className="btn__count mono">{batchCounts.published}</span>
              </button>
            ) : null}
            {batchCounts.withdrawn > 0 ? (
              <>
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  data-testid="batch-restore"
                  onClick={() => setConfirm({ kind: 'restore', ids: selectedTracks.filter((tr) => tr.status === 'withdrawn').map((tr) => tr.id) })}
                >
                  <Undo2 size={14} aria-hidden="true" />
                  {t('library.batchRestore')}
                  <span className="btn__count mono">{batchCounts.withdrawn}</span>
                </button>
                <button
                  type="button"
                  className="btn btn--ghost btn--sm"
                  data-testid="batch-delete-archive"
                  onClick={() => setConfirm({ kind: 'deleteArchive', ids: selectedTracks.filter((tr) => tr.status === 'withdrawn').map((tr) => tr.id) })}
                >
                  <RotateCcw size={14} aria-hidden="true" />
                  {t('library.batchDeleteArchive')}
                </button>
              </>
            ) : null}
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              data-testid="batch-print"
              onClick={() => goPrint(selectedIds)}
            >
              <Printer size={14} aria-hidden="true" />
              {t('library.batchPrint')}
            </button>
            <button
              type="button"
              className="btn btn--danger-ghost btn--sm"
              data-testid="batch-delete"
              onClick={() => setConfirm({ kind: 'delete', ids: selectedIds })}
            >
              <Trash2 size={14} aria-hidden="true" />
              {t('library.batchDelete')}
            </button>
            <button
              type="button"
              className="icon-btn batch-bar__clear"
              data-testid="batch-clear"
              aria-label={t('library.clearSelection')}
              title={t('library.clearSelection')}
              onClick={() => setSelected(new Set<number>())}
            >
              <X size={16} aria-hidden="true" />
            </button>
          </div>
        </div>
      ) : null}

      {menuState && menuTrack ? createPortal(
        <div
          ref={menuRef}
          className="row-menu"
          role="menu"
          data-testid="row-menu"
          style={{ top: menuState.top, left: menuState.left }}
          aria-label={t('library.rowActions', { title: trackTitle(menuTrack, t) })}
        >
          <p className="row-menu__head mono">
            #{menuTrack.id} · {menuTrack.status.toUpperCase()}
          </p>
          {menuItems.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.action}
                type="button"
                role="menuitem"
                className={'row-menu__item' + (item.danger ? ' is-danger' : '')}
                data-testid={
                  'row-action-' +
                  (item.action === 'deleteArchive'
                    ? 'delete-archive'
                    : item.action === 'copyUrl'
                      ? 'copy-url'
                      : item.action)
                }
                onClick={() => void runMenuAction(item.action, menuTrack)}
              >
                <Icon size={15} aria-hidden="true" />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>,
        document.body,
      ) : null}

      <AddTrackModal open={addOpen} onClose={() => setAddOpen(false)} onChanged={() => loadTracks('silent')} />
      <ScanModal open={scanOpen} onClose={() => setScanOpen(false)} onChanged={() => loadTracks('silent')} />

      <PublishConfirmDialog
        open={publishTargets !== null}
        tracks={publishTracks}
        transcode={transcode}
        busy={publishBusy}
        onCancel={() => {
          if (!publishBusy) setPublishTargets(null);
        }}
        onConfirm={() => void handlePublishConfirm()}
      />

      <ConfirmDialog
        open={confirm !== null && confirmDialogProps !== null}
        title={confirmDialogProps?.title ?? ''}
        body={confirmDialogProps?.body ?? null}
        confirmLabel={confirmDialogProps?.ok ?? ''}
        tone={confirmDialogProps?.tone ?? 'accent'}
        busy={confirmBusy}
        onConfirm={() => void runConfirm()}
        onCancel={() => {
          if (!confirmBusy) setConfirm(null);
        }}
      />

      <TrackDetailModal track={detailTrack} onClose={() => setDetailId(null)} />
    </section>
  );
}
