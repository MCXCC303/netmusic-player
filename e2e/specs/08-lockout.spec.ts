import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { test, expect } from '../helpers/test';
import { E2E_DIR, PYTHON, ROOT } from '../helpers/paths';
import { byId, waitForToast } from '../helpers/ui';
import { startIsolatedServer } from '../helpers/server';

const LOCK_PASSWORD = 'lockout-admin-pass-2026';

test.describe('08 lockout smoke on an isolated server', () => {
  test('5 failed logins lock the admin with a countdown, correct password stays 429, CLI reset recovers', async ({ page }) => {
    const srv = await startIsolatedServer({
      port: 1932,
      runtimeDir: path.join(E2E_DIR, '.e2e-lockout'),
    });
    try {
      await page.goto(`${srv.url}/admin/`);
      await expect(page.getByTestId('setup-password')).toBeVisible();
      await page.getByTestId('setup-password').fill(LOCK_PASSWORD);
      await page.getByTestId('setup-confirm').fill(LOCK_PASSWORD);
      await page.getByTestId('setup-submit').click();
      await expect(page.getByTestId('library-page')).toBeVisible();

      // Log out through the settings card.
      await byId(page, 'nav-settings').click();
      await expect(byId(page, 'settings-page')).toBeVisible();
      await byId(page, 'logout-button').click();
      await expect(page.getByTestId('login-password')).toBeVisible();

      // 5 consecutive wrong passwords.
      for (let i = 0; i < 5; i++) {
        await page.getByTestId('login-password').fill(`wrong-password-${i}`);
        await page.getByTestId('login-submit').click();
        await page.waitForTimeout(400);
      }
      // The lockout panel with a live countdown replaces the form controls.
      await expect(page.getByTestId('library-page')).toHaveCount(0);
      const lockout = page.getByTestId('login-lockout');
      await expect(lockout).toBeVisible({ timeout: 10_000 });
      await expect(lockout).toContainText(/压片机已锁定|Press locked|Too many failed/i);
      await expect(page.getByTestId('lockout-countdown')).toContainText(/\d{2}:\d{2}/);
      await expect(page.getByTestId('login-password')).toBeDisabled();
      await expect(page.getByTestId('login-submit')).toBeDisabled();

      // The API returns 429 login_locked with lock details.
      const session = await (await page.request.get(`${srv.url}/api/auth/session`)).json();
      const res = await page.request.post(`${srv.url}/api/auth/login`, {
        data: { password: LOCK_PASSWORD },
        headers: { 'X-CSRF-Token': session.csrf_token },
      });
      expect(res.status()).toBe(429);
      const body = await res.json();
      expect(body.error.code).toBe('login_locked');
      expect(body.error.details.locked_until).toBeTruthy();
      expect(body.error.details.retry_after_seconds).toBeGreaterThan(0);

      // CLI reset-password clears the password, lock and sessions -> first-run setup again.
      const reset = spawnSync(PYTHON, ['-m', 'netmusic_player', 'reset-password', '--config-dir', srv.configDir], {
        cwd: ROOT,
        env: { ...process.env, PYTHONPATH: ROOT },
        encoding: 'utf8',
      });
      expect(reset.status, `reset-password failed: ${reset.stderr}`).toBe(0);
      await page.reload();
      await expect(page.getByTestId('setup-password')).toBeVisible({ timeout: 10_000 });
      await page.getByTestId('setup-password').fill(LOCK_PASSWORD);
      await page.getByTestId('setup-confirm').fill(LOCK_PASSWORD);
      await page.getByTestId('setup-submit').click();
      // The reloaded route was /admin/settings; the app preserves it after re-setup.
      await expect(page.getByTestId('nav-library')).toBeVisible();
      await page.getByTestId('nav-library').click();
      await expect(page.getByTestId('library-page')).toBeVisible();
    } finally {
      await srv.stop();
    }
  });
});