#!/usr/bin/env node
// Resets e2e/.e2e, writes an isolated config, generates fixtures and (if
// needed) builds the frontend. Playwright's webServer command runs this and
// then execs the real backend on port 1931.
import { execFileSync, execSync, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const E2E_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ROOT = path.resolve(E2E_DIR, '..');
const RUNTIME = path.join(E2E_DIR, '.e2e');
const CONFIG_DIR = path.join(RUNTIME, 'config');
const DATA_DIR = path.join(RUNTIME, 'data');
const FIXTURES_DIR = path.join(RUNTIME, 'fixtures');
const PORT = Number(process.env.E2E_PORT || 1931);
const PYTHON = path.join(ROOT, '.venv', 'bin', 'python');
const WITH_LONG = process.env.E2E_WITH_LONG === '1';

function log(msg) {
  process.stdout.write(`[prepare-app] ${msg}\n`);
}

function killStaleServer() {
  let out = '';
  try {
    out = execSync('ss -ltnpH', { encoding: 'utf8' });
  } catch {
    return;
  }
  for (const line of out.split('\n')) {
    if (!line.includes(`:${PORT} `)) continue;
    const m = line.match(/pid=(\d+)/);
    if (!m) continue;
    const pid = Number(m[1]);
    let cmdline = '';
    try {
      cmdline = fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').replaceAll('\0', ' ');
    } catch {
      continue;
    }
    if (!cmdline.includes('netmusic_player')) {
      throw new Error(`port ${PORT} is held by another process (pid ${pid}): ${cmdline}`);
    }
    log(`killing stale e2e server pid ${pid}`);
    try {
      process.kill(pid, 'SIGTERM');
    } catch {}
    const deadline = Date.now() + 4000;
    while (Date.now() < deadline) {
      try {
        process.kill(pid, 0);
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 100);
      } catch {
        break;
      }
    }
    try {
      process.kill(pid, 'SIGKILL');
    } catch {}
  }
}

function writeConfig() {
  const publishedTemplate = [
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
  const withdrawnTemplate = [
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
  const toml = `[storage]
data_dir = "../data"

[server]
listen_host = "127.0.0.1"
listen_port = ${PORT}
public_ip = "127.0.0.1"

[retention]
days = 30

[source_check]
interval_seconds = 300

[transcode]
format = "flac"
mp3_bitrate_kbps = 320
flac_sample_rate_hz = 44100
flac_bits_per_sample = 16

[print]
published_template = """${publishedTemplate}"""
withdrawn_template = """${withdrawnTemplate}"""

[ui]
language = "zh-CN"
theme = "light"
`;
  fs.writeFileSync(path.join(CONFIG_DIR, 'config.toml'), toml, 'utf8');
}

function ensureFrontendBuilt() {
  const index = path.join(ROOT, 'netmusic_player', 'static', 'admin', 'index.html');
  if (fs.existsSync(index) && process.env.E2E_REBUILD !== '1') {
    log('using existing built frontend');
    return;
  }
  log('building frontend (npm --prefix web run build)');
  const r = spawnSync('npm', ['--prefix', path.join(ROOT, 'web'), 'run', 'build'], {
    cwd: ROOT,
    stdio: 'inherit',
    env: {
      ...process.env,
      NPM_CONFIG_CACHE: path.join(ROOT, '.npm-cache'),
      NPM_CONFIG_LOGS_DIR: path.join(ROOT, '.npm-cache', '_logs'),
    },
  });
  if (r.status !== 0) throw new Error('frontend build failed');
  if (!fs.existsSync(index)) throw new Error(`frontend build did not produce ${index}`);
}

function main() {
  killStaleServer();
  fs.rmSync(RUNTIME, { recursive: true, force: true });
  fs.mkdirSync(CONFIG_DIR, { recursive: true });
  fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.mkdirSync(FIXTURES_DIR, { recursive: true });
  fs.mkdirSync(path.join(E2E_DIR, 'screenshots'), { recursive: true });
  writeConfig();
  log(`generating fixtures in ${FIXTURES_DIR}`);
  execFileSync(PYTHON, [path.join(E2E_DIR, 'scripts', 'make_fixtures.py'), FIXTURES_DIR, '--extra', path.join(RUNTIME, 'extra'), ...(WITH_LONG ? ['--with-long'] : [])], {
    cwd: ROOT,
    stdio: ['ignore', 'ignore', 'inherit'],
    env: { ...process.env, PYTHONPATH: ROOT },
  });
  ensureFrontendBuilt();
  log(`ready: config=${CONFIG_DIR} data=${DATA_DIR} port=${PORT}`);
}

main();