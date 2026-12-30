import { launchChromium } from './cdp.mjs';
import { setTimeout as sleep } from 'node:timers/promises';

const BASE = 'http://127.0.0.1:1945';
const SHOTS = '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots';
const page = await launchChromium({ width: 1440, height: 900, colorScheme: 'dark' });
const log = (...args) => console.log(...args);
async function waitFn(expr, timeout = 20000, label = expr) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    const v = await page.evaluate(expr, { awaitPromise: false });
    if (v) return v;
    await sleep(150);
  }
  throw new Error('timeout waiting: ' + label);
}
const q = (sel) => JSON.stringify(sel);

try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await sleep(600);
  await page.screenshot(SHOTS + '/10-login-dark.png');

  // login
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-remember"]');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(1200);
  await page.screenshot(SHOTS + '/11-library-fixed-dark.png');

  const metrics = await page.evaluate(
    'JSON.stringify(Array.from(document.querySelectorAll("[data-testid=track-row]")).slice(0,3).map(r => { const s = r.querySelector(".sleeve"); const b = s.getBoundingClientRect(); const rb = r.getBoundingClientRect(); return {rowH: Math.round(rb.height), sleeveW: Math.round(b.width), sleeveH: Math.round(b.height)}; }))',
  );
  log('row metrics:', metrics);
  const tracks = await page.evaluate('fetch("/api/tracks").then(r => r.json()).then(d => JSON.stringify(d.tracks.map(t => ({id:t.id, title:t.metadata.title, ext:t.source_ext, mode:t.publish_mode, status:t.status, preview:t.preview_available, cover:t.has_cover}))))');
  const parsed = JSON.parse(tracks);
  log('tracks:', parsed.length, parsed.slice(0, 3).map((t) => t.id + ':' + (t.title || '?').slice(0, 16) + ':' + t.ext + ':' + t.mode).join(' | '));

  // Choose 3 unpublished: one mp3 copy, one flac copy, one wav transcode
  const mp3 = parsed.find((t) => t.ext === 'mp3' && t.status === 'unpublished');
  const flac = parsed.find((t) => t.ext === 'flac' && t.status === 'unpublished');
  const wav = parsed.find((t) => t.ext === 'wav' && t.status === 'unpublished');
  const publishIds = [mp3.id, flac.id, wav.id];
  for (const id of publishIds) {
    await page.click('[data-testid="track-row"][data-track-id="' + id + '"] [data-testid="track-checkbox"]');
  }
  await sleep(400);
  await page.screenshot(SHOTS + '/12-library-selected-dark.png');
  log('batch bar:', await page.evaluate('document.querySelector("[data-testid=batch-bar]")?.textContent.slice(0, 80)'));
  await page.click('[data-testid="batch-publish"]');
  await page.waitFor('[data-testid="publish-confirm"]');
  await sleep(500);
  await page.screenshot(SHOTS + '/13-publish-confirm-dark.png');
  log('publish list items:', await page.evaluate('document.querySelectorAll("[data-testid=publish-confirm-item]").length'), 'modes:', await page.evaluate('Array.from(document.querySelectorAll("[data-testid=publish-confirm-item]")).map(e => e.getAttribute("data-mode")).join(",")'));
  await page.click('[data-testid="publish-start"]');
  await page.waitFor('[data-testid="job-overlay"]');
  await sleep(350);
  await page.screenshot(SHOTS + '/14-job-running-dark.png');
  const jobId = await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-id")');
  log('job id:', jobId, 'status:', await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-status")'));
  await waitFn('document.querySelector("[data-testid=job-overlay]")?.getAttribute("data-job-status") === "completed"', 60000, 'job complete');
  await sleep(700);
  await page.screenshot(SHOTS + '/15-job-complete-dark.png');
  log('job items:', await page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=job-item]")).map(e => [e.getAttribute("data-track-id"), e.getAttribute("data-status"), e.getAttribute("data-stage")]))'));
  await page.click('[data-testid="job-done"]');
  await sleep(1200);
  log('counts after publish:', await page.evaluate('Array.from(document.querySelectorAll("[data-testid=count]")).map(e => e.getAttribute("data-count") + "=" + e.querySelector(".counter__num").textContent).join(" ")'));
  await page.screenshot(SHOTS + '/16-library-after-publish-dark.png');
  log('console errors:', JSON.stringify(page.consoleErrors));
  log('http errors:', JSON.stringify(page.httpErrors));
  log('failed:', JSON.stringify(page.failedRequests));
  log('exceptions:', JSON.stringify(page.exceptions));
} catch (error) {
  console.error('SMOKE FAILED:', error.message);
  try { await page.screenshot(SHOTS + '/99-failure.png'); } catch { /* ignore */ }
  console.error('console errors:', JSON.stringify(page.consoleErrors.slice(-12)));
  console.error('http errors:', JSON.stringify(page.httpErrors.slice(-12)));
  console.error('exceptions:', JSON.stringify(page.exceptions.slice(-6)));
  process.exitCode = 1;
} finally {
  await page.close();
}
