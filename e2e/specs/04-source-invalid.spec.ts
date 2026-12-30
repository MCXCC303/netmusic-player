import fs from 'node:fs';
import { test, expect } from '../helpers/test';
import { FIX } from '../helpers/paths';
import {
  bootstrapAuth,
  byId,
  clickRowAction,
  clientFor,
  confirmDialog,
  gotoLibrary,
  rowById,
  waitForToast,
} from '../helpers/ui';
import { ensurePublished, ensureScanned, restoreSource, corruptSource } from '../helpers/state';
import { trackPlay, waitPlaybackAdvanced } from '../helpers/flows';

test.describe('04 source validity: invalid warning, preview keeps playing, withdraw 410, restore 200', () => {
  test.beforeEach(async ({ page }) => {
    await bootstrapAuth(page);
    await gotoLibrary(page);
  });

  test('mutated published source flags invalid, but /s/ and preview keep working; withdraw 410, restore 200, healing clears the flag', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    const track = await ensurePublished(api, FIX.longMp3);
    await ensurePublished(api, FIX.taggedMp3);
    const original = fs.readFileSync(FIX.longMp3);
    const hash = track.short_hash!;
    let restored = false;
    try {
      // Mutate the source on disk (content hash no longer matches the record).
      corruptSource(FIX.longMp3);
      await page.reload();
      await byId(page, 'check-sources-button').click();
      await expect(page.getByTestId('toast').filter({ hasText: /检查|check|无效|invalid|更新|updated/i }).first()).toBeVisible({ timeout: 20_000 });
      const row = rowById(page, track.id);
      await expect(row).toHaveAttribute('data-source-invalid', 'true', { timeout: 10_000 });
      await expect(row).toContainText(/失效|invalid/i);
      await expect(row).toContainText(/已发布|Published/i);

      const invalid = await api.track(track.id);
      expect(invalid.source_invalid).toBe(true);
      expect(invalid.status).toBe('published');

      // Public streaming and admin preview are unaffected (published file still valid).
      const sRes = await page.request.get(`/s/${hash}`);
      expect(sRes.status()).toBe(200);
      const sRange = await page.request.get(`/s/${hash}`, { headers: { Range: 'bytes=0-63' } });
      expect(sRange.status()).toBe(206);
      expect((await sRange.body()).length).toBe(64);
      const preview = await page.request.get(invalid.preview_url!, { headers: { Range: 'bytes=0-63' } });
      expect(preview.status()).toBe(206);
      expect(preview.headers()['content-range']).toMatch(/^bytes 0-63\//);

      // UI preview still plays (published file used instead of broken source).
      await trackPlay(page, track.id);
      await expect(byId(page, 'player-title')).toBeVisible();
      await waitPlaybackAdvanced(page);

      // Withdraw: /s/ becomes 410, preview still plays from the archive.
      await clickRowAction(page, track.id, 'withdraw');
      await confirmDialog(page);
      await expect(row).toContainText(/已撤回|withdrawn/i, { timeout: 10_000 });
      expect((await api.track(track.id)).status).toBe('withdrawn');
      expect((await page.request.get(`/s/${hash}`)).status()).toBe(410);
      const archived = await page.request.get(`/api/tracks/${track.id}/audio`, { headers: { Range: 'bytes=0-63' } });
      expect(archived.status()).toBe(206);
      expect((await archived.body()).length).toBe(64);

      // Restore: /s/ is 200 again and source_invalid is still flagged.
      await clickRowAction(page, track.id, 'restore');
      const dialog = byId(page, 'confirm-dialog');
      if (await dialog.isVisible().catch(() => false)) await confirmDialog(page);
      await expect(rowById(page, track.id)).toContainText(/已发布|Published/i, { timeout: 10_000 });
      await expect.poll(async () => (await page.request.get(`/s/${hash}`)).status(), { timeout: 10_000 }).toBe(200);
      expect((await api.track(track.id)).source_invalid).toBe(true);
    } finally {
      restoreSource(FIX.longMp3, original);
      restored = true;
    }
    expect(restored).toBe(true);

    // Re-running the source check sees matching content and clears the flag.
    await page.reload();
    await byId(page, 'check-sources-button').click();
    await expect(page.getByTestId('toast').filter({ hasText: /检查|check|恢复|valid|更新|updated/i }).first()).toBeVisible({ timeout: 20_000 });
    await expect.poll(async () => (await api.track(track.id)).source_invalid, { timeout: 10_000 }).toBe(false);
    await page.reload();
    const healedRow = rowById(page, track.id);
    await expect(healedRow).toBeVisible();
    await expect(healedRow).toHaveAttribute('data-source-invalid', 'false');
    await expect(healedRow).not.toContainText(/源文件失效|source invalid/i);
    expect((await api.track(track.id)).status).toBe('published');
    expect((await page.request.get(`/s/${hash}`)).status()).toBe(200);
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });
});