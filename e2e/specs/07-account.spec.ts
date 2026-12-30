import fs from 'node:fs';
import path from 'node:path';
import { test, expect } from '../helpers/test';
import type { APIRequestContext } from '@playwright/test';
import { ADMIN_PASSWORD, BASE_URL, DATA_DIR, FIX } from '../helpers/paths';
import { ApiClient } from '../helpers/api';
import {
  bootstrapAuth,
  byId,
  cancelDialog,
  clickRowAction,
  clientFor,
  confirmDialog,
  gotoLibrary,
  loginViaUi,
  logoutViaUi,
  rowById,
  selectTracks,
  waitForToast,
} from '../helpers/ui';
import { ensurePublished, ensureScanned, ensureWithdrawn } from '../helpers/state';

const NEW_PASSWORD = 'new-pressroom-pass-2026';

type RequestFactory = { request: { newContext(options: { baseURL: string }): Promise<APIRequestContext> } };

async function restoreAdminPassword(playwright: RequestFactory): Promise<void> {
  const ctx = await playwright.request.newContext({ baseURL: BASE_URL });
  try {
    const api = new ApiClient(ctx, BASE_URL);
    const s = await api.session();
    if (!s.initialized) return;
    try {
      await api.login(ADMIN_PASSWORD);
      return;
    } catch {
      /* fall through to restore from NEW_PASSWORD */
    }
    await api.login(NEW_PASSWORD);
    const res = await api.post('/api/auth/password', { current_password: NEW_PASSWORD, new_password: ADMIN_PASSWORD });
    if (!res.ok()) throw new Error(`restore failed: HTTP ${res.status()}`);
  } catch {
    /* best effort */
  } finally {
    await ctx.dispose();
  }
}

test.describe('07 account and destructive actions', () => {
  test.beforeEach(async ({ page }) => {
    await bootstrapAuth(page);
    await gotoLibrary(page);
  });

  test('deleting a published entry asks for confirmation, removes the published file, and never touches the source', async ({ page }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    const track = await ensurePublished(api, FIX.untaggedWav);
    const publishedFile = path.join(DATA_DIR, 'published', `${track.short_hash}.${track.published_ext}`);
    expect(fs.existsSync(publishedFile)).toBe(true);
    await page.reload();
    await expect(rowById(page, track.id)).toBeVisible();

    await clickRowAction(page, track.id, 'delete');
    const dialog = byId(page, 'confirm-dialog');
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText(/删除|delete/i);
    await cancelDialog(page);
    expect((await api.tracks()).tracks.some((t) => t.id === track.id)).toBe(true);

    await clickRowAction(page, track.id, 'delete');
    await confirmDialog(page);
    await waitForToast(page, /删除|deleted|移除/i);
    await expect(rowById(page, track.id)).toHaveCount(0);
    await expect.poll(async () => (await api.tracks()).tracks.some((t) => t.id === track.id)).toBe(false);
    expect(fs.existsSync(publishedFile)).toBe(false);
    expect(fs.existsSync(FIX.untaggedWav), 'source file untouched').toBe(true);
    expect((await page.request.get(`/s/${track.short_hash}`)).status()).toBe(404);
  });

  test('delete-archive confirmation returns a withdrawn track to unpublished and removes only the archive', async ({ page }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    const track = await ensureWithdrawn(api, FIX.singleSong);
    const archivedFile = path.join(DATA_DIR, 'archived', `${track.short_hash}.${track.published_ext}`);
    expect(fs.existsSync(archivedFile)).toBe(true);
    await page.reload();

    await clickRowAction(page, track.id, 'delete-archive');
    const dialog = byId(page, 'confirm-dialog');
    if (await dialog.isVisible().catch(() => false)) {
      await expect(dialog).toContainText(/归档|archive/i);
      await confirmDialog(page);
    }
    await expect(rowById(page, track.id)).toContainText(/未发布|unpublished/i, { timeout: 10_000 });
    const after = await api.track(track.id);
    expect(after.status).toBe('unpublished');
    expect(after.short_hash).toBeNull();
    expect(fs.existsSync(archivedFile)).toBe(false);
    expect(fs.existsSync(FIX.singleSong), 'source file untouched').toBe(true);

    // Deleting the now-unpublished entry removes only the record.
    await clickRowAction(page, track.id, 'delete');
    await confirmDialog(page);
    await expect.poll(async () => (await api.tracks()).tracks.some((t) => t.id === track.id)).toBe(false);
    expect(fs.existsSync(FIX.singleSong), 'source file still untouched').toBe(true);
  });

  test('batch delete requires a confirmation listing selected tracks; cancel keeps everything', async ({ page }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    const a = await ensurePublished(api, FIX.taggedFlac);
    const b = await ensurePublished(api, FIX.longFlac);
    await page.reload();
    await selectTracks(page, [a.id, b.id]);
    await byId(page, 'batch-delete').click();
    const dialog = byId(page, 'confirm-dialog');
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText(/2/);
    await cancelDialog(page);
    expect((await api.tracks()).tracks.filter((t) => [a.id, b.id].includes(t.id))).toHaveLength(2);

    await byId(page, 'batch-delete').click();
    await confirmDialog(page);
    await expect.poll(async () => (await api.tracks()).tracks.some((t) => t.id === a.id || t.id === b.id)).toBe(false);
    expect(fs.existsSync(FIX.taggedFlac), 'source files untouched').toBe(true);
    expect(fs.existsSync(FIX.longFlac), 'source files untouched').toBe(true);
  });

  test('logout returns to login; login works again', async ({ page }) => {
    await logoutViaUi(page);
    await loginViaUi(page, ADMIN_PASSWORD);
    await expect(byId(page, 'library-page')).toBeVisible();
  });

  test('password change rejects a wrong current password, accepts the new one, reissues the session, and old password stops working', async ({ page, playwright }) => {
    try {
    await page.goto('/admin/settings');
    await expect(byId(page, 'settings-page')).toBeVisible();

    // Wrong current password -> error, still logged in.
    await byId(page, 'password-current').fill('wrong-current-password');
    await byId(page, 'password-new').fill(NEW_PASSWORD);
    await byId(page, 'password-confirm').fill(NEW_PASSWORD);
    await byId(page, 'password-submit').click();
    await expect(
      page.getByRole('alert').filter({ hasText: /当前密码|current password|密码|password|错误|incorrect|invalid/i }).first(),
    ).toBeVisible({ timeout: 10_000 });
    await expect(byId(page, 'settings-page')).toBeVisible();

    // Correct current password -> changed; current session stays valid.
    await byId(page, 'password-current').fill(ADMIN_PASSWORD);
    await byId(page, 'password-new').fill(NEW_PASSWORD);
    await byId(page, 'password-confirm').fill(NEW_PASSWORD);
    await byId(page, 'password-submit').click();
    await expect(
      page.locator('[data-testid="toast"][data-toast-type="success"]').filter({ hasText: /密码已更新|Password updated/i }).last(),
    ).toBeVisible({ timeout: 10_000 });
    await expect(byId(page, 'password-new')).toHaveValue('');
    await page.reload();
    await expect(byId(page, 'settings-page')).toBeVisible();

    // Old password fails; new password logs in.
    await logoutViaUi(page);
    await page.getByTestId('login-password').fill(ADMIN_PASSWORD);
    await page.getByTestId('login-submit').click();
    await expect(
      page.getByRole('alert').filter({ hasText: /密码错误|Wrong password/i }).first(),
    ).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('login-password')).toBeVisible();
    await loginViaUi(page, NEW_PASSWORD);

    // Change it back so later specs keep using the shared admin password.
    await byId(page, 'nav-settings').click();
    await expect(byId(page, 'settings-page')).toBeVisible();
    await byId(page, 'password-current').fill(NEW_PASSWORD);
    await byId(page, 'password-new').fill(ADMIN_PASSWORD);
    await byId(page, 'password-confirm').fill(ADMIN_PASSWORD);
    await byId(page, 'password-submit').click();
    await expect(
      page.locator('[data-testid="toast"][data-toast-type="success"]').filter({ hasText: /密码已更新|Password updated/i }).last(),
    ).toBeVisible({ timeout: 10_000 });
    await expect(byId(page, 'password-new')).toHaveValue('');
    await logoutViaUi(page);
    await loginViaUi(page, ADMIN_PASSWORD);
    } finally {
      await restoreAdminPassword(playwright);
    }
  });
});