import { test, expect } from '../helpers/test';
import { FIX } from '../helpers/paths';
import { bootstrapAuth, byId, clientFor, gotoLibrary } from '../helpers/ui';
import { ensurePublished, ensureScanned, ensureTrack } from '../helpers/state';

test.use({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });

test.describe('09 mobile smoke (390px)', () => {
  test('library is usable without horizontal overflow and key routes render on a phone viewport', async ({ page, pageErrors }) => {
    await bootstrapAuth(page);
    const api = await clientFor(page);
    await ensureScanned(api);
    await ensurePublished(api, FIX.taggedMp3);
    await ensureTrack(api, FIX.singleSong);
    await gotoLibrary(page);
    await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible();

    const metrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      bodyScrollWidth: document.body.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.innerWidth + 1);
    expect(metrics.bodyScrollWidth).toBeLessThanOrEqual(metrics.innerWidth + 1);

    // Search remains reachable on the phone layout.
    await byId(page, 'search-input').fill('Lossless');
    await expect(page.locator('[data-testid="track-row"]').first()).toContainText('Lossless');
    await byId(page, 'search-input').fill('');
    await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible();

    // Settings route renders without overflow.
    await page.goto('/admin/settings');
    await expect(byId(page, 'settings-page')).toBeVisible();
    const settingsMetrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    expect(settingsMetrics.scrollWidth).toBeLessThanOrEqual(settingsMetrics.innerWidth + 1);

    // Print route renders without overflow.
    await page.goto('/admin/print');
    await expect(byId(page, 'print-page')).toBeVisible();
    const printMetrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    expect(printMetrics.scrollWidth).toBeLessThanOrEqual(printMetrics.innerWidth + 1);

    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });
});
