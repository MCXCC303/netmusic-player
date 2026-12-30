import type { MessageKey, TranslateVars } from './i18n';
import type { JobTranscode, TranscodeConfig, TranscodeOverride } from './types';

interface TranscodeLike {
  format: 'mp3' | 'flac';
  mp3_bitrate_kbps: number;
  flac_sample_rate_hz: number;
  flac_bits_per_sample: number;
}

type T = (key: MessageKey, vars?: TranslateVars) => string;

export function transcodeSummary(tr: TranscodeLike, t: T): string {
  if (tr.format === 'mp3') return t('job.transcode.mp3', { bitrate: tr.mp3_bitrate_kbps });
  return t(tr.flac_bits_per_sample === 24 ? 'job.transcode.flac24' : 'job.transcode.flac16', {
    rate: tr.flac_sample_rate_hz,
  });
}

export function jobTranscodeInitial(jobTranscode: JobTranscode, settings?: TranscodeConfig | null): TranscodeOverride {
  if (settings) {
    return {
      format: settings.format,
      mp3_bitrate_kbps: settings.mp3_bitrate_kbps,
      flac_sample_rate_hz: settings.flac_sample_rate_hz,
      flac_bits_per_sample: settings.flac_bits_per_sample,
    };
  }
  return {
    format: jobTranscode.format,
    mp3_bitrate_kbps: jobTranscode.mp3_bitrate_kbps,
    flac_sample_rate_hz: jobTranscode.flac_sample_rate_hz,
    flac_bits_per_sample: jobTranscode.flac_bits_per_sample,
  };
}

export function validateTranscode(tr: TranscodeOverride): boolean {
  if (tr.format !== 'mp3' && tr.format !== 'flac') return false;
  if (tr.mp3_bitrate_kbps !== undefined) {
    if (!Number.isInteger(tr.mp3_bitrate_kbps) || tr.mp3_bitrate_kbps < 32 || tr.mp3_bitrate_kbps > 320) return false;
  }
  if (tr.flac_sample_rate_hz !== undefined) {
    if (!Number.isInteger(tr.flac_sample_rate_hz) || tr.flac_sample_rate_hz < 8000 || tr.flac_sample_rate_hz > 192000) return false;
  }
  if (tr.flac_bits_per_sample !== undefined && tr.flac_bits_per_sample !== 16 && tr.flac_bits_per_sample !== 24) return false;
  return true;
}
