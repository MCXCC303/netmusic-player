import { launchChromium } from './cdp.mjs';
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
const toasts = () => page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=toast]")).map(e => e.getAttribute("data-toast-type") + ":" + e.querySelector(".toast__message").textContent))');
const rect = (sel) => page.evaluate('(function(){var el=document.querySelector(' + JSON.stringify(sel) + '); if(!el) return null; var r=el.getBoundingClientRect(); return JSON.stringify({x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height),bottom:Math.round(r.bottom),right:Math.round(r.right),vh:window.innerHeight,vw:window.innerWidth});})()');
async function scrollToRow(id) {
  await page.evaluate('(function(){var el=document.querySelector("[data-testid=track-row][data-track-id=\\"' + id + '\\"]"); if (el) el.scrollIntoView({block:"center"});})()', { awaitPromise: false });
  await sleep(450);
}
async function rowAction(id, action) {
  await scrollToRow(id);
  await page.click('[data-testid="track-row"][data-track-id="' + id + '"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-action-' + action + '"]');
  await sleep(200);
  await page.click('[data-testid="row-action-' + action + '"]');
}

try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(900);

  // --- row menu on visible row
  await scrollToRow(1);
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-menu"]');
  await sleep(300);
  log('row-menu rect (visible row):', await rect('[data-testid="row-menu"]'));
  await page.screenshot(SHOTS + '/60-row-menu-visible.png');
  await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await sleep(300);
  log('menu closed by Esc:', !(await page.exists('[data-testid="row-menu"]', 100)));

  // --- copy URL
  const pubUrl = (await page.evaluate('fetch("/api/tracks").then(r => r.json()).then(d => { var t = d.tracks.find(x => x.id === 1); return t.public_url; })'));
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="copy-url"]');
  await sleep(700);
  log('after copy-url toasts:', await toasts());
  let clip = '';
  try { clip = await page.evaluate('navigator.clipboard.readText()'); } catch (e) { clip = 'READ_ERR:' + e.message; }
  log('clipboard equals public_url:', clip === pubUrl, JSON.stringify(clip));

  // --- restore -> withdraw -> delete archive on id 12
  await rowAction(12, 'restore');
  await page.waitFor('[data-testid="confirm-dialog"]');
  await page.click('[data-testid="confirm-ok"]');
  await waitFn('document.querySelector("[data-testid=track-row][data-track-id=\\"12\\"]")?.getAttribute("data-status") === "published"', 10000, 'restored');
  await sleep(500);
  log('restored toast:', await toasts());

  await rowAction(12, 'withdraw');
  await page.waitFor('[data-testid="confirm-dialog"]');
  await page.click('[data-testid="confirm-ok"]');
  await waitFn('document.querySelector("[data-testid=track-row][data-track-id=\\"12\\"]")?.getAttribute("data-status") === "withdrawn"', 10000, 'withdrawn again');
  await sleep(500);

  await rowAction(12, 'delete-archive');
  await page.waitFor('[data-testid="confirm-dialog"]');
  await sleep(300);
  await page.screenshot(SHOTS + '/61-confirm-delete-archive.png');
  await page.click('[data-testid="confirm-ok"]');
  await waitFn('document.querySelector("[data-testid=track-row][data-track-id=\\"12\\"]")?.getAttribute("data-status") === "unpublished"', 10000, 'archive deleted -> unpublished');
  await sleep(500);
  log('archive deleted toast:', await toasts());

  // --- delete entry id 17
  await rowAction(17, 'delete');
  await page.waitFor('[data-testid="confirm-dialog"]');
  await sleep(300);
  await page.screenshot(SHOTS + '/62-confirm-delete.png');
  log('delete confirm body:', (await page.text('[data-testid="confirm-body"]')));
  await page.click('[data-testid="confirm-ok"]');
  await waitFn('!document.querySelector("[data-testid=track-row][data-track-id=\\"17\\"]")', 10000, 'row 17 deleted');
  await sleep(700);
  log('deleted toast:', await toasts());
  log('counts:', await page.evaluate('Array.from(document.querySelectorAll("[data-testid=count]")).map(e => e.getAttribute("data-count") + "=" + e.querySelector(".counter__num").textContent).join(" ")'));

  // --- print copy test (id 1 published + id 2 unpublished)
  await scrollToRow(1);
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-checkbox"]');
  await page.click('[data-testid="track-row"][data-track-id="2"] [data-testid="track-checkbox"]');
  await sleep(250);
  await page.click('[data-testid="batch-print"]');
  await page.waitFor('[data-testid="print-page"]');
  await page.waitFor('[data-testid="print-item"]');
  await sleep(500);
  await page.click('[data-testid="print-start"]');
  await waitFn('Boolean(document.querySelector("[data-testid=print-sheet]"))', 40000, 'print sheet 2');
  await sleep(800);
  const exactText = await page.evaluate('document.querySelector("[data-testid=print-text]").textContent');
  await page.click('[data-testid="print-copy"]');
  await sleep(800);
  let clip2 = '';
  try { clip2 = await page.evaluate('navigator.clipboard.readText()'); } catch (e) { clip2 = 'READ_ERR:' + e.message; }
  log('print copy exact match:', clip2 === exactText, 'toasts:', await toasts());

  // --- mobile
  await page.setViewport(390, 844, { mobile: true });
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="library-page"]');
  await waitFn('document.querySelectorAll("[data-testid=track-row]").length > 3', 8000, 'mobile rows');
  await sleep(900);
  log('mobile library overflow:', await page.evaluate('JSON.stringify({sw: document.documentElement.scrollWidth, iw: window.innerWidth, bodySW: document.body.scrollWidth})'));
  await page.screenshot(SHOTS + '/63-mobile-library.png');
  await page.evaluate('window.scrollTo(0, 0)');
  await sleep(300);
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-checkbox"]');
  await page.click('[data-testid="track-row"][data-track-id="2"] [data-testid="track-checkbox"]');
  await sleep(500);
  log('mobile batch-bar rect:', await rect('[data-testid="batch-bar"]'));
  log('mobile deck rect:', await rect('[data-testid="player"]'));
  await page.screenshot(SHOTS + '/64-mobile-batch-bar.png');
  await page.click('[data-testid="batch-clear"]');
  await sleep(300);
  await page.evaluate('window.scrollTo(0, 0)');
  await sleep(200);
  await page.screenshot(SHOTS + '/65-mobile-library-top.png');

  // mobile row menu
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-menu"]');
  await sleep(300);
  log('mobile row-menu rect:', await rect('[data-testid="row-menu"]'));
  await page.screenshot(SHOTS + '/66-mobile-row-menu.png');
  await page.evaluate('document.body.click()');
  await sleep(300);

  // mobile settings
  await page.click('[data-testid="nav-settings"]');
  await page.waitFor('[data-testid="settings-page"]');
  await sleep(800);
  log('mobile settings overflow:', await page.evaluate('JSON.stringify({sw: document.documentElement.scrollWidth, iw: window.innerWidth})'));
  await page.screenshot(SHOTS + '/67-mobile-settings.png');
  log('mobile save-dock rect:', await rect('.save-dock'));

  // mobile print (need selection): go library, select one published, print
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(600);
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-checkbox"]');
  await sleep(250);
  await page.click('[data-testid="batch-print"]');
  await page.waitFor('[data-testid="print-page"]');
  await page.waitFor('[data-testid="print-item"]');
  await sleep(500);
  await page.click('[data-testid="print-start"]');
  await waitFn('Boolean(document.querySelector("[data-testid=print-sheet]"))', 20000, 'mobile print sheet');
  await sleep(700);
  log('mobile print overflow:', await page.evaluate('JSON.stringify({sw: document.documentElement.scrollWidth, iw: window.innerWidth})'));
  await page.evaluate('window.scrollTo(0, 0)');
  await sleep(300);
  await page.screenshot(SHOTS + '/68-mobile-print.png');

  // mobile playing deck
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(600);
  await page.evaluate('document.querySelector("[data-testid=track-row][data-track-id=\\"1\\"]").scrollIntoView({block:"center"})');
  await sleep(400);
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-play"]');
  await sleep(1500);
  await page.screenshot(SHOTS + '/69-mobile-playing.png');
  log('mobile player:', await page.evaluate('JSON.stringify({title: document.querySelector("[data-testid=player-title]").textContent, deck: document.querySelector("[data-testid=player]").getBoundingClientRect().height})'));

  // logout -> mobile login
  await page.click('[data-testid="nav-settings"]');
  await page.waitFor('[data-testid="logout-button"]');
  await sleep(500);
  await page.evaluate('document.querySelector("[data-testid=logout-button]").scrollIntoView({block:"center"})');
  await sleep(300);
  await page.click('[data-testid="logout-button"]');
  await page.waitFor('[data-testid="login-password"]');
  await sleep(700);
  await page.evaluate('window.scrollTo(0, 0)');
  await sleep(300);
  log('mobile login overflow:', await page.evaluate('JSON.stringify({sw: document.documentElement.scrollWidth, iw: window.innerWidth})'));
  await page.screenshot(SHOTS + '/70-mobile-login.png');
  page.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: false }).catch(() => undefined);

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
