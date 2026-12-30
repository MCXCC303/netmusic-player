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
const rect = (sel) => page.evaluate('(function(){var el=document.querySelector(' + JSON.stringify(sel) + '); if(!el) return null; var r=el.getBoundingClientRect(); return JSON.stringify({x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height),bottom:Math.round(r.bottom),right:Math.round(r.right),vh:window.innerHeight,vw:window.innerWidth});})()');
const toasts = () => page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=toast]")).map(e => e.getAttribute("data-toast-type") + ":" + e.querySelector(".toast__message").textContent))');
async function login(password) {
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', password);
  await page.click('[data-testid="login-submit"]');
}

try {
  await page.navigate(BASE + '/admin/');
  await login('midnight-pass-123');
  await page.waitFor('[data-testid="library-page"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(900);

  // --- mobile row menu on visible row
  await page.setViewport(390, 844, { mobile: true });
  await sleep(600);
  await page.evaluate('document.querySelector("[data-testid=track-row][data-track-id=\\"1\\"]").scrollIntoView({block:"center"})');
  await sleep(500);
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="row-actions"]');
  await page.waitFor('[data-testid="row-menu"]');
  await sleep(300);
  log('mobile row-menu rect (visible):', await rect('[data-testid="row-menu"]'));
  await page.screenshot(SHOTS + '/80-mobile-row-menu.png');
  await page.evaluate('document.body.click()');
  await sleep(250);
  await page.setViewport(1440, 900, { mobile: false });
  await sleep(500);
  await page.evaluate('window.scrollTo(0,0)');

  // --- search / filter / sort
  await page.setValue('[data-testid="search-input"]', 'bach');
  await sleep(500);
  log('search bach rows:', await page.evaluate('document.querySelectorAll("[data-testid=track-row]").length'), await page.evaluate('Array.from(document.querySelectorAll("[data-testid=track-row] .row-title")).map(e => e.textContent).join(" | ")'));
  await page.screenshot(SHOTS + '/81-search.png');
  await page.click('.toolbar__search-clear');
  await sleep(300);
  await page.click('[data-testid="status-filter"] [data-status="published"]');
  await sleep(400);
  log('published filter statuses:', await page.evaluate("JSON.stringify([...new Set(Array.from(document.querySelectorAll('[data-testid=track-row]')).map(e => e.getAttribute('data-status')))])"));
  await page.click('[data-testid="status-filter"] [data-status="all"]');
  await sleep(300);
  await page.setValue('[data-testid="sort-select"]', 'title');
  await sleep(400);
  log('sort title first 3:', await page.evaluate('Array.from(document.querySelectorAll("[data-testid=track-row] .row-title")).slice(0,3).map(e => e.textContent).join(" | ")'));
  await page.setValue('[data-testid="sort-select"]', 'added');
  await sleep(300);

  // --- check sources
  await page.click('[data-testid="check-sources-button"]');
  await sleep(1200);
  log('check sources toast:', await toasts());

  // --- modal focus trap + Esc
  await page.click('[data-testid="scan-folder-button"]');
  await page.waitFor('[data-testid="scan-modal"]');
  await sleep(400);
  const focusStart = await page.evaluate('document.activeElement.getAttribute("data-testid") || document.activeElement.tagName');
  for (let i = 0; i < 8; i += 1) {
    await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
    await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
  }
  const focusInside = await page.evaluate('Boolean(document.activeElement.closest("[data-testid=scan-modal]"))');
  log('focus trap initial:', focusStart, 'still inside after 8 tabs:', focusInside);
  await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
  await sleep(400);
  log('scan modal closed by Esc:', !(await page.exists('[data-testid="scan-modal"]', 150)));

  // --- Space in input should not toggle player
  await page.click('[data-testid="track-row"][data-track-id="1"] [data-testid="track-play"]');
  await sleep(1500);
  const playingBefore = await page.evaluate('document.querySelector("[data-testid=player-play]").getAttribute("aria-label")');
  await page.evaluate('document.querySelector("[data-testid=search-input]").focus()');
  await page.send('Input.dispatchKeyEvent', { type: 'keyDown', key: ' ', code: 'Space', windowsVirtualKeyCode: 32, text: ' ' });
  await page.send('Input.dispatchKeyEvent', { type: 'keyUp', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
  await sleep(500);
  const playingAfter = await page.evaluate('document.querySelector("[data-testid=player-play]").getAttribute("aria-label")');
  log('space in input keeps playing:', playingBefore, '->', playingAfter, 'input value:', JSON.stringify(await page.evaluate('document.querySelector("[data-testid=search-input]").value')));
  await page.evaluate('document.querySelector("[data-testid=search-input]").blur(); document.querySelector("[data-testid=search-input]").value = "";');
  await page.click('.toolbar__search-clear').catch(() => undefined);
  await sleep(200);
  await page.click('[data-testid="player-play"]');
  await sleep(300);

  // --- password change
  await page.click('[data-testid="nav-settings"]');
  await page.waitFor('[data-testid="settings-page"]');
  await sleep(900);
  await page.evaluate('document.querySelector("[data-testid=password-current]").scrollIntoView({block:"center"})');
  await sleep(300);
  await page.setValue('[data-testid="password-current"]', 'wrong-password');
  await page.setValue('[data-testid="password-new"]', 'new-midnight-456');
  await page.setValue('[data-testid="password-confirm"]', 'new-midnight-456');
  await page.click('[data-testid="password-submit"]');
  await sleep(900);
  log('wrong current error:', await page.evaluate('document.querySelector(".pw-form .field__error")?.textContent'), 'toast:', await toasts());
  await page.screenshot(SHOTS + '/82-password-error.png');
  await page.setValue('[data-testid="password-current"]', 'midnight-pass-123');
  await page.setValue('[data-testid="password-new"]', 'new-midnight-456');
  await page.setValue('[data-testid="password-confirm"]', 'new-midnight-456');
  await page.click('[data-testid="password-submit"]');
  await sleep(1200);
  log('password changed toast:', await toasts());
  log('password fields cleared:', await page.evaluate('JSON.stringify([document.querySelector("[data-testid=password-current]").value, document.querySelector("[data-testid=password-new]").value])'));

  // logout and try old/new password
  await page.click('[data-testid="logout-button"]');
  await page.waitFor('[data-testid="login-password"]');
  await sleep(500);
  await login('midnight-pass-123');
  await sleep(900);
  log('old password rejected:', await page.evaluate('document.querySelector(".auth__error")?.textContent'));
  await login('new-midnight-456');
  await page.waitFor('[data-testid="library-page"]');
  await sleep(900);
  log('login with new password ok, title:', await page.evaluate('document.querySelector(".rail__brand-name")?.textContent'));

  // change back to midnight-pass-123
  await page.click('[data-testid="nav-settings"]');
  await page.waitFor('[data-testid="password-current"]');
  await sleep(700);
  await page.setValue('[data-testid="password-current"]', 'new-midnight-456');
  await page.setValue('[data-testid="password-new"]', 'midnight-pass-123');
  await page.setValue('[data-testid="password-confirm"]', 'midnight-pass-123');
  await page.click('[data-testid="password-submit"]');
  await sleep(1200);
  log('password reverted:', await toasts());

  // --- 401 global handler: clear cookies then refresh
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(700);
  await page.click('[data-testid="refresh-button"]');
  await sleep(400);
  await page.send('Network.clearBrowserCookies');
  await page.click('[data-testid="refresh-button"]');
  await waitFn('Boolean(document.querySelector("[data-testid=login-password]"))', 8000, '401 redirect to login');
  await sleep(500);
  log('401 notice:', await page.evaluate('document.querySelector(".auth__info")?.textContent'));
  await page.screenshot(SHOTS + '/83-session-expired-login.png');

  log('console errors:', JSON.stringify(page.consoleErrors));
  log('http errors:', JSON.stringify(page.httpErrors.map(e => e.status + ' ' + e.url.replace("http://127.0.0.1:1945", ""))));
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
