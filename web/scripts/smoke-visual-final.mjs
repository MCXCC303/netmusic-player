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
const rect = (sel) => page.evaluate('(function(){var el=document.querySelector(' + JSON.stringify(sel) + '); if(!el) return null; var r=el.getBoundingClientRect(); var cs=getComputedStyle(el); return JSON.stringify({x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height),pos:cs.position,bottom:Math.round(r.bottom),vh:window.innerHeight,vw:window.innerWidth});})()');

try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(1000);

  // select two rows, verify batch bar is in viewport
  await page.click('[data-testid="track-row"][data-track-id="3"] [data-testid="track-checkbox"]');
  await page.click('[data-testid="track-row"][data-track-id="4"] [data-testid="track-checkbox"]');
  await sleep(600);
  log('batch-bar rect (desktop):', await rect('[data-testid="batch-bar"]'));
  log('deck rect:', await rect('[data-testid="player"]'));
  await page.screenshot(SHOTS + '/30-batch-bar-desktop-dark.png');

  // row menu rect check
  await page.click('[data-testid="track-row"][data-track-id="3"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-menu"]');
  await sleep(300);
  log('row-menu rect:', await rect('[data-testid="row-menu"]'));
  await page.screenshot(SHOTS + '/31-row-menu-dark.png');
  await page.evaluate('document.body.click()');
  await sleep(250);

  // light theme + batch bar + detail modal
  await page.click('[data-testid="theme-toggle"]');
  await sleep(700);
  await page.screenshot(SHOTS + '/32-batch-bar-light.png');
  await page.click('[data-testid="track-row"][data-track-id="14"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-action-details"]');
  await page.click('[data-testid="row-action-details"]');
  await page.waitFor('[data-testid="detail-modal"]');
  await sleep(500);
  await page.screenshot(SHOTS + '/33-detail-modal-light.png');
  await page.click('[data-testid="detail-close"]');
  await sleep(300);

  // settings page
  await page.click('[data-testid="nav-settings"]');
  await page.waitFor('[data-testid="settings-page"]');
  await sleep(900);
  await page.screenshot(SHOTS + '/34-settings-dark.png');
  await page.screenshot(SHOTS + '/34b-settings-dark-full.png', { fullPage: true });
  log('save-dock rect:', await rect('.save-dock'));
  log('restart banner present:', await page.exists('[data-testid="restart-banner"]', 100));

  // change port -> restart banner pending, then discard
  await page.setValue('[name="server.listen_port"]', '1955');
  await sleep(500);
  log('restart banner after port edit:', await page.exists('[data-testid="restart-banner"]', 400), await page.evaluate('document.querySelector("[data-testid=restart-banner]")?.getAttribute("data-state")'));
  await page.screenshot(SHOTS + '/35-settings-restart-banner.png');
  await page.click('[data-testid="settings-discard"]');
  await sleep(400);
  log('restart banner after discard:', await page.exists('[data-testid="restart-banner"]', 200));

  // template chip insert + live preview + save
  await page.evaluate('document.querySelector("[data-testid=template-editor]").focus()');
  await page.setValue('[data-testid="template-editor"]', '{title} - {artists}\n状态：{status}\n专辑：{album}\n时长：{duration}（{duration_seconds} 秒）\n链接：{url}\n');
  await sleep(300);
  await page.click('[data-placeholder="hash"]');
  await sleep(400);
  log('template after chip:', JSON.stringify(await page.evaluate('document.querySelector("[data-testid=template-editor]").value')));
  log('preview:', JSON.stringify(await page.text('[data-testid="template-preview"]')));
  await page.screenshot(SHOTS + '/36-settings-template-edit.png');
  await page.click('[data-testid="settings-save"]');
  await sleep(900);
  log('after save toasts:', await page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=toast]")).map(e => e.getAttribute("data-toast-type") + ":" + e.querySelector(".toast__message").textContent))'));
  const settingsNow = JSON.parse(await page.evaluate('fetch("/api/settings").then(r => r.text())'));
  log('server template:', JSON.stringify(settingsNow.config.print.template));
  log('dirty after save (save disabled):', await page.evaluate('document.querySelector("[data-testid=settings-save]").disabled'));
  await page.click('[data-testid="template-reset"]');
  await sleep(300);
  await page.click('[data-testid="settings-save"]');
  await sleep(700);

  // language toggle to EN -> theme light
  await page.click('[data-testid="language-en"]');
  await sleep(800);
  await page.click('[data-testid="theme-light"]');
  await sleep(900);
  await page.screenshot(SHOTS + '/37-settings-light-en.png');
  log('html lang/theme:', await page.evaluate('document.documentElement.lang + "/" + document.documentElement.dataset.theme + "/" + document.documentElement.dataset.themePref'));
  log('save dock status:', await page.evaluate('document.querySelector(".save-dock__status")?.textContent'));
  const uiCfg = JSON.parse(await page.evaluate('fetch("/api/settings").then(r => r.text())'));
  log('server ui:', JSON.stringify(uiCfg.config.ui));
  await page.screenshot(SHOTS + '/38-settings-light-en-full.png', { fullPage: true });

  // library in light EN
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="library-page"]');
  await waitFn('document.querySelectorAll("[data-testid=track-row]").length > 5', 8000, 'rows');
  await sleep(900);
  await page.screenshot(SHOTS + '/39-library-light-en.png');

  // player: play first playable row (id 1 Death mp3 published)
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-play"]');
  await sleep(2200);
  log('player state:', await page.evaluate('JSON.stringify({title: document.querySelector("[data-testid=player-title]").textContent, time: document.querySelector("[data-testid=player-time]").textContent, playAria: document.querySelector("[data-testid=player-play]").getAttribute("aria-label"), playing: document.querySelector(".vinyl").classList.contains("is-spinning")})'));
  await page.screenshot(SHOTS + '/40-player-playing-light-en.png');
  // next
  await page.click('[data-testid="player-next"]');
  await sleep(1500);
  log('after next:', await page.evaluate('JSON.stringify({title: document.querySelector("[data-testid=player-title]").textContent, time: document.querySelector("[data-testid=player-time]").textContent})'));
  // space toggles pause
  await page.evaluate('document.activeElement && document.activeElement.blur && document.activeElement.blur()');
  await page.evaluate('document.body.focus()');
  await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
  await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
  await sleep(600);
  log('after space (expect paused):', await page.evaluate('document.querySelector("[data-testid=player-play]").getAttribute("aria-label")'));
  await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
  await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
  await sleep(600);
  log('after space 2 (expect playing):', await page.evaluate('document.querySelector("[data-testid=player-play]").getAttribute("aria-label")'));

  // dark library with playing deck
  await page.click('[data-testid="theme-toggle"]');
  await sleep(700);
  await page.screenshot(SHOTS + '/41-library-dark-playing.png');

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
