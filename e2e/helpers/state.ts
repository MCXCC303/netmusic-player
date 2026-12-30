import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { ApiClient, Track } from './api';
import { EXTRA_DIR, FIX, FIXTURES_DIR } from './paths';

export function ensureProgressLong(count = 1): string[] {
  fs.mkdirSync(EXTRA_DIR, { recursive: true });
  const amplitudes = [0.28, 0.34, 0.4, 0.46];
  const out: string[] = [];
  for (let i = 0; i < count; i++) {
    const target = path.join(EXTRA_DIR, `progress_long_${i + 1}.wav`);
    if (!fs.existsSync(target)) {
      const r = spawnSync('ffmpeg', [
        '-hide_banner',
        '-loglevel',
        'error',
        '-y',
        '-f',
        'lavfi',
        '-i',
        `anoisesrc=color=white:amplitude=${amplitudes[i % amplitudes.length]}:sample_rate=44100:duration=240`,
        '-ac',
        '2',
        '-c:a',
        'pcm_s16le',
        target,
      ]);
      if (r.status !== 0) {
        throw new Error(`failed to generate ${target}: ` + r.stderr?.toString());
      }
    }
    out.push(target);
  }
  return out;
}

export async function findTrackByPath(api: ApiClient, sourcePath: string): Promise<Track | undefined> {
  const { tracks } = await api.tracks();
  return tracks.find((t) => t.source_path === sourcePath);
}

export async function ensureTrack(api: ApiClient, sourcePath: string): Promise<Track> {
  const existing = await findTrackByPath(api, sourcePath);
  if (existing) return existing;
  const res = await api.addTrack(sourcePath);
  if (!res.added && !res.track) {
    // Duplicate content pointing at a different path: locate by hash returned in message is not possible; look up by adding existing_track_id.
    if (res.existing_track_id) return api.track(res.existing_track_id);
    throw new Error(`could not ensure track ${sourcePath}: ${JSON.stringify(res)}`);
  }
  const track = res.track ?? (await findTrackByPath(api, sourcePath));
  if (!track) throw new Error(`track missing after add: ${sourcePath}`);
  return track;
}

export async function ensurePublished(api: ApiClient, sourcePath: string): Promise<Track> {
  let track = await ensureTrack(api, sourcePath);
  if (track.status === 'unpublished') {
    const job = await api.publishAndWait([track.id]);
    if (job.items[0]?.status !== 'success') {
      throw new Error(`publishing ${sourcePath} failed: ${JSON.stringify(job.items[0])}`);
    }
    track = await api.track(track.id);
  } else if (track.status === 'withdrawn') {
    track = await api.restore(track.id);
  }
  return track;
}

export async function ensureWithdrawn(api: ApiClient, sourcePath: string): Promise<Track> {
  let track = await ensurePublished(api, sourcePath);
  if (track.status === 'published') {
    track = await api.withdraw(track.id);
  }
  return track;
}

export async function ensureUnpublished(api: ApiClient, sourcePath: string): Promise<Track> {
  let track = await ensureTrack(api, sourcePath);
  if (track.status === 'published') {
    track = await api.withdraw(track.id);
  }
  if (track.status === 'withdrawn') {
    const result = await api.deleteArchive(track.id);
    track = result.track ?? (await api.track(track.id));
  }
  return track;
}

export async function ensureScanned(api: ApiClient): Promise<void> {
  await api.scanFolder(FIXTURES_DIR);
}

export function makeEphemeralMp3(name: string, freq = 311, title = '临时失败曲目 Ephemeral'): string {
  fs.mkdirSync(EXTRA_DIR, { recursive: true });
  const target = `${EXTRA_DIR}/${name}`;
  fs.rmSync(target, { force: true });
  const r = spawnSync('ffmpeg', [
    '-hide_banner', '-loglevel', 'error', '-y',
    '-f', 'lavfi', '-i', `sine=frequency=${freq}:duration=1.5:sample_rate=44100`,
    '-metadata', `title=${title}`, '-metadata', 'artist=E2E Ephemeral',
    '-c:a', 'libmp3lame', '-b:a', '128k', target,
  ]);
  if (r.status !== 0) throw new Error('failed to generate ephemeral mp3: ' + r.stderr?.toString());
  return target;
}

export function readSource(path: string): Buffer {
  return fs.readFileSync(path);
}

export function restoreSource(path: string, bytes: Buffer): void {
  fs.writeFileSync(path, bytes);
}

export function corruptSource(path: string): void {
  // Append junk bytes so the SHA-256 changes while the path still exists.
  fs.appendFileSync(path, Buffer.from('\n# e2e mutated source\n'));
}

export function removeSource(path: string): void {
  fs.rmSync(path, { force: true });
}

export function publishedFilePath(shortHash: string, ext: string): string {
  return `${process.env.E2E_DATA_DIR || new URL('../.e2e/data', import.meta.url).pathname}/published/${shortHash}.${ext}`;
}