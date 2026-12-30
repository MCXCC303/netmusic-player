import { launchChromium } from './cdp.mjs';
import { setTimeout as sleep } from 'node:timers/promises';
const page = await launchChromium({ width: 1440, height: 900, colorScheme: 'dark' });
const log = (...args) => console.log(...args);
async function waitFn(expr, timeout = 12000, label = expr) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    const v = await page.evaluate(expr, { awaitPromise: false });
    if (v) return v;
    await sleep(150);
  }
  throw new Error('timeout waiting: ' + label);
}
try {
  await page.navigate('http://127.0.0.1:1945/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await page.setValue('[data-testid="login-password"]', 'new-midnight-456');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await sleep(700);
  log('logged in with new password OK');
  // revert password via settings UI
  await page.click('[data-testid="nav-settings"]');
  await page.waitFor('[data-testid="password-current"]');
  await sleep(600);
  await page.setValue('[data-testid="password-current"]', 'new-midnight-456');
  await page.setValue('[data-testid="password-new"]', 'midnight-pass-123');
  await page.setValue('[data-testid="password-confirm"]', 'midnight-pass-123');
  await page.click('[data-testid="password-submit"]');
  await sleep(1200);
  log('revert toast:', await page.evaluate('JSON.stringify(Array.from(document.querySelectorAll("[data-testid=toast]")).map(e => e.getAttribute("data-toast-type") + ":" + e.querySelector(".toast__message").textContent))'));

  // 401 handler test: clear cookies then trigger an API call
  await page.click('[data-testid="nav-library"]');
  await page.waitFor('[data-testid="track-row"]');
  await sleep(700);
  await page.send('Network.clearBrowserCookies');
  await page.click('[data-testid="refresh-button"]');
  await waitFn('Boolean(document.querySelector("[data-testid=login-password]"))', 8000, '401 -> login');
  await sleep(500);
  log('after 401 notice:', await page.evaluate('document.querySelector(".auth__info")?.textContent'));
  log('url still:', await page.evaluate('location.pathname'));
  await page.screenshot('/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots/83-session-expired-login.png');

  // login again with reverted password
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await sleep(700);
  log('re-login with reverted password OK; rows:', await page.evaluate('document.querySelectorAll("[data-testid=track-row]").length'));
  log('console errors:', JSON.stringify(page.consoleErrors));
  log('http errors:', JSON.stringify(page.httpErrors.map(e => e.status + ' ' + e.url.replace('http://127.0.0.1:1945', ''))));
  log('exceptions:', JSON.stringify(page.exceptions));
} catch (error) {
  console.error('FAILED:', error.message);
  try { await page.screenshot('/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots/99-failure.png'); } catch { /* ignore */ }
  console.error('http:', JSON.stringify(page.httpErrors));
  console.error('console:', JSON.stringify(page.consoleErrors), JSON.stringify(page.exceptions));
  process.exitCode = 1;
} finally {
  await page.close();
}
