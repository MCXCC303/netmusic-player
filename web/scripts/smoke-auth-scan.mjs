import { launchChromium } from './cdp.mjs';
import { setTimeout as sleep } from 'node:timers/promises';

const BASE = 'http://127.0.0.1:1945';
const SHOTS = '/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots';

const page = await launchChromium({ width: 1440, height: 900, colorScheme: 'dark' });
const log = (...args) => console.log(...args);
async function waitFn(expr, timeout = 15000, label = expr) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    const v = await page.evaluate(expr, { awaitPromise: false });
    if (v) return v;
    await sleep(150);
  }
  throw new Error('timeout waiting: ' + label);
}

try {
  await page.navigate(BASE + '/admin/');
  await page.waitFor('[data-testid="setup-password"]');
  await sleep(700);
  await page.screenshot(SHOTS + '/01-auth-setup-dark.png');
  log('auth title:', await page.evaluate('document.querySelector(".auth__title")?.textContent'));
  log('theme:', await page.evaluate('document.documentElement.dataset.theme'));
  log('font loaded (Smiley):', await page.evaluate('document.fonts.check("16px \\"Smiley Sans\\"")'));

  await page.setValue('[data-testid="setup-password"]', 'midnight-pass-123');
  await page.setValue('[data-testid="setup-confirm"]', 'midnight-pass-123');
  await page.click('[data-testid="setup-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await sleep(900);
  await page.screenshot(SHOTS + '/02-library-empty-dark.png');
  log('empty state visible:', await page.evaluate('Boolean(document.querySelector("[data-testid=library-empty]"))'));

  // Scan folder via modal
  await page.click('[data-testid="scan-folder-button"]');
  await page.waitFor('[data-testid="scan-modal"]');
  await sleep(400);
  await page.screenshot(SHOTS + '/03-scan-modal-dark.png');
  await page.click('[data-testid="scan-browse"]');
  await page.waitFor('[data-testid="browse-modal"]');
  await sleep(700);
  await page.screenshot(SHOTS + '/04-browse-modal-dark.png');
  await page.setValue('[data-testid="browse-path-input"]', '/home/thf/Programme/Web/NetMusic-Player/demo/music');
  await page.evaluate('document.querySelector("[data-testid=browse-go]").click()');
  await sleep(900);
  await page.screenshot(SHOTS + '/05-browse-demo-music.png');
  log('browse entries:', await page.evaluate('document.querySelectorAll("[data-testid=browse-entry]").length'));
  await page.click('[data-testid="browse-confirm"]');
  await sleep(500);
  log('scan path input:', await page.evaluate('document.querySelector("[data-testid=scan-path-input]").value'));
  await page.click('[data-testid="scan-submit"]');
  await waitFn('document.querySelectorAll("[data-testid=track-row]").length >= 10', 40000, 'tracks rows');
  await sleep(1200);
  log('rows after scan:', await page.evaluate('document.querySelectorAll("[data-testid=track-row]").length'));
  await page.screenshot(SHOTS + '/06-library-populated-dark.png');
  await page.screenshot(SHOTS + '/06b-library-populated-dark-full.png', { fullPage: true });
  log('counts:', await page.evaluate('Array.from(document.querySelectorAll("[data-testid=count]")).map(e => e.getAttribute("data-count") + "=" + e.querySelector(".counter__num").textContent).join(" ")'));
  log('console errors:', JSON.stringify(page.consoleErrors.slice(0, 10)));
  log('exceptions:', JSON.stringify(page.exceptions.slice(0, 10)));
} catch (error) {
  console.error('SMOKE FAILED:', error.message);
  try { await page.screenshot(SHOTS + '/99-failure.png'); } catch { /* ignore */ }
  console.error('console errors:', JSON.stringify(page.consoleErrors.slice(-12)));
  console.error('exceptions:', JSON.stringify(page.exceptions.slice(-6)));
  process.exitCode = 1;
} finally {
  await page.close();
}
