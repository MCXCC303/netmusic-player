import fs from 'node:fs';
import path from 'node:path';
import { test, expect } from '../helpers/test';
import { ADMIN_PASSWORD, BASE_URL, EXTRA_DIR, FIX, ROOT, RUNTIME_DIR, SCREENSHOTS_DIR } from '../helpers/paths';
import {
  bootstrapAuth,
  byId,
  clientFor,
  selectTracks,
  waitSettled,
} from '../helpers/ui';
import { ensureProgressLong, ensureTrack } from '../helpers/state';
import { trackPlay, waitPlaybackAdvanced } from '../helpers/flows';
import type { ApiClient } from '../helpers/api';

test.use({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
test.describe.configure({ mode: 'serial' });

const SHOTS_MUSIC = path.join(RUNTIME_DIR, 'shots-music');

async function dismissToasts(page: any): Promise<void> {
  for (let i = 0; i < 10; i++) {
    const toasts = page.locator('[data-testid="toast"]');
    if ((await toasts.count()) === 0) return;
    await toasts.first().locator('.toast__close').click().catch(() => {});
    await page.waitForTimeout(120);
  }
  await expect(page.locator('[data-testid="toast"]')).toHaveCount(0, { timeout: 5000 }).catch(() => {});
}

async function capture(page: any, name: string, opts: { cleanToasts?: boolean } = {}): Promise<void> {
  if (opts.cleanToasts !== false) await dismissToasts(page);
  await page.evaluate(async () => {
    try {
      await (document as any).fonts?.ready;
    } catch {}
  });
  await page.waitForFunction(() => Array.from(document.images).every((img) => img.complete)).catch(() => {});
  await page.waitForTimeout(550);
  await page.screenshot({ path: path.join(SCREENSHOTS_DIR, name), fullPage: false, animations: 'disabled' });
}

async function waitRows(page: any, count: number): Promise<void> {
  await expect(page.locator('[data-testid="track-row"]')).toHaveCount(count, { timeout: 20_000 });
}

async function sortByStatus(page: any): Promise<void> {
  await byId(page, 'sort-select').selectOption('status');
  await page.waitForTimeout(150);
}

async function seedDemoLibrary(api: ApiClient, page: any): Promise<Record<string, number>> {
  const manifestPath = path.join(ROOT, 'demo', 'manifest.json');
  const musicDir = path.join(ROOT, 'demo', 'music');
  if (!fs.existsSync(manifestPath) || !fs.existsSync(musicDir)) {
    throw new Error('demo assets missing (demo/manifest.json + demo/music) - run tools/prepare_demo.py');
  }
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  // Work on a private copy so the source-invalid step never mutates demo/music.
  fs.rmSync(SHOTS_MUSIC, { recursive: true, force: true });
  fs.cpSync(musicDir, SHOTS_MUSIC, { recursive: true });

  await api.scanFolder(SHOTS_MUSIC);
  const tracks = (await api.tracks()).tracks;
  const byStem = (stem: string) => {
    const track = tracks.find((t) => path.basename(t.source_path, path.extname(t.source_path)) === stem);
    if (!track) throw new Error(`demo track missing after scan: ${stem}`);
    return track;
  };
  const publishedIds: number[] = manifest.seed_plan.published.map((stem: string) => byStem(stem).id);
  const withdrawnIds: number[] = manifest.seed_plan.withdrawn.map((stem: string) => byStem(stem).id);

  const job = await api.publishAndWait([...publishedIds, ...withdrawnIds], undefined, 120_000);
  expect(job.success_count, `seed publish ${JSON.stringify(job.items.filter((i) => i.status !== 'success'))}`).toBe(
    publishedIds.length + withdrawnIds.length,
  );
  for (const id of withdrawnIds) await api.withdraw(id);

  // One published entry becomes source-invalid (mutate only the private copy).
  const invalidStem: string = manifest.seed_plan.source_invalid_after_publish[0];
  const invalidTrack = byStem(invalidStem);
  fs.appendFileSync(invalidTrack.source_path, '\n# e2e source-invalid mutation\n');
  await api.checkSources();

  const counts = (await api.tracks()).counts;
  expect(counts.all).toBe(manifest.track_count);
  expect(counts.published).toBe(manifest.seed_plan.expected_counts_after_seed.published);
  expect(counts.withdrawn).toBe(manifest.seed_plan.expected_counts_after_seed.withdrawn);
  expect(counts.unpublished).toBe(manifest.seed_plan.expected_counts_after_seed.unpublished);
  expect(counts.source_invalid).toBe(1);

  const ids: Record<string, number> = {};
  for (const entry of manifest.tracks as { id: string }[]) ids[entry.id] = byStem(entry.id).id;
  return ids;
}

test.describe('@shots visual QA screenshots', () => {
  test('capture the full visual set from a fresh server seeded with the demo library', async ({ page, browser, pageErrors }) => {
    test.setTimeout(300_000);
    const session = await (await page.request.get('/api/auth/session')).json();
    test.skip(session.initialized, 'screenshots require a fresh uninitialized server; run "npm run shots"');

    fs.mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    for (const f of fs.readdirSync(SCREENSHOTS_DIR)) {
      if (f.endsWith('.png')) fs.rmSync(path.join(SCREENSHOTS_DIR, f));
    }

    // ---------- 1. first-run setup ----------
    await page.goto('/admin/');
    await expect(byId(page, 'setup-password')).toBeVisible();
    await capture(page, 'setup.png');

    await byId(page, 'setup-password').fill(ADMIN_PASSWORD);
    await byId(page, 'setup-confirm').fill(ADMIN_PASSWORD);
    await byId(page, 'setup-submit').click();
    await expect(byId(page, 'library-page')).toBeVisible();

    // ---------- 2. login ----------
    await byId(page, 'nav-settings').click();
    await expect(byId(page, 'settings-page')).toBeVisible();
    await byId(page, 'logout-button').click();
    await expect(byId(page, 'login-password')).toBeVisible();
    await dismissToasts(page);
    await capture(page, 'login.png');
    await page.getByTestId('login-password').fill(ADMIN_PASSWORD);
    await page.getByTestId('login-submit').click();
    await expect(byId(page, 'nav-library')).toBeVisible();
    if (!(await byId(page, 'library-page').isVisible().catch(() => false))) {
      await byId(page, 'nav-library').click();
    }
    await expect(byId(page, 'library-page')).toBeVisible();

    // ---------- seed the curated demo library (16 real tracks, 10/3/3 + 1 invalid) ----------
    const api = await clientFor(page);
    await api.updateSettings({ ui: { language: 'zh-CN', theme: 'light' } });
    const ids = await seedDemoLibrary(api, page);
    await page.reload();
    await expect(byId(page, 'library-page')).toBeVisible();
    await waitRows(page, 16);
    await sortByStatus(page);
    await dismissToasts(page);

    // ---------- 3. library light ----------
    await waitSettled(page, 650);
    await capture(page, 'library-light.png');

    // ---------- 4. player state (real cover spinning on the pressing deck) ----------
    const deathId = ids['01_c418_death'];
    await trackPlay(page, deathId);
    await expect(byId(page, 'player-title')).toHaveText('Death', { timeout: 10_000 });
    await waitPlaybackAdvanced(page);
    await page.waitForTimeout(1300);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(350);
    await capture(page, 'player-state.png');

    // ---------- 5. library dark ----------
    await api.updateSettings({ ui: { language: 'zh-CN', theme: 'dark' } });
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect(byId(page, 'library-page')).toBeVisible();
    await waitRows(page, 16);
    await sortByStatus(page);
    await waitSettled(page, 650);
    await capture(page, 'library-dark.png');

    // ---------- 6. settings light + dark ----------
    await api.updateSettings({ ui: { language: 'zh-CN', theme: 'light' } });
    await page.goto('/admin/settings');
    await expect(byId(page, 'settings-page')).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await page.evaluate(() => window.scrollTo(0, 0));
    await capture(page, 'settings-light.png');
    await byId(page, 'theme-dark').click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect.poll(async () => (await api.getSettings()).config.ui.theme, { timeout: 10_000 }).toBe('dark');
    // Frame the print template + language/theme section for the dark settings shot.
    await page.evaluate(() => {
      const el = document.querySelector('[data-testid="template-editor-published"]');
      if (!el) return;
      const rect = el.getBoundingClientRect();
      window.scrollTo(0, Math.max(0, window.scrollY + rect.top - 185));
    });
    await waitSettled(page, 500);
    await capture(page, 'settings-dark.png');

    // ---------- 7. print sheet (dark surround, cream paper, withdrawn + published) ----------
    await byId(page, 'nav-library').click();
    await expect(byId(page, 'library-page')).toBeVisible();
    await page.reload();
    await waitRows(page, 16);
    await sortByStatus(page);
    const printIds = [
      ids['01_c418_death'],
      ids['02_c418_wet_hands'],
      ids['03_lena_raine_creator_music_box'],
      ids['07_niunao_mi_osouji_sono_1'],
      ids['08_mirera_in_sorrow_and_pains'],
    ];
    await selectTracks(page, printIds);
    await byId(page, 'batch-print').click();
    await expect(byId(page, 'print-page')).toBeVisible({ timeout: 15_000 });
    await byId(page, 'print-start').click();
    await expect(byId(page, 'print-sheet')).toBeVisible({ timeout: 30_000 });
    const printText = await byId(page, 'print-text').textContent();
    expect(printText).toContain('Death');
    expect(printText).toContain('In Sorrow And Pains');
    expect(printText).toContain('今日歌单：');
    expect(printText).toContain('最近这些歌已经过期了：');
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
    await capture(page, 'print-sheet.png');

    // ---------- 8. mobile library (clean auth via API, no toast) ----------
    await api.updateSettings({ ui: { language: 'zh-CN', theme: 'light' } });
    const mobileCtx = await browser.newContext({
      baseURL: BASE_URL,
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 2,
      isMobile: true,
      hasTouch: true,
      locale: 'zh-CN',
    });
    const mpage = await mobileCtx.newPage();
    await bootstrapAuth(mpage, ADMIN_PASSWORD);
    await mpage.goto('/admin/');
    await expect(mpage.getByTestId('library-page')).toBeVisible();
    await waitRows(mpage, 16);
    await sortByStatus(mpage);
    await mpage.waitForFunction(() => Array.from(document.images).every((img) => img.complete)).catch(() => {});
    await mpage.evaluate(() => window.scrollTo(0, 0));
    await mpage.waitForTimeout(800);
    await mpage.screenshot({ path: path.join(SCREENSHOTS_DIR, 'mobile-library.png'), fullPage: false, animations: 'disabled' });
    await mobileCtx.close();

    // ---------- 9. live publish progress overlay (slow noise WAVs -> MP3 transcode) ----------
    const prevTranscode = (await api.getSettings()).config.transcode;
    await api.updateSettings({ transcode: { ...prevTranscode, format: 'mp3' } });
    const longWavs = ensureProgressLong(3);
    const wavIds: number[] = [];
    for (const wavPath of longWavs) wavIds.push((await ensureTrack(api, wavPath)).id);
    try {
      await page.goto('/admin/');
      await expect(byId(page, 'library-page')).toBeVisible();
      await page.reload();
      await waitRows(page, 19);
      await selectTracks(page, wavIds);
      await byId(page, 'batch-publish').click();
      await expect(byId(page, 'publish-confirm')).toBeVisible();
      await byId(page, 'publish-start').click();
      const overlay = byId(page, 'job-overlay');
      await expect(overlay).toBeVisible();
      await expect(overlay).toHaveAttribute('data-job-status', 'running');
      await expect
        .poll(
          async () =>
            page.locator('[data-testid="job-item"]').evaluateAll((els) =>
              els.some((e) => e.getAttribute('data-status') === 'running'),
            ),
          { timeout: 10_000 },
        )
        .toBe(true);
      await capture(page, 'publish-progress.png', { cleanToasts: false });
      await expect(overlay).toHaveAttribute('data-job-status', 'completed', { timeout: 90_000 });
      const doneBtn = byId(page, 'job-done');
      if (await doneBtn.isVisible().catch(() => false)) await doneBtn.click();
      else if (await byId(page, 'job-close').isVisible().catch(() => false)) await byId(page, 'job-close').click();
      await expect(overlay).toBeHidden();
    } finally {
      await api.updateSettings({ transcode: prevTranscode }).catch(() => {});
    }

    // Cleanup: remove the private demo copy (publish/withdraw leave sources untouched).
    fs.rmSync(SHOTS_MUSIC, { recursive: true, force: true });
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });
});
