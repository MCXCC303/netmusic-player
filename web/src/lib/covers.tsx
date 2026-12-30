import { useEffect, useMemo, useState, type ReactNode } from 'react';
import type { Track } from './types';

export interface SleevePalette {
  bg: string;
  shape: string;
  accent: string;
  text: string;
  glow: string;
}

const PALETTES: SleevePalette[] = [
  { bg: '#171310', shape: '#ff4b26', accent: '#c8f04b', text: '#f2e9d8', glow: '#ff4b26' },
  { bg: '#ff4b26', shape: '#171310', accent: '#f2e9d8', text: '#171310', glow: '#ff5a36' },
  { bg: '#c8f04b', shape: '#171310', accent: '#ff4b26', text: '#171310', glow: '#c8f04b' },
  { bg: '#f2e9d8', shape: '#171310', accent: '#ff4b26', text: '#171310', glow: '#e8a13a' },
  { bg: '#14332f', shape: '#f0b45a', accent: '#f2e9d8', text: '#f2e9d8', glow: '#2f9c86' },
  { bg: '#5c1612', shape: '#f2e9d8', accent: '#ff4b26', text: '#f2e9d8', glow: '#e0452c' },
  { bg: '#e8a13a', shape: '#171310', accent: '#f2e9d8', text: '#171310', glow: '#e8a13a' },
  { bg: '#151210', shape: '#f2e9d8', accent: '#ff4b26', text: '#f2e9d8', glow: '#f2e9d8' },
];

export type SleevePattern = 'grooves' | 'bars' | 'halftone' | 'waves' | 'orbit' | 'grid';
const PATTERNS: SleevePattern[] = ['grooves', 'bars', 'halftone', 'waves', 'orbit', 'grid'];

function xmur3(str: string): () => number {
  let h = 1779033703 ^ str.length;
  for (let i = 0; i < str.length; i += 1) {
    h = Math.imul(h ^ str.charCodeAt(i), 3432918353);
    h = (h << 13) | (h >>> 19);
  }
  return () => {
    h = Math.imul(h ^ (h >>> 16), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    h ^= h >>> 16;
    return h >>> 0;
  };
}

function mulberry32(seed: number): () => number {
  let a = seed;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeRng(seed: string): () => number {
  const hash = xmur3(seed || 'seed');
  return mulberry32(hash());
}

function seedNumber(seed: string): number {
  return xmur3(seed || 'seed')();
}

export function sleeveSeedForTrack(track: Pick<Track, 'short_hash' | 'source_sha256' | 'id'>): string {
  return track.short_hash || track.source_sha256 || 'track-' + String(track.id);
}

export function paletteForSeed(seed: string): SleevePalette {
  return PALETTES[seedNumber(seed) % PALETTES.length];
}

export function glowForSeed(seed: string): string {
  return paletteForSeed(seed).glow;
}

function renderPattern(pattern: SleevePattern, palette: SleevePalette, rng: () => number) {
  const nodes: ReactNode[] = [];
  const r = (min: number, max: number) => min + rng() * (max - min);
  const key = (name: string) => pattern + '-' + name;

  if (pattern === 'grooves') {
    const cx = Math.round(r(95, 205));
    const cy = Math.round(r(95, 195));
    nodes.push(
      <circle key={key('disc')} cx={cx} cy={cy} r={r(96, 126)} fill={palette.shape} />,
    );
    let radius = r(34, 44);
    let index = 0;
    while (radius < 260) {
      const accent = index % 5 === 3;
      nodes.push(
        <circle
          key={key('ring-' + index)}
          cx={cx}
          cy={cy}
          r={radius}
          fill="none"
          stroke={accent ? palette.accent : palette.bg}
          strokeWidth={accent ? r(4, 7) : r(1.5, 3.5)}
          opacity={accent ? 1 : r(0.5, 0.9)}
        />,
      );
      radius += r(11, 20);
      index += 1;
    }
    nodes.push(<circle key={key('core')} cx={cx} cy={cy} r={r(16, 24)} fill={palette.bg} />);
    nodes.push(
      <rect key={key('bar')} x={-20} y={Math.round(r(216, 250))} width={340} height={r(10, 22)} fill={palette.accent} transform="rotate(-6 150 150)" />,
    );
  } else if (pattern === 'bars') {
    let x = -8;
    let i = 0;
    while (x < 290) {
      const width = Math.round(r(16, 54));
      const colors = [palette.shape, palette.accent, palette.text, palette.bg];
      const color = i % 4 === 3 ? colors[1] : colors[i % 3];
      const top = i % 3 === 0 ? 0 : Math.round(r(40, 150));
      nodes.push(<rect key={key('bar-' + i)} x={x} y={top} width={width} height={300 - top} fill={color} />);
      x += width + (i % 4 === 1 ? 0 : Math.round(r(0, 8)));
      i += 1;
    }
    const cx = Math.round(r(80, 220));
    const cy = Math.round(r(70, 150));
    nodes.push(<circle key={key('disc')} cx={cx} cy={cy} r={r(46, 78)} fill={palette.bg} />);
    nodes.push(<circle key={key('disc2')} cx={cx} cy={cy} r={r(20, 34)} fill={palette.shape} />);
    nodes.push(<rect key={key('band')} x={0} y={Math.round(r(210, 236))} width={300} height={r(18, 28)} fill={palette.bg} opacity={0.86} />);
  } else if (pattern === 'halftone') {
    const cornerX = rng() > 0.5 ? 0 : 300;
    const cornerY = rng() > 0.5 ? 0 : 300;
    const spacing = 26;
    for (let iy = 0; iy < 12; iy += 1) {
      for (let ix = 0; ix < 12; ix += 1) {
        const px = 14 + ix * spacing;
        const py = 14 + iy * spacing;
        const distance = Math.hypot(px - cornerX, py - cornerY) / 420;
        const radius = Math.max(0.6, 13.5 * (1 - distance) + r(-1.2, 1.2));
        const hot = distance < 0.34 && (ix + iy) % 3 === 0;
        nodes.push(
          <circle key={key('dot-' + ix + '-' + iy)} cx={px} cy={py} r={radius} fill={hot ? palette.accent : palette.shape} />,
        );
      }
    }
    nodes.push(<rect key={key('strip')} x={0} y={250} width={300} height={50} fill={palette.bg} />);
    nodes.push(<rect key={key('rule')} x={0} y={246} width={300} height={4} fill={palette.accent} />);
  } else if (pattern === 'waves') {
    nodes.push(<circle key={key('sun')} cx={Math.round(r(180, 250))} cy={Math.round(r(50, 96))} r={r(34, 56)} fill={palette.accent} />);
    for (let i = 0; i < 9; i += 1) {
      const baseY = 26 + i * 32 + r(-6, 6);
      const amp = r(8, 26);
      const period = r(90, 170);
      const phase = r(0, Math.PI * 2);
      let d = '';
      for (let x = -20; x <= 320; x += 10) {
        const y = baseY + Math.sin((x / period) * Math.PI * 2 + phase) * amp;
        d += (x === -20 ? 'M' : 'L') + String(x) + ' ' + y.toFixed(1) + ' ';
      }
      const color = i % 4 === 2 ? palette.accent : i % 4 === 3 ? palette.text : palette.shape;
      nodes.push(
        <path key={key('wave-' + i)} d={d} fill="none" stroke={color} strokeWidth={r(4, 11)} strokeLinecap="round" />,
      );
    }
    nodes.push(<rect key={key('floor')} x={0} y={270} width={300} height={30} fill={palette.bg} />);
  } else if (pattern === 'orbit') {
    const cx = Math.round(r(110, 190));
    const cy = Math.round(r(105, 165));
    nodes.push(<circle key={key('planet')} cx={cx} cy={cy} r={r(72, 104)} fill={palette.shape} />);
    nodes.push(<circle key={key('moon')} cx={cx + r(48, 86)} cy={cy - r(30, 70)} r={r(26, 48)} fill={palette.accent} />);
    nodes.push(
      <circle key={key('orbit')} cx={cx} cy={cy} r={r(118, 146)} fill="none" stroke={palette.text} strokeWidth={r(1.5, 3)} strokeDasharray={rng() > 0.5 ? '3 9' : 'none'} />,
    );
    for (let i = 0; i < 4; i += 1) {
      nodes.push(<rect key={key('rule-' + i)} x={20} y={24 + i * 12} width={r(60, 150)} height={3} fill={palette.text} opacity={0.7} />);
    }
    nodes.push(<rect key={key('bar')} x={0} y={262} width={300} height={12} fill={palette.accent} />);
    nodes.push(<rect key={key('bar2')} x={0} y={280} width={300} height={20} fill={palette.shape} />);
  } else {
    const cell = 62;
    for (let iy = 0; iy < 5; iy += 1) {
      for (let ix = 0; ix < 5; ix += 1) {
        const roll = rng();
        let fill = 'none';
        if (roll > 0.68) fill = palette.shape;
        else if (roll > 0.54) fill = palette.accent;
        else if (roll > 0.44) fill = palette.text;
        if (fill !== 'none') {
          const inset = rng() > 0.7 ? 10 : 0;
          nodes.push(
            <rect
              key={key('cell-' + ix + '-' + iy)}
              x={ix * cell + inset}
              y={iy * cell + inset}
              width={cell - inset * 2}
              height={cell - inset * 2}
              fill={fill}
              opacity={fill === palette.text ? 0.9 : 1}
            />,
          );
        }
      }
    }
    nodes.push(
      <circle key={key('ring')} cx={Math.round(r(110, 190))} cy={Math.round(r(110, 190))} r={r(70, 100)} fill="none" stroke={palette.bg} strokeWidth={r(10, 18)} />,
    );
    nodes.push(<rect key={key('slash')} x={-30} y={Math.round(r(90, 170))} width={360} height={r(10, 18)} fill={palette.bg} transform="rotate(-24 150 150)" />);
  }
  return nodes;
}

export function GenerativeSleeve({
  seed,
  className,
  label,
}: {
  seed: string;
  className?: string;
  label?: string;
}) {
  const art = useMemo(() => {
    const safeSeed = seed || 'seed';
    const rng = makeRng(safeSeed);
    const pattern = PATTERNS[seedNumber(safeSeed + ':p') % PATTERNS.length];
    const palette = PALETTES[seedNumber(safeSeed) % PALETTES.length];
    const shapes = renderPattern(pattern, palette, rng);
    return { palette, pattern, shapes, code: safeSeed.replace(/[^a-zA-Z0-9]/g, '').slice(0, 4).toUpperCase() || 'MPR' };
  }, [seed]);

  return (
    <svg
      className={'sleeve-svg' + (className ? ' ' + className : '')}
      viewBox="0 0 300 300"
      preserveAspectRatio="xMidYMid slice"
      role="img"
      aria-label={label ?? 'Generative sleeve art'}
    >
      <rect width="300" height="300" fill={art.palette.bg} />
      {art.shapes}
      <g opacity="0.78">
        <path d="M10 26V10h16" fill="none" stroke={art.palette.text} strokeWidth="2" />
        <path d="M290 26V10h-16" fill="none" stroke={art.palette.text} strokeWidth="2" />
        <path d="M10 274v16h16" fill="none" stroke={art.palette.text} strokeWidth="2" />
        <path d="M290 274v16h-16" fill="none" stroke={art.palette.text} strokeWidth="2" />
      </g>
      <g>
        <rect x="16" y="270" width="60" height="16" fill={art.palette.bg} />
        <text
          x="21"
          y="282"
          fontFamily="'JetBrains Mono Variable', monospace"
          fontSize="9"
          fontWeight="700"
          letterSpacing="1.6"
          fill={art.palette.text}
        >
          MPR–{art.code}
        </text>
      </g>
      <circle cx="272" cy="278" r="5" fill={art.palette.accent} />
    </svg>
  );
}

interface SleeveProps {
  seed: string;
  coverUrl?: string | null;
  hasCover?: boolean;
  alt: string;
  className?: string;
  eager?: boolean;
  decorative?: boolean;
}

export function Sleeve({ seed, coverUrl, hasCover, alt, className, eager, decorative }: SleeveProps) {
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    setFailed(false);
  }, [coverUrl, hasCover]);
  const cls = 'sleeve' + (className ? ' ' + className : '');
  if (hasCover && coverUrl && !failed) {
    return (
      <span className={cls}>
        <img
          className="sleeve__img"
          src={coverUrl}
          alt={decorative ? '' : alt}
          loading={eager ? 'eager' : 'lazy'}
          draggable={false}
          onError={() => setFailed(true)}
        />
      </span>
    );
  }
  return (
    <span className={cls}>
      <GenerativeSleeve seed={seed} label={decorative ? '' : alt} />
    </span>
  );
}

const accentCache = new Map<string, string>();

export async function extractCoverAccent(url: string, fallback: string): Promise<string> {
  const cached = accentCache.get(url);
  if (cached) return cached;
  return new Promise((resolve) => {
    const image = new Image();
    image.decoding = 'async';
    image.onload = () => {
      try {
        const canvas = document.createElement('canvas');
        canvas.width = 24;
        canvas.height = 24;
        const ctx = canvas.getContext('2d');
        if (!ctx) {
          resolve(fallback);
          return;
        }
        ctx.drawImage(image, 0, 0, 24, 24);
        const data = ctx.getImageData(0, 0, 24, 24).data;
        let r = 0;
        let g = 0;
        let b = 0;
        let total = 0;
        for (let i = 0; i < data.length; i += 4) {
          const pr = data[i];
          const pg = data[i + 1];
          const pb = data[i + 2];
          const max = Math.max(pr, pg, pb);
          const min = Math.min(pr, pg, pb);
          const sat = max === 0 ? 0 : (max - min) / max;
          const lum = (0.299 * pr + 0.587 * pg + 0.114 * pb) / 255;
          if (lum < 0.1 || lum > 0.94) continue;
          const weight = 0.15 + sat * sat * 2.2 + (1 - Math.abs(lum - 0.55)) * 0.4;
          r += pr * weight;
          g += pg * weight;
          b += pb * weight;
          total += weight;
        }
        let color = fallback;
        if (total > 0.5) {
          const rr = Math.round(r / total);
          const gg = Math.round(g / total);
          const bb = Math.round(b / total);
          const max = Math.max(rr, gg, bb);
          const min = Math.min(rr, gg, bb);
          const sat = max === 0 ? 0 : (max - min) / max;
          const lum = (0.299 * rr + 0.587 * gg + 0.114 * bb) / 255;
          if (sat > 0.16 && lum > 0.16 && lum < 0.84) {
            color = '#' + [rr, gg, bb].map((value) => value.toString(16).padStart(2, '0')).join('');
          }
        }
        accentCache.set(url, color);
        resolve(color);
      } catch {
        resolve(fallback);
      }
    };
    image.onerror = () => resolve(fallback);
    image.src = url;
  });
}
