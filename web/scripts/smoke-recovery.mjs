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
    await sleep(100);
  }
  throw new Error('timeout waiting: ' + label);
}
try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await sleep(600);
  // add 7 long wavs via API (with CSRF)
  const added = await page.evaluate(
    '(async () => { const s = await (await fetch("/api/auth/session")).json(); const names = ["a","b","c","d","e","f","g"]; const out = []; for (const n of names) { const r = await fetch("/api/library/add-track", {method:"POST", headers:{"Content-Type":"application/json","X-CSRF-Token":s.csrf_token}, body: JSON.stringify({path:"/home/thf/Programme/Web/NetMusic-Player/web/.tmp/src/long_" + n + ".wav"})}); const d = await r.json(); out.push(d.added ? d.track.id : ("dup:" + d.existing_track_id)); } return JSON.stringify(out); })()',
  );
  log('added long tracks:', added);
  const ids = JSON.parse(added).filter((v) => typeof v === 'number');
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(800);
  for (const id of ids) {
    await page.click('[data-testid="track-row"][data-track-id="' + id + '"] [data-testid="track-checkbox"]');
  }
  await sleep(300);
  await page.click('[data-testid="batch-publish"]');
  await page.waitFor('[data-testid="publish-confirm"]');
  await sleep(250);
  await page.click('[data-testid="publish-start"]');
  await page.waitFor('[data-testid="job-overlay"]');
  const jobId = await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-id")');
  log('job started:', jobId, await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-status")'));

  // full page reload while the job is running
  await sleep(250);
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="library-page"]');
  const recovered = await page.exists('[data-testid="job-overlay"]', 4000);
  log('job overlay recovered after reload:', recovered);
  if (recovered) {
    log('recovered job:', await page.evaluate('JSON.stringify({id: document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-id"), status: document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-status"), items: document.querySelectorAll("[data-testid=job-item]").length})'));
    await page.screenshot(SHOTS + '/90-job-recovered.png');
    // cancel it
    const cancelExists = await page.exists('[data-testid="job-cancel"]', 300);
    if (cancelExists) {
      await page.evaluate('document.querySelector("[data-testid=job-cancel]").click()');
      await sleep(200);
      await page.screenshot(SHOTS + '/91-job-cancelling.png');
      await waitFn('["completed","cancelled"].includes(document.querySelector("[data-testid=job-overlay]")?.getAttribute("data-job-status"))', 30000, 'job finished after cancel');
      await sleep(600);
      log('final job status:', await page.evaluate('document.querySelector("[data-testid=job-overlay]").getAttribute("data-job-status")'));
      log('job items:', await page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=job-item]")).map(e => [e.getAttribute("data-track-id"), e.getAttribute("data-status"), e.getAttribute("data-stage")]))'));
      await page.screenshot(SHOTS + '/92-job-cancelled.png');
      log('summary text:', (await page.text('[data-testid="job-summary"]')).replace(/\s+/g, ' '));
      const doneBtn = await page.exists('[data-testid="job-done"]', 300);
      if (doneBtn) await page.click('[data-testid="job-done"]');
      await sleep(1000);
      const after = JSON.parse(await page.evaluate('fetch("/api/tracks").then(r => r.text())'));
      const longTracks = after.tracks.filter((t) => t.source_path.includes('/long_'));
      log('long tracks after job:', longTracks.map((t) => t.id + ':' + t.status).join(' '));
      log('counts after job:', JSON.stringify(after.counts));
    } else {
      log('job already finished before cancel click');
    }
  }
  log('console errors:', JSON.stringify(page.consoleErrors));
  log('http errors:', JSON.stringify(page.httpErrors.map(e => e.status + ' ' + e.url.replace(BASE, ''))));
  log('exceptions:', JSON.stringify(page.exceptions));
} catch (error) {
  console.error('FAILED:', error.message);
  try { await page.screenshot(SHOTS + '/99-failure.png'); } catch { /* ignore */ }
  console.error('http:', JSON.stringify(page.httpErrors), 'console:', JSON.stringify(page.consoleErrors), JSON.stringify(page.exceptions));
  process.exitCode = 1;
} finally {
  await page.close();
}
