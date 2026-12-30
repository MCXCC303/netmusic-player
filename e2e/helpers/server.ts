import { spawn, type ChildProcess } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { DEFAULT_PUBLISHED_TEMPLATE_TS, DEFAULT_WITHDRAWN_TEMPLATE_TS, ROOT, PYTHON } from './paths';

function tomlMultiline(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/"""/g, '\\"\\"\\"');
}

export function configToml(port: number, dataDirRel = '../data', ui: { language?: string; theme?: string } = {}): string {
  const publishedTemplate = tomlMultiline(DEFAULT_PUBLISHED_TEMPLATE_TS);
  const withdrawnTemplate = tomlMultiline(DEFAULT_WITHDRAWN_TEMPLATE_TS);
  return `[storage]
data_dir = "${dataDirRel}"

[server]
listen_host = "127.0.0.1"
listen_port = ${port}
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
language = "${ui.language ?? 'zh-CN'}"
theme = "${ui.theme ?? 'light'}"
`;
}

export type IsolatedServer = {
  url: string;
  port: number;
  runtimeDir: string;
  configDir: string;
  dataDir: string;
  stop: () => Promise<void>;
};

export async function startIsolatedServer(opts: {
  port: number;
  runtimeDir: string;
  language?: string;
  theme?: string;
  sourceCheckInterval?: number;
}): Promise<IsolatedServer> {
  const { port, runtimeDir } = opts;
  const configDir = path.join(runtimeDir, 'config');
  const dataDir = path.join(runtimeDir, 'data');
  fs.rmSync(runtimeDir, { recursive: true, force: true });
  fs.mkdirSync(configDir, { recursive: true });
  fs.mkdirSync(dataDir, { recursive: true });
  let toml = configToml(port, '../data', { language: opts.language, theme: opts.theme });
  if (opts.sourceCheckInterval) {
    toml = toml.replace('interval_seconds = 300', `interval_seconds = ${opts.sourceCheckInterval}`);
  }
  fs.writeFileSync(path.join(configDir, 'config.toml'), toml, 'utf8');
  const logPath = path.join(runtimeDir, 'server.log');
  const logFd = fs.openSync(logPath, 'w');
  const child: ChildProcess = spawn(
    PYTHON,
    ['-m', 'netmusic_player', 'serve', '--config-dir', configDir],
    {
      cwd: ROOT,
      env: { ...process.env, PYTHONPATH: ROOT },
      stdio: ['ignore', logFd, logFd],
    },
  );
  const url = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 60_000;
  let ready = false;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      const log = fs.readFileSync(logPath, 'utf8').slice(-4000);
      fs.closeSync(logFd);
      throw new Error(`isolated server exited early (code ${child.exitCode}):\n${log}`);
    }
    try {
      const res = await fetch(`${url}/api/health`);
      if (res.ok) {
        ready = true;
        break;
      }
    } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  if (!ready) {
    child.kill('SIGKILL');
    const log = fs.readFileSync(logPath, 'utf8').slice(-4000);
    fs.closeSync(logFd);
    throw new Error(`isolated server did not become ready on ${url}:\n${log}`);
  }
  const stop = async () => {
    if (child.exitCode === null) {
      child.kill('SIGTERM');
      const until = Date.now() + 5000;
      while (child.exitCode === null && Date.now() < until) {
        await new Promise((r) => setTimeout(r, 100));
      }
      if (child.exitCode === null) child.kill('SIGKILL');
    }
    try {
      fs.closeSync(logFd);
    } catch {}
  };
  return { url, port, runtimeDir, configDir, dataDir, stop };
}
