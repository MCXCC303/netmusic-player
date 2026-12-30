import { launchChromium } from './cdp.mjs';
import { setTimeout as sleep } from 'node:timers/promises';
const SHOTS = '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots';
const page = await launchChromium({ width: 1440, height: 900, colorScheme: 'dark' });
const log = (...args) => console.log(...args);
try {
  await page.navigate('http://127.0.0.1:1945/admin/');
  await page.waitFor('[data-testid="login-password"]');
  await sleep(400);
  for (let i = 1; i <= 5; i += 1) {
    await page.setValue('[data-testid="login-password"]', 'wrong-guess-' + i);
    await page.click('[data-testid="login-submit"]');
    await sleep(800);
    log('attempt', i, '=>', await page.evaluate('JSON.stringify({err: document.querySelector(".auth__error")?.textContent || null, locked: Boolean(document.querySelector("[data-testid=login-lockout]"))})'));
  }
  // now attempt with the correct password while locked
  await page.setValue('[data-testid="login-password"]', 'midnight-pass-123');
  await page.click('[data-testid="login-submit"]');
  await sleep(900);
  log('locked panel visible:', await page.exists('[data-testid="login-lockout"]', 600));
  log('countdown 1:', await page.text('[data-testid="lockout-countdown"]'));
  await page.screenshot(SHOTS + '/84-login-locked.png');
  await sleep(2200);
  log('countdown 2:', await page.text('[data-testid="lockout-countdown"]'));
  log('submit disabled:', await page.evaluate('document.querySelector("[data-testid=login-submit]").disabled'));
  log('http errors:', JSON.stringify(page.httpErrors.map(e => e.status + ' ' + e.url.replace('http://127.0.0.1:1945', ''))));
  log('console:', JSON.stringify(page.consoleErrors), JSON.stringify(page.exceptions));
} catch (error) {
  console.error('FAILED:', error.message);
  process.exitCode = 1;
} finally {
  await page.close();
}
