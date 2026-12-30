import fs from 'node:fs';
import path from 'node:path';
import { test, expect } from '../helpers/test';
import type { Track } from '../helpers/api';
import { DATA_DIR, FIX, FIXTURES_DIR, EXPECTED } from '../helpers/paths';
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
  ensureProgressLong,
  ensurePublished,
  ensureScanned,
  ensureTrack,
  ensureUnpublished,
} from '../helpers/state';

test.describe('03 publishing: confirm dialog, progress overlay, /s/ streaming semantics, cancel', () => {
  test.beforeEach(async ({ page }) => {
    await bootstrapAuth(page);
    await gotoLibrary(page);
  });

  test('batch publish of copy + transcode items: confirm list, live overlay, success, and /s/ 200/206/416/405/404', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    const mp3 = await ensureUnpublished(api, FIX.taggedMp3);
    const flac = await ensureUnpublished(api, FIX.taggedFlac);
    const wav = await ensureUnpublished(api, FIX.untaggedWav);
    expect(mp3.publish_mode).toBe('copy');
    expect(flac.publish_mode).toBe('copy');
    expect(wav.publish_mode).toBe('transcode');

    await page.reload();
    await expect(rowById(page, wav.id)).toBeVisible();
    await selectTracks(page, [mp3.id, flac.id, wav.id]);
    await byId(page, 'batch-publish').click();

    // Confirmation lists the selected tracks and flags transcode-needed items.
    const dialog = byId(page, 'publish-confirm');
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText(EXPECTED.taggedMp3Title);
    await expect(dialog).toContainText(EXPECTED.taggedFlacTitle);
    await expect(dialog).toContainText(/untagged|未知标题|未命名|untitled/i);
    await expect(dialog).toContainText(/转码|transcode/i);
    const confirmItems = dialog.locator('[data-testid="publish-confirm-item"]');
    await expect(confirmItems).toHaveCount(3);
    const modeByTrack = new Map(
      await confirmItems.evaluateAll((els) => els.map((e) => [e.getAttribute('data-track-id'), e.getAttribute('data-mode')])),
    );
    expect(modeByTrack.get(String(mp3.id))).toBe('copy');
    expect(modeByTrack.get(String(flac.id))).toBe('copy');
    expect(modeByTrack.get(String(wav.id))).toBe('transcode');

    // Cancel leaves everything unpublished.
    await byId(page, 'publish-cancel').click();
    await expect(dialog).toBeHidden();
    for (const id of [mp3.id, flac.id, wav.id]) {
      expect((await api.track(id)).status).toBe('unpublished');
    }

    // Re-open and confirm -> job overlay appears with a live job id.
    await byId(page, 'batch-publish').click();
    await expect(dialog).toBeVisible();
    await byId(page, 'publish-start').click();
    const overlay = byId(page, 'job-overlay');
    await expect(overlay).toBeVisible();
    const jobId = await overlay.getAttribute('data-job-id');
    expect(jobId, 'overlay exposes job id').toBeTruthy();
    await expect(overlay.locator('[data-testid="job-item"]')).toHaveCount(3);
    await expect(overlay).toHaveAttribute('data-job-status', 'completed', { timeout: 90_000 });
    await expect(overlay).toContainText(/成功|success/i);
    const summary = byId(page, 'job-summary');
    if (await summary.isVisible().catch(() => false)) {
      await expect(summary).toContainText(/3/);
    }
    const close = byId(page, 'job-close');
    if (await close.isVisible().catch(() => false)) {
      await close.click();
      await expect(overlay).toBeHidden();
    }

    // API state: all three published with hashes, correct output formats and durations.
    const job = await api.getJob(jobId!);
    expect(job.status).toBe('completed');
    expect(job.total).toBe(3);
    expect(job.success_count).toBe(3);
    expect(job.failed_count).toBe(0);
    expect(job.cancelled_count).toBe(0);
    const jobByTrack = new Map(job.items.map((i) => [i.track_id, i]));
    expect(jobByTrack.get(wav.id)?.will_transcode).toBe(true);
    expect(jobByTrack.get(mp3.id)?.will_transcode).toBe(false);
    expect(jobByTrack.get(flac.id)?.will_transcode).toBe(false);

    const after = await api.tracks();
    const pMp3 = after.tracks.find((t) => t.id === mp3.id)!;
    const pFlac = after.tracks.find((t) => t.id === flac.id)!;
    const pWav = after.tracks.find((t) => t.id === wav.id)!;
    for (const t of [pMp3, pFlac, pWav]) {
      expect(t.status).toBe('published');
      expect(t.short_hash).toMatch(/^[0-9a-f]{16}$/);
      expect(t.duration_seconds).toBeGreaterThan(0);
      expect(t.public_url).toBe(`http://127.0.0.1:1931/s/${t.short_hash}`);
      expect(jobByTrack.get(t.id)?.short_hash).toBe(t.short_hash);
    }
    expect(pMp3.published_ext).toBe('mp3');
    expect(pFlac.published_ext).toBe('flac');
    expect(pWav.published_ext).toBe('flac'); // default transcode.format
    expect(pWav.publish_mode).toBe('transcode');

    // Published artifacts exist with the recorded names.
    const mp3File = path.join(DATA_DIR, 'published', `${pMp3.short_hash}.${pMp3.published_ext}`);
    const wavFile = path.join(DATA_DIR, 'published', `${pWav.short_hash}.${pWav.published_ext}`);
    expect(fs.existsSync(mp3File)).toBe(true);
    expect(fs.existsSync(wavFile)).toBe(true);
    const size = fs.statSync(mp3File).size;
    expect(size).toBeGreaterThan(1000);
    expect(fs.readdirSync(path.join(DATA_DIR, 'tmp'))).toEqual([]);

    // --- /s/<hash> semantics (public, no auth needed) ---
    const url = `/s/${pMp3.short_hash}`;
    const full = await page.request.get(url);
    expect(full.status()).toBe(200);
    expect(full.headers()['content-type']).toBe('audio/mpeg');
    expect(full.headers()['accept-ranges']).toBe('bytes');
    expect(full.headers()['cache-control']).toBe('no-store');
    expect(full.headers()['content-length']).toBe(String(size));
    const fullBody = await full.body();
    expect(fullBody.length).toBe(size);

    const head = await page.request.head(url);
    expect(head.status()).toBe(200);
    expect(head.headers()['accept-ranges']).toBe('bytes');
    expect(head.headers()['content-length']).toBe(String(size));
    expect(head.headers()['cache-control']).toBe('no-store');
    expect((await head.body()).length).toBe(0);

    const range = await page.request.get(url, { headers: { Range: 'bytes=0-99' } });
    expect(range.status()).toBe(206);
    expect(range.headers()['content-range']).toBe(`bytes 0-99/${size}`);
    expect(range.headers()['content-length']).toBe('100');
    expect(range.headers()['accept-ranges']).toBe('bytes');
    const rangeBody = await range.body();
    expect(rangeBody.length).toBe(100);
    expect(rangeBody.equals(fullBody.subarray(0, 100))).toBe(true);

    const openEnded = await page.request.get(url, { headers: { Range: 'bytes=100-' } });
    expect(openEnded.status()).toBe(206);
    expect(openEnded.headers()['content-range']).toBe(`bytes 100-${size - 1}/${size}`);
    expect((await openEnded.body()).length).toBe(size - 100);

    const suffix = await page.request.get(url, { headers: { Range: 'bytes=-64' } });
    expect(suffix.status()).toBe(206);
    expect(suffix.headers()['content-range']).toBe(`bytes ${size - 64}-${size - 1}/${size}`);
    expect((await suffix.body()).length).toBe(64);

    const unsatisfiable = await page.request.get(url, { headers: { Range: `bytes=${size}-` } });
    expect(unsatisfiable.status()).toBe(416);
    expect(unsatisfiable.headers()['content-range']).toBe(`bytes */${size}`);

    // Method and hash validation.
    for (const method of ['post', 'put', 'delete'] as const) {
      const r = await page.request[method](url);
      expect(r.status(), `${method.toUpperCase()} /s/`).toBe(405);
      expect(r.headers()['allow']).toMatch(/GET/);
      expect(r.headers()['allow']).toMatch(/HEAD/);
    }
    for (const bad of ['not-a-hash', '0'.repeat(16), pMp3.short_hash!.toUpperCase(), pMp3.short_hash!.slice(0, 15)]) {
      const r = await page.request.get(`/s/${bad}`);
      expect(r.status(), `GET /s/${bad}`).toBe(404);
    }

    // UI reflects the published state after refresh (status chip + short hash/URL).
    await page.reload();
    await expect(rowById(page, mp3.id)).toContainText(/已发布|Published/i);
    await expect(rowById(page, wav.id)).toContainText(/已发布|Published/i);
    await expect(rowById(page, mp3.id)).toContainText(pMp3.short_hash!);
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });

  test('cancelling a running publish job terminates the transcode, cleans tmp, and leaves items unpublished', async ({ page }) => {
    const api = await clientFor(page);
    const longWavs = ensureProgressLong(3);
    const slow: Track[] = [];
    for (const wavPath of longWavs) slow.push(await ensureUnpublished(api, wavPath));
    const queued = await ensureUnpublished(api, FIX.singleSong);
    const prevTranscode = (await api.getSettings()).config.transcode;
    // Force MP3 transcode (slower than FLAC) so the job stays observable long enough to cancel.
    await api.updateSettings({ transcode: { ...prevTranscode, format: 'mp3' } });
    const publishedDir = path.join(DATA_DIR, 'published');
    const beforeFiles = fs.existsSync(publishedDir) ? fs.readdirSync(publishedDir).sort() : [];
    try {
      expect((await api.getSettings()).config.transcode.format).toBe('mp3');
      await page.reload();
      await selectTracks(page, [...slow.map((t) => t.id), queued.id]);
      await byId(page, 'batch-publish').click();
      await expect(byId(page, 'publish-confirm')).toBeVisible();
      await byId(page, 'publish-start').click();
      const overlay = byId(page, 'job-overlay');
      await expect(overlay).toBeVisible();
      const jobId = await overlay.getAttribute('data-job-id');
      expect(jobId).toBeTruthy();
      await expect(overlay).toHaveAttribute('data-job-status', 'running');
      const firstItem = overlay.locator('[data-testid="job-item"]').first();
      await expect(firstItem).toHaveAttribute('data-status', /running|queued/i);
      await byId(page, 'job-cancel').click();
      await expect(overlay).toHaveAttribute('data-job-status', 'cancelled', { timeout: 90_000 });
      await expect(overlay).toContainText(/取消|cancel/i);

      const job = await api.getJob(jobId!);
      expect(job.status).toBe('cancelled');
      expect(job.cancelled_count).toBeGreaterThanOrEqual(1);
      expect(job.failed_count).toBe(0);
      expect(job.success_count + job.cancelled_count).toBe(job.total);
      // Every item is either cancelled or an already-completed success (never a half-published state).
      expect(job.items.every((i) => i.status === 'success' || i.status === 'cancelled')).toBe(true);
      let newPublished = 0;
      for (const t of [...slow, queued]) {
        const after = await api.track(t.id);
        const item = job.items.find((i) => i.track_id === t.id);
        if (item?.status === 'success') {
          expect(after.status).toBe('published');
          expect(after.short_hash).toBeTruthy();
          const file = path.join(publishedDir, `${after.short_hash}.${after.published_ext}`);
          expect(fs.existsSync(file)).toBe(true);
          newPublished += 1;
        } else {
          expect(item?.status).toBe('cancelled');
          expect(after.status, `track ${t.id} stays unpublished`).toBe('unpublished');
          expect(after.short_hash).toBeNull();
        }
      }
      // tmp is cleaned and only completed items produced new published artifacts.
      expect(fs.readdirSync(path.join(DATA_DIR, 'tmp'))).toEqual([]);
      const afterFiles = fs.existsSync(publishedDir) ? fs.readdirSync(publishedDir).sort() : [];
      expect(afterFiles.length - beforeFiles.length).toBe(newPublished);
      expect(newPublished).toBe(job.success_count);
    } finally {
      await api.updateSettings({ transcode: prevTranscode }).catch(() => {});
    }
  });
});