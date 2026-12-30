import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
  type ReactNode,
} from 'react';
import { sleeveSeedForTrack } from './covers';
import { displayTitleFor } from './format';
import { useI18n } from './i18n';
import { useToast } from './toast';
import type { Track, TrackStatus } from './types';

export interface QueueTrack {
  id: number;
  title: string;
  titleFromFile: boolean;
  artist: string;
  album: string;
  coverUrl: string | null;
  hasCover: boolean;
  seed: string;
  durationSeconds: number | null;
  previewAvailable: boolean;
  previewUrl: string | null;
  status: TrackStatus;
  sourceInvalid: boolean;
}

export function queueTrackFromTrack(track: Track): QueueTrack {
  const titleInfo = displayTitleFor(track, '');
  return {
    id: track.id,
    title: titleInfo.title,
    titleFromFile: titleInfo.fallback,
    artist: (track.metadata.artists || []).join(', '),
    album: (track.metadata.album || '').trim(),
    coverUrl: track.cover_url,
    hasCover: Boolean(track.has_cover && track.cover_url),
    seed: sleeveSeedForTrack(track),
    durationSeconds: track.duration_seconds ?? track.metadata.duration_seconds ?? null,
    previewAvailable: Boolean(track.preview_available && track.preview_url),
    previewUrl: track.preview_url,
    status: track.status,
    sourceInvalid: Boolean(track.source_invalid),
  };
}

interface PlayerContextValue {
  queue: QueueTrack[];
  currentId: number | null;
  current: QueueTrack | null;
  playing: boolean;
  buffering: boolean;
  currentTime: number;
  duration: number;
  volume: number;
  muted: boolean;
  analyserRef: MutableRefObject<AnalyserNode | null>;
  setQueue: (tracks: QueueTrack[]) => void;
  dropCurrentIfMissing: (validIds: number[]) => void;
  playTrack: (track: QueueTrack) => void;
  toggle: () => void;
  play: () => void;
  pause: () => void;
  next: () => void;
  prev: () => void;
  seek: (seconds: number) => void;
  setVolume: (value: number) => void;
  toggleMute: () => void;
  isCurrent: (id: number) => boolean;
}

const PlayerContext = createContext<PlayerContextValue | null>(null);

function readVolume(): number {
  try {
    const raw = localStorage.getItem('nm.volume');
    if (raw !== null) {
      const parsed = Number(raw);
      if (Number.isFinite(parsed)) return Math.min(1, Math.max(0, parsed));
    }
  } catch {
    /* ignore */
  }
  return 0.8;
}

function readMuted(): boolean {
  try {
    return localStorage.getItem('nm.muted') === '1';
  } catch {
    return false;
  }
}

function sameQueue(a: QueueTrack[], b: QueueTrack[]): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    const x = a[i];
    const y = b[i];
    if (
      x.id !== y.id ||
      x.title !== y.title ||
      x.titleFromFile !== y.titleFromFile ||
      x.artist !== y.artist ||
      x.album !== y.album ||
      x.coverUrl !== y.coverUrl ||
      x.hasCover !== y.hasCover ||
      x.seed !== y.seed ||
      x.durationSeconds !== y.durationSeconds ||
      x.previewAvailable !== y.previewAvailable ||
      x.previewUrl !== y.previewUrl ||
      x.status !== y.status ||
      x.sourceInvalid !== y.sourceInvalid
    ) {
      return false;
    }
  }
  return true;
}

export function PlayerProvider({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  const toast = useToast();

  const [queue, setQueueState] = useState<QueueTrack[]>([]);
  const [currentId, setCurrentIdState] = useState<number | null>(null);
  const [currentTrack, setCurrentTrackState] = useState<QueueTrack | null>(null);
  const [playing, setPlayingState] = useState(false);
  const [buffering, setBufferingState] = useState(false);
  const [currentTime, setCurrentTimeState] = useState(0);
  const [duration, setDurationState] = useState(0);
  const [volume, setVolumeState] = useState<number>(readVolume);
  const [muted, setMutedState] = useState<boolean>(readMuted);

  const queueRef = useRef<QueueTrack[]>([]);
  const currentIdRef = useRef<number | null>(null);
  const currentTrackRef = useRef<QueueTrack | null>(null);
  const currentTimeRef = useRef(0);
  const durationRef = useRef(0);
  const volumeRef = useRef(volume);
  const mutedRef = useRef(muted);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const graphRef = useRef<'none' | 'ready' | 'failed'>('none');
  const advanceRef = useRef<(direction: 1 | -1, auto: boolean) => void>(() => undefined);
  const toggleRef = useRef<() => void>(() => undefined);
  const tRef = useRef(t);
  const toastRef = useRef(toast);

  tRef.current = t;
  toastRef.current = toast;
  volumeRef.current = volume;
  mutedRef.current = muted;

  const ensureAudioGraph = useCallback(() => {
    if (graphRef.current !== 'none') return;
    const audio = audioRef.current;
    graphRef.current = 'failed';
    try {
      if (!audio) return;
      const Ctor: typeof AudioContext | undefined =
        window.AudioContext ??
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!Ctor) return;
      const ctx = new Ctor();
      const source = ctx.createMediaElementSource(audio);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 128;
      analyser.smoothingTimeConstant = 0.82;
      source.connect(analyser);
      analyser.connect(ctx.destination);
      audioCtxRef.current = ctx;
      analyserRef.current = analyser;
      graphRef.current = 'ready';
    } catch {
      analyserRef.current = null;
      graphRef.current = 'failed';
    }
  }, []);

  const resumeCtx = useCallback(() => {
    const ctx = audioCtxRef.current;
    if (ctx && ctx.state === 'suspended') {
      ctx.resume().catch(() => undefined);
    }
  }, []);

  const labelFor = useCallback((track: QueueTrack | undefined): string => {
    if (track && track.title) return track.title;
    return tRef.current('library.untitled');
  }, []);

  const showPreviewIssue = useCallback(
    (track: QueueTrack) => {
      const key = track.previewAvailable ? 'player.missing' : 'player.unsupported';
      toastRef.current.error(tRef.current(key, { title: labelFor(track) }));
    },
    [labelFor],
  );

  const loadAndPlay = useCallback(
    (track: QueueTrack) => {
      const audio = audioRef.current;
      if (!audio) return;
      if (!track.previewAvailable || !track.previewUrl) {
        showPreviewIssue(track);
        return;
      }
      ensureAudioGraph();
      currentIdRef.current = track.id;
      setCurrentIdState(track.id);
      currentTrackRef.current = track;
      setCurrentTrackState(track);
      currentTimeRef.current = 0;
      setCurrentTimeState(0);
      const fallbackDuration = track.durationSeconds ?? 0;
      durationRef.current = fallbackDuration;
      setDurationState(fallbackDuration);
      setBufferingState(true);
      audio.src = track.previewUrl;
      audio.load();
      resumeCtx();
      const promise = audio.play();
      if (promise) {
        promise.catch((error: unknown) => {
          const name = error instanceof DOMException ? error.name : '';
          if (name === 'AbortError') return;
          if (name === 'NotAllowedError') {
            setPlayingState(false);
            return;
          }
          setPlayingState(false);
          setBufferingState(false);
          toastRef.current.error(tRef.current('player.playbackError', { title: labelFor(track) }));
        });
      }
    },
    [ensureAudioGraph, resumeCtx, showPreviewIssue, labelFor],
  );

  const advance = useCallback(
    (direction: 1 | -1, auto: boolean) => {
      const q = queueRef.current;
      if (q.length === 0) {
        if (auto) setPlayingState(false);
        return;
      }
      const cid = currentIdRef.current;
      const idx = q.findIndex((item) => item.id === cid);
      const order: number[] = [];
      if (direction === 1) {
        for (let i = idx + 1; i < q.length; i += 1) order.push(i);
        if (!auto) {
          for (let i = 0; i < (idx === -1 ? q.length : idx); i += 1) order.push(i);
        }
      } else {
        for (let i = (idx === -1 ? q.length : idx) - 1; i >= 0; i -= 1) order.push(i);
        for (let i = q.length - 1; i > idx; i -= 1) order.push(i);
      }
      let skipped = 0;
      for (const i of order) {
        const candidate = q[i];
        if (candidate.previewAvailable && candidate.previewUrl) {
          if (skipped > 0) {
            toastRef.current.info(tRef.current('player.skippedUnavailable', { n: skipped }));
          }
          loadAndPlay(candidate);
          return;
        }
        skipped += 1;
      }
      if (auto) {
        setPlayingState(false);
        setBufferingState(false);
        return;
      }
      if (skipped > 0) {
        toastRef.current.info(tRef.current('player.skippedUnavailable', { n: skipped }));
      } else {
        toastRef.current.info(tRef.current('player.noQueueNext'));
      }
    },
    [loadAndPlay],
  );

  useEffect(() => {
    advanceRef.current = advance;
  }, [advance]);

  useEffect(() => {
    const audio = new Audio();
    audio.preload = 'metadata';
    audio.volume = volumeRef.current;
    audio.muted = mutedRef.current;
    audioRef.current = audio;

    const onMetadata = () => {
      const value = audio.duration;
      if (Number.isFinite(value) && value > 0) {
        durationRef.current = value;
        setDurationState(value);
      }
    };
    const onDurationChange = () => onMetadata();
    const onTimeUpdate = () => {
      currentTimeRef.current = audio.currentTime;
      setCurrentTimeState(audio.currentTime);
    };
    const onPlay = () => setPlayingState(true);
    const onPause = () => setPlayingState(false);
    const onWaiting = () => setBufferingState(true);
    const onPlaying = () => {
      setBufferingState(false);
      setPlayingState(true);
    };
    const onCanPlay = () => setBufferingState(false);
    const onEnded = () => advanceRef.current(1, true);
    const onError = () => {
      if (!audio.getAttribute('src')) return;
      const cid = currentIdRef.current;
      if (cid === null) return;
      const track = queueRef.current.find((item) => item.id === cid);
      setPlayingState(false);
      setBufferingState(false);
      toastRef.current.error(
        tRef.current('player.playbackError', { title: labelFor(track) }),
      );
    };

    audio.addEventListener('loadedmetadata', onMetadata);
    audio.addEventListener('durationchange', onDurationChange);
    audio.addEventListener('timeupdate', onTimeUpdate);
    audio.addEventListener('play', onPlay);
    audio.addEventListener('pause', onPause);
    audio.addEventListener('waiting', onWaiting);
    audio.addEventListener('playing', onPlaying);
    audio.addEventListener('canplay', onCanPlay);
    audio.addEventListener('ended', onEnded);
    audio.addEventListener('error', onError);

    return () => {
      audio.pause();
      audio.removeEventListener('loadedmetadata', onMetadata);
      audio.removeEventListener('durationchange', onDurationChange);
      audio.removeEventListener('timeupdate', onTimeUpdate);
      audio.removeEventListener('play', onPlay);
      audio.removeEventListener('pause', onPause);
      audio.removeEventListener('waiting', onWaiting);
      audio.removeEventListener('playing', onPlaying);
      audio.removeEventListener('canplay', onCanPlay);
      audio.removeEventListener('ended', onEnded);
      audio.removeEventListener('error', onError);
      audio.removeAttribute('src');
      audio.load();
      if (graphRef.current === 'ready') {
        const ctx = audioCtxRef.current;
        audioCtxRef.current = null;
        analyserRef.current = null;
        graphRef.current = 'none';
        if (ctx) ctx.close().catch(() => undefined);
      }
      audioRef.current = null;
    };
  }, [labelFor]);

  const setQueue = useCallback((tracks: QueueTrack[]) => {
    if (sameQueue(queueRef.current, tracks)) return;
    queueRef.current = tracks;
    setQueueState(tracks);
    const cid = currentIdRef.current;
    if (cid !== null) {
      // Filtering/searching/sorting must not interrupt playback. If the current
      // track is still in the visible list, refresh its snapshot; if it is not
      // (hidden by a filter), keep it playing as a detached current track and
      // let next/prev/auto-advance navigate the new visible queue.
      const updated = tracks.find((item) => item.id === cid);
      if (updated) {
        currentTrackRef.current = updated;
        setCurrentTrackState(updated);
      }
    }
  }, []);

  const clearCurrent = useCallback(() => {
    const audio = audioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
    }
    currentIdRef.current = null;
    setCurrentIdState(null);
    currentTrackRef.current = null;
    setCurrentTrackState(null);
    setPlayingState(false);
    setBufferingState(false);
    currentTimeRef.current = 0;
    setCurrentTimeState(0);
    durationRef.current = 0;
    setDurationState(0);
  }, []);

  const dropCurrentIfMissing = useCallback(
    (validIds: number[]) => {
      const cid = currentIdRef.current;
      if (cid === null) return;
      if (!validIds.includes(cid)) clearCurrent();
    },
    [clearCurrent],
  );

  const playTrack = useCallback(
    (track: QueueTrack) => {
      if (!track.previewAvailable || !track.previewUrl) {
        showPreviewIssue(track);
        return;
      }
      const audio = audioRef.current;
      if (!audio) return;
      if (currentIdRef.current === track.id) {
        if (audio.paused || audio.ended) {
          ensureAudioGraph();
          resumeCtx();
          const promise = audio.play();
          if (promise) {
            promise.catch((error: unknown) => {
              const name = error instanceof DOMException ? error.name : '';
              if (name === 'AbortError') return;
              setPlayingState(false);
              if (name !== 'NotAllowedError') {
                toastRef.current.error(tRef.current('player.playbackError', { title: labelFor(track) }));
              }
            });
          }
        } else {
          audio.pause();
        }
        return;
      }
      loadAndPlay(track);
    },
    [ensureAudioGraph, resumeCtx, showPreviewIssue, loadAndPlay, labelFor],
  );

  const play = useCallback(() => {
    const audio = audioRef.current;
    if (!audio) return;
    if (currentIdRef.current === null) {
      const first = queueRef.current.find((item) => item.previewAvailable && item.previewUrl);
      if (first) loadAndPlay(first);
      return;
    }
    ensureAudioGraph();
    resumeCtx();
    const promise = audio.play();
    if (promise) {
      promise.catch((error: unknown) => {
        const name = error instanceof DOMException ? error.name : '';
        if (name === 'AbortError' || name === 'NotAllowedError') return;
        setPlayingState(false);
        toastRef.current.error(tRef.current('player.playbackError', { title: '' }));
      });
    }
  }, [ensureAudioGraph, resumeCtx, loadAndPlay]);

  const pause = useCallback(() => {
    audioRef.current?.pause();
  }, []);

  const toggle = useCallback(() => {
    const audio = audioRef.current;
    if (!audio) return;
    if (currentIdRef.current === null) {
      play();
      return;
    }
    if (audio.paused || audio.ended) play();
    else pause();
  }, [play, pause]);

  const next = useCallback(() => advance(1, false), [advance]);
  const prev = useCallback(() => {
    const audio = audioRef.current;
    if (!audio) return;
    if (currentIdRef.current === null) {
      const first = queueRef.current.find((item) => item.previewAvailable && item.previewUrl);
      if (first) loadAndPlay(first);
      return;
    }
    if (audio.currentTime > 3) {
      try {
        audio.currentTime = 0;
      } catch {
        /* ignore */
      }
      currentTimeRef.current = 0;
      setCurrentTimeState(0);
      return;
    }
    advance(-1, false);
  }, [advance, loadAndPlay]);

  const seek = useCallback((seconds: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    const max = durationRef.current > 0 ? durationRef.current : seconds;
    const value = Math.min(Math.max(seconds, 0), max);
    try {
      audio.currentTime = value;
    } catch {
      /* ignore */
    }
    currentTimeRef.current = value;
    setCurrentTimeState(value);
  }, []);

  const setVolume = useCallback((value: number) => {
    const clamped = Math.min(1, Math.max(0, value));
    const audio = audioRef.current;
    if (audio) {
      audio.volume = clamped;
      if (clamped > 0 && audio.muted) {
        audio.muted = false;
        mutedRef.current = false;
        setMutedState(false);
        try {
          localStorage.setItem('nm.muted', '0');
        } catch {
          /* ignore */
        }
      }
    }
    volumeRef.current = clamped;
    setVolumeState(clamped);
    try {
      localStorage.setItem('nm.volume', String(clamped));
    } catch {
      /* ignore */
    }
  }, []);

  const toggleMute = useCallback(() => {
    const audio = audioRef.current;
    const nextMuted = !mutedRef.current;
    if (audio) audio.muted = nextMuted;
    mutedRef.current = nextMuted;
    setMutedState(nextMuted);
    try {
      localStorage.setItem('nm.muted', nextMuted ? '1' : '0');
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    toggleRef.current = toggle;
  }, [toggle]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.code !== 'Space' && event.key !== ' ') return;
      if (event.defaultPrevented || event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (
          tag === 'INPUT' ||
          tag === 'TEXTAREA' ||
          tag === 'SELECT' ||
          tag === 'BUTTON' ||
          tag === 'A' ||
          target.isContentEditable
        ) {
          return;
        }
        if (target.closest('[role="dialog"]')) return;
      }
      if (document.querySelector('[aria-modal="true"]')) return;
      event.preventDefault();
      toggleRef.current();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const value = useMemo<PlayerContextValue>(
    () => ({
      queue,
      currentId,
      current: currentTrack,
      playing,
      buffering,
      currentTime,
      duration,
      volume,
      muted,
      analyserRef,
      setQueue,
      dropCurrentIfMissing,
      playTrack,
      toggle,
      play,
      pause,
      next,
      prev,
      seek,
      setVolume,
      toggleMute,
      isCurrent: (id: number) => currentId === id,
    }),
    [
      queue,
      currentId,
      currentTrack,
      playing,
      buffering,
      currentTime,
      duration,
      volume,
      muted,
      setQueue,
      dropCurrentIfMissing,
      playTrack,
      toggle,
      play,
      pause,
      next,
      prev,
      seek,
      setVolume,
      toggleMute,
    ],
  );

  return <PlayerContext.Provider value={value}>{children}</PlayerContext.Provider>;
}

export function usePlayer(): PlayerContextValue {
  const ctx = useContext(PlayerContext);
  if (!ctx) throw new Error('usePlayer must be used inside PlayerProvider');
  return ctx;
}
