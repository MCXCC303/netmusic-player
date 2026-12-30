import { launchChromium } from './cdp.mjs';
import { appendFileSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';

const BASE = 'http://127.0.0.1:1945';
const SHOTS = '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots';
const page = await launchChromium({ width: 1440, height: 900, colorScheme: 'dark' });
const log = (...args) => console.log(...args);
async function waitFn(expr, timeout = 30000, label = expr) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    const v = await page.evaluate(expr, { awaitPromise: false });
    if (v) return v;
    await sleep(150);
  }
  throw new Error('timeout waiting: ' + label);
}
async function toasts() {
  return page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=toast]")).map(e => e.getAttribute("data-toast-type") + ":" + e.querySelector(".toast__message").textContent))');
}
async function addTrack(path) {
  await page.click('[data-testid="add-track-button"]');
  await page.waitFor('[data-testid="add-track-modal"]');
  await sleep(200);
  await page.setValue('[data-testid="add-track-path-input"]', path);
  await page.click('[data-testid="add-track-submit"]');
  await waitFn('!document.querySelector("[data-testid=add-track-modal]")', 10000, 'add modal closed');
  await sleep(700);
  const data = JSON.parse(await page.evaluate('fetch("/api/tracks").then(r => r.text())'));
  return data.tracks.find((t) => t.source_path === path);
}

try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(900);
  log('ui language/theme:', await page.evaluate('document.documentElement.lang + "/" + document.documentElement.dataset.theme'));

  // --- print failure flow: corrupt source before printing
  const failPath = '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/src/smoke_fail.wav';
  const failTrack = await addTrack(failPath);
  log('fail track added:', failTrack && failTrack.id, failTrack && failTrack.status);
  appendFileSync(failPath, 'corrupt');
  // select fail track + published id 1
  await page.click('[data-testid="track-row"][data-track-id="' + failTrack.id + '"] [data-testid="track-checkbox"]');
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-checkbox"]');
  await sleep(300);
  await page.click('[data-testid="batch-print"]');
  await page.waitFor('[data-testid="print-page"]');
  await page.waitFor('[data-testid="print-item"]');
  await sleep(600);
  await page.screenshot(SHOTS + '/50-print-fail-select.png');
  await page.click('[data-testid="print-start"]');
  await page.waitFor('[data-testid="print-failed-panel"]', 20000);
  await sleep(600);
  await page.screenshot(SHOTS + '/51-print-failed-panel.png');
  log('failed panel:', (await page.text('[data-testid="print-failed-panel"]')).replace(/\s+/g, ' ').slice(0, 200));
  await page.click('[data-testid="print-remove-failed"]');
  await page.waitFor('[data-testid="print-sheet"]', 15000);
  await sleep(700);
  const sheetText = await page.text('[data-testid="print-text"]');
  log('sheet after removing failed:', JSON.stringify(sheetText));
  await page.screenshot(SHOTS + '/52-print-after-remove-failed.png');

  // --- retry form flow via library publish
  const retryPath = '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/src/smoke_retry.wav';
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(700);
  const retryTrack = await addTrack(retryPath);
  log('retry track added:', retryTrack && retryTrack.id, retryTrack && retryTrack.status);
  appendFileSync(retryPath, 'corrupt');
  await page.click('[data-testid="track-row"][data-track-id="' + retryTrack.id + '"] [data-testid="track-checkbox"]');
  await sleep(300);
  await page.click('[data-testid="batch-publish"]');
  await page.waitFor('[data-testid="publish-confirm"]');
  await sleep(300);
  await page.screenshot(SHOTS + '/53-publish-confirm-warn.png');
  log('publish confirm warnings:', await page.evaluate('document.querySelectorAll("[data-testid=publish-confirm] .badge--invalid").length'));
  await page.click('[data-testid="publish-start"]');
  await page.waitFor('[data-testid="job-overlay"]');
  await waitFn('document.querySelector("[data-testid=job-overlay]")?.getAttribute("data-job-status") === "completed"', 30000, 'failed job complete');
  await sleep(700);
  await page.screenshot(SHOTS + '/54-job-failed.png');
  log('job items failed:', await page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=job-item]")).map(e => [e.getAttribute("data-status"), e.getAttribute("data-stage")]))'));
  await page.click('[data-testid="job-retry-open"]');
  await page.waitFor('[data-testid="retry-form"]');
  await sleep(500);
  await page.screenshot(SHOTS + '/55-retry-form.png');
  log('retry defaults:', await page.evaluate('JSON.stringify({format: document.querySelector("[data-testid=retry-format]").value, bitrate: document.querySelector("[data-testid=retry-bitrate]").value, rate: document.querySelector("[data-testid=retry-sample-rate]").value, bits: document.querySelector("[data-testid=retry-bits]").value})'));
  const oldJobId = await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-id")');
  await page.setValue('[data-testid="retry-format"]', 'mp3');
  await page.setValue('[data-testid="retry-bitrate"]', '192');
  await page.click('[data-testid="retry-submit"]');
  await waitFn('document.querySelector("[data-testid=job-overlay]")?.getAttribute("data-job-id") !== ' + JSON.stringify(oldJobId), 12000, 'new retry job id');
  const newJobId = await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-id")');
  log('retry job id:', newJobId, 'status:', await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-status")'));
  await waitFn('document.querySelector("[data-testid=job-overlay]")?.getAttribute("data-job-status") === "completed"', 30000, 'retry job complete');
  await sleep(700);
  await page.screenshot(SHOTS + '/56-retry-result.png');
  log('retry recipe line:', await page.text('.job__recipe'));
  log('retry toasts:', await toasts());
  await page.click('[data-testid="job-done"]');
  await sleep(700);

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
