import path from 'node:path';
import { test, expect } from '../helpers/test';
import type { Track } from '../helpers/api';
import { FIX, FIXTURES_DIR, EXTRA_DIR, EXPECTED } from '../helpers/paths';
import {
  bootstrapAuth,
  byId,
  clientFor,
  gotoLibrary,
  rowById,
  selectTracks,
  tid,
  waitForToast,
} from '../helpers/ui';
import { ensureScanned, ensureTrack } from '../helpers/state';
import { trackPlay, waitPlaybackAdvanced } from '../helpers/flows';

const collator = new Intl.Collator('zh-CN', { sensitivity: 'base', numeric: true });
const titleOf = (track: Track) =>
  (track.metadata.title || '').trim() ||
  (track.source_path.replace(/\\/g, '/').split('/').pop() || '').replace(/\.[^.]+$/, '');
const byTitle = (a: Track, b: Track) => collator.compare(titleOf(a), titleOf(b)) || a.id - b.id;
const durationOf = (track: Track) => track.duration_seconds ?? track.metadata.duration_seconds ?? -1;

test.describe('02 library: scan/add, search/filter/sort, multi-select, preview player', () => {
  test.beforeEach(async ({ page }) => {
    await bootstrapAuth(page);
    await gotoLibrary(page);
  });

  test('scanning the fixture folder adds unique audio, reports duplicates/corrupt, covers load, single add works', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    const before = await api.tracks();
    expect(before.tracks.length, 'fresh library before scanning').toBe(0);

    // Empty state shows the big call to action.
    await expect(byId(page, 'library-empty')).toBeVisible();
    await expect(byId(page, 'scan-folder-button')).toBeVisible();

    // --- folder scan through the scan modal + nested browse modal ---
    await byId(page, 'scan-folder-button').click();
    const scanModal = byId(page, 'scan-modal');
    await expect(scanModal).toBeVisible();
    await scanModal.getByTestId('scan-browse').click();
    const browse = byId(page, 'browse-modal');
    await expect(browse).toBeVisible();
    await expect(browse.locator('[data-testid="browse-entry"]').first()).toBeVisible();
    const pathInput = byId(page, 'browse-path-input');
    await pathInput.fill(FIXTURES_DIR);
    await byId(page, 'browse-go').click();
    await expect(browse).toContainText('tagged_tone.mp3');
    await byId(page, 'browse-confirm').click();
    await expect(browse).toBeHidden();
    await expect(scanModal).toBeVisible();
    await expect(byId(page, 'scan-path-input')).toHaveValue(FIXTURES_DIR);
    await byId(page, 'scan-submit').click();
    await expect(scanModal).toBeHidden({ timeout: 20_000 });
    await waitForToast(page, /扫描|scan|跳过|skipped/i, 20_000);
    await expect(page.locator(tid('track-row'))).toHaveCount(6, { timeout: 20_000 });

    // Duplicate content (tone_copy.mp3) and corrupt.mp3 are skipped; unique files added.
    const afterScan = await api.tracks();
    expect(afterScan.tracks).toHaveLength(6);
    expect(afterScan.counts.unpublished).toBe(6);
    const sources = afterScan.tracks.map((t) => path.basename(t.source_path)).sort();
    expect(sources).toEqual(
      ['long_tone.flac', 'long_tone.mp3', 'tagged_tone.flac', 'tagged_tone.mp3', 'untagged_tone.wav', 'unsupported_tone.aiff'].sort(),
    );
    expect(sources).not.toContain('tone_copy.mp3');
    await expect(page.getByText(EXPECTED.taggedMp3Title).first()).toBeVisible();
    await expect(page.getByText(EXPECTED.taggedFlacTitle).first()).toBeVisible();

    // Embedded covers are present and served with an image content type.
    const mp3 = afterScan.tracks.find((t) => t.source_path === FIX.taggedMp3)!;
    const flac = afterScan.tracks.find((t) => t.source_path === FIX.taggedFlac)!;
    expect(mp3.has_cover).toBe(true);
    expect(flac.has_cover).toBe(true);
    const cover = await page.request.get(mp3.cover_url!);
    expect(cover.status()).toBe(200);
    expect(cover.headers()['content-type']).toMatch(/^image\//);

    // Scanning again adds nothing (idempotent) and does not duplicate rows.
    const rescan = await api.scanFolder(FIXTURES_DIR);
    expect(rescan.added_count).toBe(0);
    expect(rescan.skipped_count).toBeGreaterThanOrEqual(2);
    expect((await api.tracks()).tracks).toHaveLength(6);

    // --- single-file add through the add-track modal + nested browse modal ---
    await byId(page, 'add-track-button').click();
    const addModal = byId(page, 'add-track-modal');
    await expect(addModal).toBeVisible();
    await addModal.getByTestId('add-track-browse').click();
    const browse2 = byId(page, 'browse-modal');
    await expect(browse2).toBeVisible();
    const filesMode = byId(page, 'browse-mode-files');
    if (await filesMode.isVisible().catch(() => false)) await filesMode.click();
    await expect(browse2.locator('[data-testid="browse-entry"]').first()).toBeVisible();
    const inp = byId(page, 'browse-path-input');
    await inp.fill(EXTRA_DIR);
    await byId(page, 'browse-go').click();
    await expect(browse2).toContainText('single_song.mp3');
    await page.locator(`[data-testid="browse-entry"][data-path="${FIX.singleSong}"]`).click();
    await byId(page, 'browse-confirm').click();
    await expect(browse2).toBeHidden();
    await expect(addModal).toBeVisible();
    await expect(byId(page, 'add-track-path-input')).toHaveValue(FIX.singleSong);
    await byId(page, 'add-track-submit').click();
    await expect(addModal).toBeHidden({ timeout: 15_000 });
    await waitForToast(page, /添加|added|曲库/i, 15_000);
    await expect(page.locator(tid('track-row'))).toHaveCount(7, { timeout: 15_000 });
    await expect(page.getByText(EXPECTED.singleSongTitle).first()).toBeVisible();

    const all = await api.tracks();
    expect(all.tracks).toHaveLength(7);
    expect(all.tracks.find((t) => t.source_path === FIX.singleSong)?.status).toBe('unpublished');
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });

  test('search, status filter, sort and selection work on the track list', async ({ page }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    await ensureTrack(api, FIX.singleSong);
    await page.reload();
    await expect(page.locator(tid('track-row'))).toHaveCount(7);
    const tracks = (await api.tracks()).tracks;
    const byPath = (p: string) => tracks.find((t) => t.source_path === p)!;
    const rowOrder = () =>
      page.locator(tid('track-row')).evaluateAll((els) => els.map((e) => e.getAttribute('data-track-id') ?? ''));

    const expectedAdded = [...tracks]
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || b.id - a.id)
      .map((t) => String(t.id));
    const initialOrder = await rowOrder();
    expect(initialOrder).toEqual(expectedAdded);

    // --- search: title, artist, source path, no results ---
    const search = byId(page, 'search-input');
    await search.fill('Lossless');
    await expect(page.locator(tid('track-row'))).toHaveCount(1);
    await expect(page.locator(tid('track-row')).first()).toContainText(EXPECTED.taggedFlacTitle);
    await search.fill('星野测试');
    await expect(page.locator(tid('track-row'))).toHaveCount(1);
    await expect(page.locator(tid('track-row')).first()).toContainText(EXPECTED.taggedMp3Title);
    await search.fill('unsupported_tone');
    await expect(page.locator(tid('track-row'))).toHaveCount(1);
    await expect(page.locator(tid('track-row')).first()).toHaveAttribute('data-track-id', String(byPath(FIX.unsupportedAiff).id));
    await search.fill('zzz-no-such-track-zzz');
    await expect(page.locator(tid('track-row'))).toHaveCount(0);
    await expect(byId(page, 'library-no-results')).toBeVisible();
    await search.fill('');
    await expect(page.locator(tid('track-row'))).toHaveCount(7);

    // --- status filter ---
    for (const status of ['published', 'withdrawn', 'invalid'] as const) {
      await byId(page, `status-filter-${status}`).click();
      await expect(page.locator(tid('track-row'))).toHaveCount(0);
    }
    await byId(page, 'status-filter-unpublished').click();
    await expect(page.locator(tid('track-row'))).toHaveCount(7);
    await byId(page, 'status-filter-all').click();
    await expect(page.locator(tid('track-row'))).toHaveCount(7);

    // --- sorting: duration (longest first), title A-Z, back to date added ---
    const sort = byId(page, 'sort-select');
    const expectedDuration = [...tracks].sort((a, b) => durationOf(b) - durationOf(a) || byTitle(a, b)).map((t) => String(t.id));
    await sort.selectOption('duration');
    await expect.poll(rowOrder).toEqual(expectedDuration);
    expect(expectedDuration).not.toEqual(initialOrder);
    expect(expectedDuration.slice(0, 2).sort()).toEqual(
      [String(byPath(FIX.longFlac).id), String(byPath(FIX.longMp3).id)].sort(),
    );

    const expectedTitle = [...tracks].sort(byTitle).map((t) => String(t.id));
    await sort.selectOption('title');
    await expect.poll(rowOrder).toEqual(expectedTitle);
    expect(expectedTitle).not.toEqual(expectedDuration);

    await sort.selectOption('added');
    await expect.poll(rowOrder).toEqual(expectedAdded);

    // --- multi-select: select all, clear, select two ---
    const selectAll = byId(page, 'select-all-checkbox');
    await selectAll.click();
    await expect(byId(page, 'batch-bar')).toBeVisible();
    await expect(byId(page, 'batch-bar')).toContainText('7');
    await selectAll.click();
    await expect(byId(page, 'batch-bar')).toBeHidden();

    const mp3 = byPath(FIX.taggedMp3);
    const flac = byPath(FIX.taggedFlac);
    await selectTracks(page, [mp3.id, flac.id]);
    await expect(byId(page, 'batch-bar')).toContainText('2');
    // Deselect one row -> count updates.
    await rowById(page, flac.id).getByTestId('track-checkbox').click();
    await expect(byId(page, 'batch-bar')).toContainText('1');
    await rowById(page, mp3.id).getByTestId('track-checkbox').click();
    await expect(byId(page, 'batch-bar')).toBeHidden();
  });

  test('player plays the queue in displayed order, supports next/prev/pause and disables unsupported previews', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    await ensureTrack(api, FIX.singleSong);
    await page.reload();
    await expect(page.locator(tid('track-row'))).toHaveCount(7);
    const tracks = (await api.tracks()).tracks;
    const mp3 = tracks.find((t) => t.source_path === FIX.taggedMp3)!;
    const aiff = tracks.find((t) => t.source_path === FIX.unsupportedAiff)!;
    expect(mp3.preview_available).toBe(true);
    expect(aiff.preview_available).toBe(false);

    // Preview endpoint honours Range (auth via browser cookies); unsupported preview is 415.
    const rangeRes = await page.request.get(mp3.preview_url!, { headers: { Range: 'bytes=0-99' } });
    expect(rangeRes.status()).toBe(206);
    expect((await rangeRes.body()).length).toBe(100);
    const aiffRes = await page.request.get(`/api/tracks/${aiff.id}/audio`);
    expect(aiffRes.status()).toBe(415);
    expect((await aiffRes.json()).error.code).toBe('preview_unsupported');

    // Play a previewable track and confirm audio actually advances.
    await expect(byId(page, 'player')).toBeVisible();
    await trackPlay(page, mp3.id);
    await expect(byId(page, 'player-title')).toContainText(EXPECTED.taggedMp3Title);
    await waitPlaybackAdvanced(page);

    // Next/prev follow the displayed queue order, skipping non-previewable entries.
    const order = await page.locator(tid('track-row')).evaluateAll((els) => els.map((e) => e.getAttribute('data-track-id') ?? ''));
    const tracksById = new Map(tracks.map((t) => [String(t.id), t]));
    const startIdx = order.indexOf(String(mp3.id));
    const expectedTitle = (t: Track) =>
      (t.metadata.title || '').trim() || t.source_path.replace(/\\/g, '/').split('/').pop()!.replace(/\.[^.]+$/, '') || '未知标题';
    let next: Track | null = null;
    for (let i = startIdx + 1; i < order.length; i++) {
      const t = tracksById.get(order[i])!;
      if (t.preview_available) {
        next = t;
        break;
      }
    }
    let prev: Track | null = null;
    for (let i = startIdx - 1; i >= 0; i--) {
      const t = tracksById.get(order[i])!;
      if (t.preview_available) {
        prev = t;
        break;
      }
    }
    const nextBtn = byId(page, 'player-next');
    const prevBtn = byId(page, 'player-prev');
    if (next) {
      await nextBtn.click();
      await expect(byId(page, 'player-title')).toContainText(expectedTitle(next));
      await prevBtn.click();
      await expect(byId(page, 'player-title')).toContainText(EXPECTED.taggedMp3Title);
    } else {
      expect(prev, 'a previewable neighbour exists in the queue').not.toBeNull();
      await prevBtn.click();
      await expect(byId(page, 'player-title')).toContainText(expectedTitle(prev!));
      await nextBtn.click();
      await expect(byId(page, 'player-title')).toContainText(EXPECTED.taggedMp3Title);
    }
    // Pause toggles the transport control state.
    const playBtn = byId(page, 'player-play');
    const before = await playBtn.getAttribute('aria-label');
    await playBtn.click();
    await expect(playBtn).not.toHaveAttribute('aria-label', before ?? '');
    const paused = await playBtn.getAttribute('aria-label');
    await playBtn.click();
    await expect(playBtn).toHaveAttribute('aria-label', before ?? '');
    expect(paused).not.toBe(before);

    // The aiff track cannot be previewed: its row play affordance is disabled.
    const aiffRow = rowById(page, aiff.id);
    await expect(aiffRow.locator('[data-testid="track-play"]')).toBeDisabled();
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });

  test('playback survives navigating from the library to Print and back', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    await ensureTrack(api, FIX.singleSong);
    await page.reload();
    await expect(page.locator(tid('track-row'))).toHaveCount(7);
    const tracks = (await api.tracks()).tracks;
    const mp3 = tracks.find((t) => t.source_path === FIX.longMp3)!;
    expect(mp3.preview_available).toBe(true);

    await trackPlay(page, mp3.id);
    await waitPlaybackAdvanced(page);
    const playerTitle = ((await byId(page, 'player-title').innerText()) || '').trim();
    expect(playerTitle.length).toBeGreaterThan(0);
    const playingLabel = await byId(page, 'player-play').getAttribute('aria-label');
    expect(playingLabel).toMatch(/暂停|pause/i);

    // Print page and back: the mounted player must keep its current track and audio.
    await byId(page, 'nav-print').click();
    await expect(byId(page, 'print-page')).toBeVisible();
    await page.waitForTimeout(600);
    await expect(byId(page, 'player-title')).toHaveText(playerTitle);
    await byId(page, 'nav-library').click();
    await expect(byId(page, 'library-page')).toBeVisible();
    await expect(page.locator(tid('track-row'))).toHaveCount(7, { timeout: 15_000 });
    await expect(byId(page, 'player-title')).toHaveText(playerTitle);
    await expect(byId(page, 'player-play')).toHaveAttribute('aria-label', playingLabel ?? '');
    await waitPlaybackAdvanced(page);

    // Same for Settings and back.
    await byId(page, 'nav-settings').click();
    await expect(byId(page, 'settings-page')).toBeVisible();
    await byId(page, 'nav-library').click();
    await expect(page.locator(tid('track-row'))).toHaveCount(7, { timeout: 15_000 });
    await expect(byId(page, 'player-title')).toHaveText(playerTitle);
    await expect(byId(page, 'player-play')).toHaveAttribute('aria-label', playingLabel ?? '');
    await waitPlaybackAdvanced(page);
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });

  test('switching search/filter while playing keeps audio and next follows the visible queue', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    await ensureTrack(api, FIX.singleSong);
    await page.reload();
    const tracks = (await api.tracks()).tracks;
    const longTrack = tracks.find((t) => t.source_path === FIX.longMp3)!;
    expect(longTrack.preview_available).toBe(true);
    await expect(rowById(page, longTrack.id)).toBeVisible();

    await trackPlay(page, longTrack.id);
    await waitPlaybackAdvanced(page);
    const playerTitle = ((await byId(page, 'player-title').innerText()) || '').trim();
    const playingLabel = await byId(page, 'player-play').getAttribute('aria-label');
    expect(playingLabel).toMatch(/暂停|pause/i);

    // Search excludes the current track -> playback continues, row hidden.
    await byId(page, 'search-input').fill('Lossless');
    await expect(page.locator(tid('track-row'))).toHaveCount(1);
    await expect(rowById(page, longTrack.id)).toHaveCount(0);
    await expect(byId(page, 'player-title')).toHaveText(playerTitle);
    await expect(byId(page, 'player-play')).toHaveAttribute('aria-label', playingLabel ?? '');
    await waitPlaybackAdvanced(page);

    // Status filter leaves an empty visible list -> still playing.
    await byId(page, 'status-filter-withdrawn').click();
    await expect(page.locator(tid('track-row'))).toHaveCount(0);
    await expect(byId(page, 'player-title')).toHaveText(playerTitle);
    await expect(byId(page, 'player-play')).toHaveAttribute('aria-label', playingLabel ?? '');
    await waitPlaybackAdvanced(page);

    // Clearing filters brings the row back without restarting playback.
    await byId(page, 'status-filter-all').click();
    await byId(page, 'search-input').fill('');
    await expect(rowById(page, longTrack.id)).toBeVisible();
    await expect(byId(page, 'player-title')).toHaveText(playerTitle);
    await expect(byId(page, 'player-play')).toHaveAttribute('aria-label', playingLabel ?? '');
    await waitPlaybackAdvanced(page);

    // Next while the current track is filtered out starts from the visible queue.
    await byId(page, 'search-input').fill('Lossless');
    await expect(page.locator(tid('track-row'))).toHaveCount(1);
    await byId(page, 'player-next').click();
    await expect(byId(page, 'player-title')).toContainText(EXPECTED.taggedFlacTitle);
    await waitPlaybackAdvanced(page);
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });

  test('tracks without a title show the source file name in muted italic, including the deck', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    await ensureScanned(api);
    await page.reload();
    const tracks = (await api.tracks()).tracks;
    const untagged = tracks.find((t) => t.source_path === FIX.untaggedWav)!;
    expect(untagged.metadata.title).toBe('');
    const row = rowById(page, untagged.id);
    await expect(row).toBeVisible();
    const fallback = row.locator('.row-title__empty');
    await expect(fallback).toHaveText('untagged_tone');
    await expect(row.locator('.row-title')).not.toContainText(/未知标题|Untitled/);
    const style = await fallback.evaluate((el) => {
      const cs = getComputedStyle(el);
      return { fontStyle: cs.fontStyle, color: cs.color };
    });
    expect(style.fontStyle).toBe('italic');
    expect(style.color).not.toBe('');

    await trackPlay(page, untagged.id);
    await expect(byId(page, 'player-title')).toHaveText('untagged_tone');
    await expect(byId(page, 'player-title')).toHaveClass(/title-fallback/);
    const deckStyle = await byId(page, 'player-title').evaluate((el) => getComputedStyle(el).fontStyle);
    expect(deckStyle).toBe('italic');
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });
});