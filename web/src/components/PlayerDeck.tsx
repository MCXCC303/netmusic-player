import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { Loader2, Pause, Play, SkipBack, SkipForward, Volume2, VolumeX } from 'lucide-react';
import { extractCoverAccent, glowForSeed, Sleeve } from '../lib/covers';
import { formatClock } from '../lib/format';
import { useI18n } from '../lib/i18n';
import { usePlayer } from '../lib/player';
import { LogoMark } from './Logo';

function VuMeter() {
  const { analyserRef, playing } = usePlayer();
  const { t } = useI18n();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const W = canvas.width;
    const H = canvas.height;
    const BARS = 22;
    const GAP = 5;
    const barW = (W - GAP * (BARS - 1)) / BARS;
    const levels = new Float32Array(BARS);
    const freq = new Uint8Array(64);
    let raf = 0;
    let active = true;
    const started = performance.now();

    const drawSlots = () => {
      ctx.clearRect(0, 0, W, H);
      ctx.fillStyle = 'rgba(242, 233, 216, 0.13)';
      for (let i = 0; i < BARS; i += 1) {
        ctx.fillRect(i * (barW + GAP), H - 4, barW, 4);
      }
    };

    const draw = () => {
      if (!active) return;
      const analyser = analyserRef.current;
      let values: Uint8Array | null = null;
      if (playing && analyser) {
        analyser.getByteFrequencyData(freq);
        values = freq;
      }
      const now = (performance.now() - started) / 1000;
      drawSlots();
      let energy = 0;
      for (let i = 0; i < BARS; i += 1) {
        let target = 0;
        if (playing) {
          if (values) {
            const pos = Math.pow(i / (BARS - 1), 1.55);
            const index = Math.min(values.length - 1, Math.floor(pos * values.length * 0.78));
            target = Math.min(1, Math.pow(values[index] / 255, 1.25) * 1.55 + 0.04);
          } else {
            target =
              0.12 +
              0.22 * Math.abs(Math.sin(now * 4.6 + i * 0.55)) +
              0.12 * Math.abs(Math.sin(now * 9.7 + i * 1.3));
          }
        }
        const rate = target > levels[i] ? 0.55 : 0.11;
        levels[i] += (target - levels[i]) * rate;
        energy += levels[i];
        const height = Math.max(3, Math.min(1, levels[i]) * H);
        const x = i * (barW + GAP);
        const gradient = ctx.createLinearGradient(0, H, 0, H - height);
        gradient.addColorStop(0, '#f2e9d8');
        gradient.addColorStop(0.58, '#f2e9d8');
        gradient.addColorStop(0.8, '#c8f04b');
        gradient.addColorStop(1, '#ff4b26');
        ctx.fillStyle = gradient;
        ctx.fillRect(x, H - height, barW, height);
      }
      if (playing || energy > 0.02) {
        raf = requestAnimationFrame(draw);
      } else {
        drawSlots();
      }
    };

    raf = requestAnimationFrame(draw);
    return () => {
      active = false;
      cancelAnimationFrame(raf);
    };
  }, [analyserRef, playing]);

  return (
    <canvas
      ref={canvasRef}
      width={288}
      height={76}
      className="vu-canvas"
      role="img"
      aria-label={t('player.vuLabel')}
    />
  );
}

export function PlayerDeck() {
  const { t } = useI18n();
  const player = usePlayer();
  const {
    queue,
    current,
    playing,
    buffering,
    currentTime,
    duration,
    volume,
    muted,
    toggle,
    next,
    prev,
    seek,
    setVolume,
    toggleMute,
  } = player;
  const [dragValue, setDragValue] = useState<number | null>(null);
  const currentRef = useRef(current);
  currentRef.current = current;

  useEffect(() => {
    const root = document.documentElement;
    const fallback = current ? glowForSeed(current.seed) : '#ff4b26';
    root.style.setProperty('--ambient', fallback);
    let cancelled = false;
    if (current?.hasCover && current.coverUrl) {
      const id = current.id;
      const url = current.coverUrl;
      void extractCoverAccent(url, fallback).then((color) => {
        if (cancelled) return;
        if (currentRef.current?.id === id) root.style.setProperty('--ambient', color);
      });
    }
    return () => {
      cancelled = true;
    };
  }, [current?.id, current?.seed, current?.hasCover, current?.coverUrl]);

  const total = duration > 0 ? duration : current?.durationSeconds ?? 0;
  const baseTime = Math.min(currentTime, total > 0 ? total : currentTime);
  const shownTime = dragValue !== null ? dragValue : baseTime;
  const pct = total > 0 ? Math.min(100, Math.max(0, (shownTime / total) * 100)) : 0;
  const trackTitle = current ? current.title || t('library.untitled') : '';
  const titleFallback = Boolean(current && (current.titleFromFile || !current.title));
  const queueIndex = current ? queue.findIndex((item) => item.id === current.id) : -1;
  const queuePos = queueIndex >= 0 ? String(queueIndex + 1).padStart(2, '0') : '—';
  const queueLen = queue.length > 0 ? String(queue.length).padStart(2, '0') : '—';
  const shownVolume = muted ? 0 : volume;
  const hasAny = Boolean(current) || queue.length > 0;

  return (
    <footer
      className={'deck' + (playing ? ' deck--playing' : '') + (current ? '' : ' deck--idle')}
      data-testid="player"
      role="region"
      aria-label={t('player.region')}
    >
      <div className="deck__glow" aria-hidden="true" />
      <div className="deck__inner">
        <div className="deck__platter">
          <div className={'vinyl' + (playing ? ' is-spinning' : '')}>
            <div className="vinyl__grooves" aria-hidden="true" />
            <div className="vinyl__label">
              {current ? (
                <Sleeve
                  seed={current.seed}
                  coverUrl={current.coverUrl}
                  hasCover={current.hasCover}
                  alt=""
                  decorative
                  className="vinyl__sleeve"
                  eager
                />
              ) : (
                <span className="vinyl__blank" aria-hidden="true">
                  <LogoMark size={34} />
                </span>
              )}
            </div>
            <div className="vinyl__hole" aria-hidden="true" />
            <div className="vinyl__sheen" aria-hidden="true" />
          </div>
          <svg
            className={'tonearm' + (playing ? ' is-down' : '')}
            viewBox="0 0 64 96"
            aria-hidden="true"
          >
            <line x1="51" y1="13" x2="24" y2="80" stroke="currentColor" strokeWidth="4.5" strokeLinecap="round" />
            <circle cx="51" cy="13" r="9.5" fill="var(--deck-accent, #ff4b26)" stroke="currentColor" strokeWidth="2.2" />
            <circle cx="51" cy="13" r="3" fill="var(--deck-ink, #f2e9d8)" />
            <g transform="rotate(36 24 80)">
              <rect x="14" y="74" width="26" height="10" rx="2.5" fill="currentColor" />
              <rect x="34" y="84" width="4" height="7" rx="1" fill="currentColor" />
            </g>
          </svg>
        </div>

        <div className="deck__meta">
          <p className="micro deck__micro">{current ? t('micro.nowPressing') : t('micro.deck')}</p>
          <p
            className={'deck__title' + (titleFallback ? ' title-fallback' : '')}
            data-testid="player-title"
            title={trackTitle || undefined}
          >
            {current ? trackTitle : t('player.noTrack')}
          </p>
          <p className="deck__artist">
            {current
              ? (current.artist || t('library.unknownArtist')) + (current.album ? ' — ' + current.album : '')
              : t('player.noTrackHint')}
          </p>
        </div>

        <div className="deck__transport">
          <div className="deck__buttons">
            <button
              type="button"
              className="deck-btn"
              data-testid="player-prev"
              aria-label={t('player.prev')}
              title={t('player.prev')}
              onClick={prev}
              disabled={!hasAny}
            >
              <SkipBack size={18} fill="currentColor" aria-hidden="true" />
            </button>
            <button
              type="button"
              className="deck-btn deck-btn--play"
              data-testid="player-play"
              aria-label={playing ? t('player.pause') : t('player.play')}
              title={playing ? t('player.pause') : t('player.play')}
              onClick={toggle}
              disabled={!hasAny}
            >
              {buffering ? (
                <Loader2 size={20} className="spin" aria-hidden="true" />
              ) : playing ? (
                <Pause size={20} fill="currentColor" aria-hidden="true" />
              ) : (
                <Play size={20} fill="currentColor" aria-hidden="true" />
              )}
            </button>
            <button
              type="button"
              className="deck-btn"
              data-testid="player-next"
              aria-label={t('player.next')}
              title={t('player.next')}
              onClick={next}
              disabled={!hasAny}
            >
              <SkipForward size={18} fill="currentColor" aria-hidden="true" />
            </button>
          </div>
          <div className="deck__scrub">
            <span className="deck__time" data-testid="player-time">
              {formatClock(shownTime)}
            </span>
            <input
              type="range"
              className="range range--scrub"
              data-testid="player-progress"
              min={0}
              max={total > 0 ? total : 1}
              step={0.1}
              value={total > 0 ? Math.min(shownTime, total) : 0}
              style={{ '--pct': pct + '%' } as CSSProperties}
              disabled={!current || total <= 0}
              aria-label={t('player.progress')}
              aria-valuetext={t('player.seekValue', { time: formatClock(shownTime), total: formatClock(total) })}
              onChange={(event) => {
                const value = Number(event.target.value);
                setDragValue(value);
                seek(value);
              }}
              onPointerUp={() => setDragValue(null)}
              onKeyUp={() => setDragValue(null)}
              onBlur={() => setDragValue(null)}
            />
            <span className="deck__time deck__time--total">{formatClock(total)}</span>
          </div>
        </div>

        <div className="deck__vu">
          <p className="micro deck__micro">{t('micro.vu')}</p>
          <VuMeter />
        </div>

        <div className="deck__volume">
          <p className="micro deck__micro">{t('micro.vol')}</p>
          <div className="deck__volume-row">
            <button
              type="button"
              className="deck-btn deck-btn--small"
              aria-label={muted ? t('player.unmute') : t('player.mute')}
              title={muted ? t('player.unmute') : t('player.mute')}
              onClick={toggleMute}
            >
              {muted || volume === 0 ? (
                <VolumeX size={16} aria-hidden="true" />
              ) : (
                <Volume2 size={16} aria-hidden="true" />
              )}
            </button>
            <input
              type="range"
              className="range range--volume"
              data-testid="player-volume"
              min={0}
              max={1}
              step={0.01}
              value={shownVolume}
              style={{ '--pct': Math.round(shownVolume * 100) + '%' } as CSSProperties}
              aria-label={t('player.volume')}
              aria-valuetext={t('player.volumeValue', { pct: Math.round(shownVolume * 100) })}
              onChange={(event) => setVolume(Number(event.target.value))}
            />
          </div>
        </div>

        <div className="deck__queue">
          <p className="micro deck__micro">{t('micro.queue')}</p>
          <p className="deck__queue-num">
            {queuePos}
            <span> / {queueLen}</span>
          </p>
        </div>
      </div>
      {current && !playing ? (
        <p className="deck__hint" aria-hidden="true">
          <kbd>SPACE</kbd>
          {t('player.kbdHint')}
        </p>
      ) : null}
    </footer>
  );
}
