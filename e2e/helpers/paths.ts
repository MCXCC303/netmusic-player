import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const E2E_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
export const ROOT = path.dirname(E2E_DIR);
export const RUNTIME_DIR = path.join(E2E_DIR, '.e2e');
export const CONFIG_DIR = path.join(RUNTIME_DIR, 'config');
export const DATA_DIR = path.join(RUNTIME_DIR, 'data');
export const FIXTURES_DIR = path.join(RUNTIME_DIR, 'fixtures');
export const EXTRA_DIR = path.join(RUNTIME_DIR, 'extra');
export const SCREENSHOTS_DIR = path.join(E2E_DIR, 'screenshots');
export const EXTRA_SHOTS_DIR = path.join(SCREENSHOTS_DIR, 'extra');
export const PYTHON = path.join(ROOT, '.venv', 'bin', 'python');
export const PORT = Number(process.env.E2E_PORT || 1931);
export const BASE_URL = process.env.E2E_BASE_URL || `http://127.0.0.1:${PORT}`;

export const ADMIN_PASSWORD = 'pressroom-e2e-pass-2026';

export const DEFAULT_PUBLISHED_TEMPLATE_TS = [
  '<text>',
  '今日歌单：',
  '</text>',
  '<tracks>',
  '{title} - {artists}',
  '时长：{duration}（{duration_seconds} 秒）',
  '链接：{url}',
  '</tracks>',
  '',
].join('\n');

export const DEFAULT_WITHDRAWN_TEMPLATE_TS = [
  '<text>',
  '最近这些歌已经过期了：',
  '</text>',
  '<tracks>',
  '{title} - {artists}',
  '时长：{duration}（{duration_seconds} 秒）',
  '链接：{url}',
  '</tracks>',
  '',
].join('\n');

export const FIX = {
  taggedMp3: path.join(FIXTURES_DIR, 'tagged_tone.mp3'),
  taggedFlac: path.join(FIXTURES_DIR, 'tagged_tone.flac'),
  untaggedWav: path.join(FIXTURES_DIR, 'untagged_tone.wav'),
  longFlac: path.join(FIXTURES_DIR, 'long_tone.flac'),
  longMp3: path.join(FIXTURES_DIR, 'long_tone.mp3'),
  toneCopy: path.join(FIXTURES_DIR, 'tone_copy.mp3'),
  corruptMp3: path.join(FIXTURES_DIR, 'corrupt.mp3'),
  unsupportedAiff: path.join(FIXTURES_DIR, 'unsupported_tone.aiff'),
  coverPng: path.join(FIXTURES_DIR, 'cover.png'),
  singleSong: path.join(EXTRA_DIR, 'single_song.mp3'),
  failA: path.join(EXTRA_DIR, 'fail_a.mp3'),
  failB: path.join(EXTRA_DIR, 'fail_b.mp3'),
};

export const EXPECTED = {
  taggedMp3Title: '午夜压片机 Midnight Pressing Test',
  taggedFlacTitle: 'Lossless 无损测试曲',
  singleSongTitle: '单曲添加 Single Add',
  failATitle: '失败曲目 A Will Fail',
  failBTitle: '失败曲目 B Will Fail',
};