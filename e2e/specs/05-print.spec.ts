import { test, expect } from '../helpers/test';
import { FIX, EXPECTED } from '../helpers/paths';
import {
  bootstrapAuth,
  byId,
  clientFor,
  gotoLibrary,
  rowById,
  selectTracks,
  waitForToast,
} from '../helpers/ui';
import {
  ensurePublished,
  ensureScanned,
  ensureTrack,
  ensureUnpublished,
  ensureWithdrawn,
  makeEphemeralMp3,
  readSource,
  removeSource,
  restoreSource,
} from '../helpers/state';

test.describe('05 print flow: unpublished publishing, failure remove/stop, exact copy text', () => {
  test.beforeEach(async ({ page }) => {
    await bootstrapAuth(page);
  });

  test('empty print page shows an empty state with a CTA back to the library', async ({ page }) => {
    await page.goto('/admin/print');
    await expect(byId(page, 'print-page')).toBeVisible();
    await expect(byId(page, 'print-empty')).toBeVisible();
    await byId(page, 'nav-library').click();
    await expect(byId(page, 'library-page')).toBeVisible();
  });

  test('print selection publishes unpublished items, removes a failed item, renders the sheet and copies exact text', async ({ page, pageErrors }) => {
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write']).catch(() => {});
    const api = await clientFor(page);
    await ensureScanned(api);

    const published = await ensurePublished(api, FIX.taggedMp3);
    const withdrawn = await ensureWithdrawn(api, FIX.singleSong);
    const pendingCopy = await ensureUnpublished(api, FIX.longFlac);
    const pendingTranscode = await ensureUnpublished(api, FIX.unsupportedAiff);
    const failA = await ensureUnpublished(api, FIX.failA);
    const failB = await ensureUnpublished(api, FIX.failB);

    // Remove the sources of the two failure fixtures (save bytes for cleanup).
    const failABytes = readSource(FIX.failA);
    const failBBytes = readSource(FIX.failB);
    removeSource(FIX.failA);
    removeSource(FIX.failB);
    try {
      await gotoLibrary(page);
      await page.reload();
      await selectTracks(page, [published.id, withdrawn.id, pendingCopy.id, pendingTranscode.id, failA.id, failB.id]);
      await byId(page, 'batch-print').click();
      await expect(byId(page, 'print-page')).toBeVisible({ timeout: 15_000 });

      // All selected items appear as slips; unpublished ones are checked for publishing by default.
      await expect(page.locator('[data-testid="print-item"]')).toHaveCount(6);
      // Untitled fixtures fall back to their source file names, styled as muted italic.
      const copySlip = page.locator(`[data-testid="print-item"][data-track-id="${pendingCopy.id}"]`);
      await expect(copySlip.locator('.slip__title')).toHaveText('long_tone');
      await expect(copySlip.locator('.slip__title')).toHaveClass(/title-fallback/);
      const transcodeSlip = page.locator(`[data-testid="print-item"][data-track-id="${pendingTranscode.id}"]`);
      await expect(transcodeSlip.locator('.slip__title')).toHaveText('unsupported_tone');
      const failAItem = page.locator(`[data-testid="print-item"][data-track-id="${failA.id}"]`);
      const failBItem = page.locator(`[data-testid="print-item"][data-track-id="${failB.id}"]`);
      await expect(failAItem).toBeVisible();
      await expect(failBItem).toBeVisible();
      await expect(failAItem.getByTestId('print-publish-checkbox')).toBeChecked();
      await expect(failBItem.getByTestId('print-publish-checkbox')).toBeChecked();

      // Uncheck failB: it must stay out of this print (and is not published).
      const failBChoice = failBItem.getByTestId('print-publish-checkbox');
      await expect(failBChoice).toBeChecked();
      await failBItem.locator('label.check .check__label').click();
      await expect(failBChoice).not.toBeChecked();

      // Start: publishes long_flac (copy) + unsupported_aiff (transcode), failA fails source_invalid.
      await byId(page, 'print-start').click();
      const failedPanel = byId(page, 'print-failed-panel');
      await expect(failedPanel).toBeVisible({ timeout: 90_000 });
      await expect(failedPanel).toContainText(EXPECTED.failATitle);
      await expect(failedPanel).not.toContainText(EXPECTED.failBTitle);

      // Remove the failed item from this print and continue.
      await byId(page, 'print-remove-failed').click();

      const sheet = byId(page, 'print-sheet');
      await expect(sheet).toBeVisible({ timeout: 30_000 });
      const printTextEl = byId(page, 'print-text');
      await expect(printTextEl).toBeVisible();
      const text = (await printTextEl.textContent()) ?? '';
      expect(text.length).toBeGreaterThan(0);

      // Server rendering for the final selection (order-independent block comparison).
      const finalTracks = (await api.tracks()).tracks;
      const byIdMap = new Map(finalTracks.map((t) => [t.id, t]));
      expect(byIdMap.get(pendingCopy.id)?.status).toBe('published');
      expect(byIdMap.get(pendingTranscode.id)?.status).toBe('published');
      expect(byIdMap.get(withdrawn.id)?.status).toBe('withdrawn');
      expect(byIdMap.get(published.id)?.status).toBe('published');
      // failA was unpublished + source invalid: removed by the publish verification rule.
      expect(byIdMap.has(failA.id)).toBe(false);
      // failB was unchecked for this print only; entry remains.
      expect(byIdMap.get(failB.id)?.status).toBe('unpublished');

      const expectedSelection = [published.id, withdrawn.id, pendingCopy.id, pendingTranscode.id];
      const serverRender = await api.renderPrint(expectedSelection);
      // Section headers attach to the first item of each section; the UI renders
      // in library order while expectedSelection is another valid order, so
      // compare item blocks with headers stripped and assert headers separately.
      const stripSectionHeader = (block: string) => block.replace(/^(今日歌单|最近这些歌已经过期了)：\n/, '');
      const blocks = text.split('\n\n').map((b) => stripSectionHeader(b.trim())).sort();
      const serverBlocks = serverRender.text
        .split('\n\n')
        .map((b: string) => stripSectionHeader(b.trim()))
        .sort();
      expect(blocks).toEqual(serverBlocks);
      expect(blocks).toHaveLength(4);
      const rawBlocks = text.split('\n\n').map((b) => b.trim());
      // Missing titles print the source filename (no extension, no directory path).
      expect(text).toContain('long_tone - ');
      expect(text).toContain('unsupported_tone - ');
      expect(text).not.toMatch(/\/fixtures\/|\.flac|\.aiff/);
      expect(text).toContain('今日歌单：');
      expect(text).toContain('最近这些歌已经过期了：');

      // Withdrawn track still prints as 已撤回 with its original URL.
      const withdrawnBlock = blocks.find((b) => b.includes(EXPECTED.singleSongTitle))!;
      expect(text).toContain('最近这些歌已经过期了：');
      expect(withdrawnBlock).toContain(`链接：http://127.0.0.1:1931/s/${byIdMap.get(withdrawn.id)!.short_hash}`);
      const publishedBlock = blocks.find((b) => b.includes(EXPECTED.taggedMp3Title))!;
      expect(publishedBlock).toContain(`链接：http://127.0.0.1:1931/s/${published.short_hash}`);
      expect(rawBlocks.some((b) => b.startsWith('今日歌单：'))).toBe(true);
      expect(rawBlocks.some((b) => b.startsWith('最近这些歌已经过期了：'))).toBe(true);
      expect(text).not.toContain(EXPECTED.failATitle);
      expect(text).not.toContain(EXPECTED.failBTitle);
      expect(serverRender.language).toBe('zh-CN');

      // Copy button copies the exact server text.
      await byId(page, 'print-copy').click();
      await expect(page.locator('[data-testid="toast"]').filter({ hasText: /复制|copied|copy/i }).first()).toBeVisible({ timeout: 10_000 });
      const clip = await page.evaluate(() => navigator.clipboard.readText());
      expect(clip).toBe(text);

      // Snapshot does not mutate when library statuses change later.
      await api.withdraw(published.id);
      await page.waitForTimeout(600);
      expect((await printTextEl.textContent()) ?? '').toBe(text);
      // Restore for later specs.
      await api.restore(published.id);
      expect(pageErrors, 'no uncaught page errors').toEqual([]);
    } finally {
      restoreSource(FIX.failA, failABytes);
      restoreSource(FIX.failB, failBBytes);
    }
  });

  test('stopping the print when publishing fails keeps the selection page without rendering a sheet', async ({ page }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    const published = await ensurePublished(api, FIX.taggedMp3);
    const doomedPath = makeEphemeralMp3('stop_failure.mp3', 311, '停止打印失败曲目 Stop Fail');
    const doomed = await ensureTrack(api, doomedPath);
    expect(doomed.status).toBe('unpublished');
    removeSource(doomedPath);

    await gotoLibrary(page);
    await page.reload();
    await selectTracks(page, [published.id, doomed.id]);
    await byId(page, 'batch-print').click();
    await expect(byId(page, 'print-page')).toBeVisible({ timeout: 15_000 });
    const doomedItem = page.locator(`[data-testid="print-item"][data-track-id="${doomed.id}"]`);
    await expect(doomedItem.getByTestId('print-publish-checkbox')).toBeChecked();

    await byId(page, 'print-start').click();
    const failedPanel = byId(page, 'print-failed-panel');
    await expect(failedPanel).toBeVisible({ timeout: 90_000 });
    await expect(failedPanel).toContainText('停止打印失败曲目 Stop Fail');
    await byId(page, 'print-stop').click();

    // Still on the print page, no rendered sheet.
    await expect(byId(page, 'print-page')).toBeVisible();
    await page.waitForTimeout(500);
    await expect(byId(page, 'print-sheet')).toHaveCount(0);
    await expect(byId(page, 'print-text')).toHaveCount(0);
    // The failing unpublished+invalid entry is removed by the backend publish rule;
    // the published track is untouched and still streamable.
    await expect.poll(async () => (await api.tracks()).tracks.some((t) => t.id === doomed.id)).toBe(false);
    const survived = await api.track(published.id);
    expect(survived.status).toBe('published');
    expect((await page.request.get(`/s/${survived.short_hash}`)).status()).toBe(200);
  });
});