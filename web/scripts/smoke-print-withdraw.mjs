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
async function apiGet(path) {
  return JSON.parse(await page.evaluate('fetch(' + JSON.stringify(path) + ', {credentials:"same-origin"}).then(r => r.text())'));
}

try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(900);

  // --- Row menu + withdraw confirm (if still published)
  const row12Status = await page.evaluate('document.querySelector("[data-testid=track-row][data-track-id=\\"12\\"]").getAttribute("data-status")');
  await page.click('[data-testid="track-row"][data-track-id="12"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-menu"]');
  await sleep(300);
  await page.screenshot(SHOTS + '/20-row-menu-dark.png');
  if (row12Status === 'published') {
    await page.click('[data-testid="row-action-withdraw"]');
    await page.waitFor('[data-testid="confirm-dialog"]');
    await sleep(350);
    await page.screenshot(SHOTS + '/21-confirm-withdraw.png');
    log('confirm title:', await page.text('[data-testid="confirm-title"]'));
    await page.click('[data-testid="confirm-ok"]');
    await waitFn('document.querySelector("[data-testid=track-row][data-track-id=\\"12\\"]")?.getAttribute("data-status") === "withdrawn"', 10000, 'row 12 withdrawn');
    await sleep(500);
  } else {
    await page.evaluate('document.body.click()');
    await sleep(200);
    log('row 12 already withdrawn; skipped withdraw');
  }
  log('after withdraw toasts:', await toasts());
  log('counts:', await page.evaluate('Array.from(document.querySelectorAll("[data-testid=count]")).map(e => e.getAttribute("data-count") + "=" + e.querySelector(".counter__num").textContent).join(" ")'));

  // --- Add track modal
  await page.click('[data-testid="add-track-button"]');
  await page.waitFor('[data-testid="add-track-modal"]');
  await sleep(300);
  await page.screenshot(SHOTS + '/22-add-track-modal.png');
  await page.setValue('[data-testid="add-track-path-input"]', '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/src/smoke_tone.mp3');
  await page.click('[data-testid="add-track-submit"]');
  await waitFn('!document.querySelector("[data-testid=add-track-modal]")', 10000, 'add modal closed');
  await sleep(900);
  log('after add toasts:', await toasts());
  const data = await apiGet('/api/tracks');
  log('counts from api:', JSON.stringify(data.counts));
  const added = data.tracks.find((t) => t.source_path.endsWith('smoke_tone.mp3'));
  if (!added) throw new Error('added track not found: ' + JSON.stringify(await toasts()));
  log('added track:', added && { id: added.id, title: added.metadata.title, status: added.status, mode: added.publish_mode });

  // publish added track via row menu
  await page.click('[data-testid="track-row"][data-track-id="' + added.id + '"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-action-publish"]');
  await page.click('[data-testid="row-action-publish"]');
  await page.waitFor('[data-testid="publish-confirm"]');
  await sleep(250);
  await page.click('[data-testid="publish-start"]');
  await page.waitFor('[data-testid="job-overlay"]');
  await waitFn('document.querySelector("[data-testid=job-overlay]")?.getAttribute("data-job-status") === "completed"', 60000, 'added track publish complete');
  await sleep(300);
  await page.click('[data-testid="job-done"]');
  await sleep(900);

  // --- invalidate source & check sources
  appendFileSync('/home/thf/Programme/Web/NetMusic-Player/web/.tmp/src/smoke_tone.mp3', 'corrupted-extra-bytes');
  await page.click('[data-testid="check-sources-button"]');
  await waitFn('document.querySelector("[data-testid=track-row][data-track-id=\\"' + added.id + '\\"]")?.getAttribute("data-source-invalid") === "true"', 15000, 'invalidated row');
  await sleep(500);
  log('after check toasts:', await toasts());
  await page.screenshot(SHOTS + '/23-library-invalid.png');

  // --- Print selection: published id 1, withdrawn id 12, unpublished id 2
  for (const id of [1, 12, 2]) {
    await page.click('[data-testid="track-row"][data-track-id="' + id + '"] [data-testid="track-checkbox"]');
  }
  await sleep(300);
  await page.click('[data-testid="batch-print"]');
  await page.waitFor('[data-testid="print-page"]');
  await page.waitFor('[data-testid="print-item"]');
  await sleep(800);
  await page.screenshot(SHOTS + '/24-print-select.png');
  log('print items:', await page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=print-item]")).map(e => [e.getAttribute("data-track-id"), e.getAttribute("data-kind")]))'));
  log('print-start label:', await page.text('[data-testid="print-start"]'));

  // --- start print flow (publishes id 2, then renders)
  await page.click('[data-testid="print-start"]');
  await waitFn('Boolean(document.querySelector("[data-testid=print-sheet]"))', 60000, 'print sheet');
  await sleep(900);
  await page.screenshot(SHOTS + '/25-print-sheet.png');
  await page.screenshot(SHOTS + '/25b-print-sheet-full.png', { fullPage: true });
  const printText = await page.text('[data-testid="print-text"]');
  log('print text:\\n' + printText);
  log('print snapshot label:', await page.text('.sheet-bar__stamp-label'));
  await page.click('[data-testid="print-copy"]');
  await sleep(700);
  log('after copy toasts:', await toasts());

  // stale hint check
  await page.evaluate('document.querySelector("[data-testid=print-item][data-track-id=\\"1\\"] [data-testid=print-include-checkbox]").click()');
  await sleep(400);
  await page.screenshot(SHOTS + '/26-print-stale.png');
  log('stale notice:', await page.evaluate('Boolean(document.querySelector(".print-col--sheet .notice--info"))'));
  await page.evaluate('document.querySelector("[data-testid=print-item][data-track-id=\\"1\\"] [data-testid=print-include-checkbox]").click()');
  await sleep(300);

  // regenerate
  await page.click('[data-testid="print-regenerate"]');
  await sleep(1500);
  await waitFn('document.querySelector("[data-testid=print-sheet]") && !document.querySelector(".paper.is-busy")', 20000, 'regenerated');
  log('regenerated snapshot:', await page.text('.sheet-bar__stamp-label'));

  // clear
  await page.click('[data-testid="print-clear"]');
  await page.waitFor('[data-testid="print-empty"]');
  await sleep(500);
  await page.screenshot(SHOTS + '/27-print-empty.png');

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
