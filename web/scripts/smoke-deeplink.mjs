import { launchChromium } from './cdp.mjs';
import { setTimeout as sleep } from 'node:timers/promises';
const page = await launchChromium({ width: 1440, height: 900, colorScheme: 'dark' });
const log = (...args) => console.log(...args);
try {
  await page.navigate('http://127.0.0.1:1945/admin/');
  await page.waitFor('[data-testid="setup-password"]');
  await page.setValue('[data-testid="setup-password"]', 'midnight-pass-123');
  await page.setValue('[data-testid="setup-confirm"]', 'midnight-pass-123');
  await page.click('[data-testid="setup-submit"]');
  await page.waitFor('[data-testid="library-page"]');
  await sleep(600);

  await page.navigate('http://127.0.0.1:1945/admin/print');
  await page.waitFor('[data-testid="print-page"]');
  await sleep(700);
  log('deep /admin/print => print-page:', await page.exists('[data-testid="print-page"]', 200), 'empty:', await page.exists('[data-testid="print-empty"]', 200));

  await page.navigate('http://127.0.0.1:1945/admin/settings');
  await page.waitFor('[data-testid="settings-page"]');
  await sleep(600);
  log('deep /admin/settings => settings-page, runtime file:', (await page.text('[data-testid="runtime-config-file"]'))?.split('/').slice(-2).join('/'));

  await page.navigate('http://127.0.0.1:1945/admin/no-such-reel');
  await sleep(900);
  log('deep /admin/no-such-reel => notfound:', await page.evaluate('document.querySelector(".notfound")?.textContent?.slice(0, 60)'));
  await page.screenshot('/home/thf/Programme/Web/NetMusic-Player/web/.tmp/shots/85-notfound.png');

  await page.navigate('http://127.0.0.1:1945/admin');
  await page.waitFor('[data-testid="library-page"]');
  log('/admin (no slash) => library-page OK, url:', await page.evaluate('location.pathname'));

  // template placeholder insertion at cursor via click chip after moving caret
  await page.navigate('http://127.0.0.1:1945/admin/settings');
  await page.waitFor('[data-testid="template-editor"]');
  await sleep(600);
  const original = await page.evaluate('document.querySelector("[data-testid=template-editor]").value');
  await page.evaluate('(function(){var ta=document.querySelector("[data-testid=template-editor]"); ta.focus(); ta.setSelectionRange(0,0);})()');
  await page.click('[data-placeholder="title"]');
  await sleep(300);
  const after = await page.evaluate('document.querySelector("[data-testid=template-editor]").value');
  log('placeholder insert at caret:', JSON.stringify(after.slice(0, 30)), 'starts with {title}{title}:', after.startsWith('{title}{title}'));
  await page.click('[data-testid="template-reset"]');
  await sleep(200);
  log('template reset equals original:', (await page.evaluate('document.querySelector("[data-testid=template-editor]").value')) === original);

  // client-side validation: bad port
  await page.setValue('[name="server.listen_port"]', '70000');
  await sleep(200);
  await page.click('[data-testid="settings-save"]');
  await sleep(500);
  log('validation error text:', await page.evaluate('Array.from(document.querySelectorAll(".field__error")).map(e => e.textContent).join(" | ")'));
  await page.click('[data-testid="settings-discard"]');
  await sleep(300);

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
