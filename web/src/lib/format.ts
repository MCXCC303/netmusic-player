export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  return String(m) + ':' + String(s).padStart(2, '0');
}

export function formatClock(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
  const total = Math.floor(seconds);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return String(m) + ':' + String(s).padStart(2, '0');
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return '—';
  if (bytes < 1024) return String(bytes) + ' B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return (value >= 100 ? value.toFixed(0) : value.toFixed(1)) + ' ' + units[index];
}

export function formatBitrate(bps: number | null | undefined): string {
  if (bps === null || bps === undefined || !Number.isFinite(bps) || bps <= 0) return '';
  return Math.round(bps / 1000) + ' kbps';
}

export function formatSampleRate(hz: number | null | undefined): string {
  if (hz === null || hz === undefined || !Number.isFinite(hz) || hz <= 0) return '';
  return (hz / 1000).toFixed(hz % 1000 === 0 ? 0 : 1) + ' kHz';
}

export function formatLocalDate(iso: string | null | undefined, language: string): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(language === 'en' ? 'en-GB' : 'zh-CN', {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(date);
  } catch {
    return date.toLocaleString();
  }
}

export function formatLocalDateSeconds(iso: string | null | undefined, language: string): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(language === 'en' ? 'en-GB' : 'zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(date);
  } catch {
    return date.toLocaleString();
  }
}

export function formatLocalDay(iso: string | null | undefined, language: string): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(language === 'en' ? 'en-GB' : 'zh-CN', {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
    }).format(date);
  } catch {
    return date.toLocaleDateString();
  }
}

export function pluralizeArtists(artists: string[] | null | undefined): string {
  if (!artists || artists.length === 0) return '';
  return artists.join(', ');
}

export function formatCoarseTime(iso: string | null | undefined, language: string): string {
  return formatLocalDay(iso, language);
}

export function clampNumber(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

/** File name without its final extension (works with POSIX and Windows paths). */
export function fileNameStem(sourcePath: string | null | undefined): string {
  if (!sourcePath) return '';
  const normalized = String(sourcePath).replace(/\\/g, '/');
  const base = normalized.slice(normalized.lastIndexOf('/') + 1).trim();
  if (!base) return '';
  const dot = base.lastIndexOf('.');
  const stem = dot > 0 ? base.slice(0, dot) : base;
  return stem.trim();
}

export interface DisplayTitle {
  title: string;
  fallback: boolean;
}

/** Display title for UI only; metadata, print placeholders and exported data stay untouched. */
export function titleFromParts(
  rawTitle: string | null | undefined,
  sourcePath: string | null | undefined,
  untitled: string,
): DisplayTitle {
  const metadataTitle = (rawTitle || '').trim();
  if (metadataTitle) return { title: metadataTitle, fallback: false };
  const stem = fileNameStem(sourcePath);
  if (stem) return { title: stem, fallback: true };
  return { title: untitled, fallback: true };
}

export function displayTitleFor(
  track: { metadata?: { title?: string | null } | null; source_path?: string | null },
  untitled: string,
): DisplayTitle {
  return titleFromParts(track.metadata?.title, track.source_path, untitled);
}

export function sortTitleFor(track: {
  metadata?: { title?: string | null } | null;
  source_path?: string | null;
}): string {
  return (track.metadata?.title || '').trim() || fileNameStem(track.source_path);
}
