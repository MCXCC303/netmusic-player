import { test, expect } from '../helpers/test';
import { ADMIN_PASSWORD } from '../helpers/paths';
import { bootstrapAuth, loginViaUi, logoutViaUi } from '../helpers/ui';

test.describe.configure({ mode: 'serial' });

test.describe('01 auth: first-run setup, login, logout, CSRF', () => {
  test('first-run setup gate validates input, creates admin session, and cannot be re-run', async ({ page }) => {
    await page.goto('/admin/');
    await expect(page.getByTestId('setup-password')).toBeVisible();
    await expect(page.getByTestId('library-page')).toHaveCount(0);

    // Too short -> rejected, still on setup.
    await page.getByTestId('setup-password').fill('short');
    await page.getByTestId('setup-confirm').fill('short');
    await page.getByTestId('setup-submit').click();
    await page.waitForTimeout(400);
    await expect(page.getByTestId('setup-password')).toBeVisible();
    await expect(page.getByTestId('library-page')).toHaveCount(0);

    // Mismatched confirmation -> rejected.
    await page.getByTestId('setup-password').fill(ADMIN_PASSWORD);
    await page.getByTestId('setup-confirm').fill(ADMIN_PASSWORD + 'x');
    await page.getByTestId('setup-submit').click();
    await page.waitForTimeout(400);
    await expect(page.getByTestId('setup-password')).toBeVisible();

    // Valid setup -> lands in the library.
    await page.getByTestId('setup-password').fill(ADMIN_PASSWORD);
    await page.getByTestId('setup-confirm').fill(ADMIN_PASSWORD);
    await page.getByTestId('setup-submit').click();
    await expect(page.getByTestId('library-page')).toBeVisible();

    const sessionRes = await page.request.get('/api/auth/session');
    const session = await sessionRes.json();
    expect(session.initialized).toBe(true);
    expect(session.authenticated).toBe(true);
    expect(session.ui).toEqual({ language: 'zh-CN', theme: 'light' });

    // A second setup attempt is rejected.
    const again = await page.request.post('/api/auth/setup', {
      data: { password: 'another-admin-password' },
      headers: { 'X-CSRF-Token': session.csrf_token },
    });
    expect(again.status()).toBe(409);
    expect((await again.json()).error.code).toBe('already_initialized');
  });

  test('logout returns to login; wrong password shows an error; correct password with remember logs in', async ({ page }) => {
    await bootstrapAuth(page);
    await page.goto('/admin/');
    await expect(page.getByTestId('library-page')).toBeVisible();

    await logoutViaUi(page);
    await expect(page.getByTestId('login-password')).toBeVisible();
    await expect(page.getByTestId('setup-password')).toHaveCount(0);

    // Wrong password -> error feedback, remains on login.
    await page.getByTestId('login-password').fill('this-is-not-the-password');
    await page.getByTestId('login-submit').click();
    const authError = page.getByRole('alert').filter({ hasText: /密码错误|Wrong password/i }).first();
    await expect(authError).toBeVisible();
    await expect(page.getByTestId('login-password')).toBeVisible();

    // Correct password + remember me.
    await loginViaUi(page, ADMIN_PASSWORD, true);

    // Reload keeps the session (remember-me cookie).
    await page.reload();
    await expect(page.getByTestId('library-page')).toBeVisible();

    // Deep links are protected when logged out.
    await logoutViaUi(page);
    await page.goto('/admin/settings');
    await expect(page.getByTestId('login-password')).toBeVisible();
    await page.goto('/admin/print');
    await expect(page.getByTestId('login-password')).toBeVisible();
  });

  test('unauthenticated API is rejected and state-changing routes enforce CSRF', async ({ request }) => {
    const session = await (await request.get('/api/auth/session')).json();
    expect(session.initialized).toBe(true);
    expect(session.authenticated).toBe(false);

    const tracks = await request.get('/api/tracks');
    expect(tracks.status()).toBe(401);
    expect((await tracks.json()).error.code).toBe('unauthenticated');

    // Login without X-CSRF-Token is rejected.
    const noCsrf = await request.post('/api/auth/login', { data: { password: ADMIN_PASSWORD } });
    expect(noCsrf.status()).toBe(403);
    expect((await noCsrf.json()).error.code).toBe('csrf_failed');

    // With the CSRF cookie/token from bootstrap the login works.
    await request.get('/api/auth/session');
    const ok = await request.post('/api/auth/login', {
      data: { password: ADMIN_PASSWORD },
      headers: { 'X-CSRF-Token': session.csrf_token },
    });
    expect(ok.status()).toBe(200);
    expect((await ok.json()).authenticated).toBe(true);

    // Authenticated but missing CSRF on a mutation still fails.
    const withdrawNoCsrf = await request.post('/api/tracks/1/withdraw', { data: {} });
    expect(withdrawNoCsrf.status()).toBe(403);
    expect((await withdrawNoCsrf.json()).error.code).toBe('csrf_failed');
  });
});