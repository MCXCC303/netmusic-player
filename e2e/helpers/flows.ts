import { expect, Page } from '@playwright/test';
import { byId, rowById } from './ui';

/** Play a track from its library row via the row play affordance (or double-click). */
export async function trackPlay(page: Page, trackId: number): Promise<void> {
  const row = rowById(page, trackId);
  await expect(row).toBeVisible();
  const btn = row.locator('[data-testid="track-play"]').first();
  if (await btn.count()) {
    await btn.click();
    return;
  }
  const ariaBtn = row.getByRole('button', { name: /播放|play/i }).first();
  if (await ariaBtn.count()) {
    await ariaBtn.click();
    return;
  }
  await row.dblclick();
}

/** Wait until the player's transport/time display advances, proving audio is running. */
export async function waitPlaybackAdvanced(page: Page, timeout = 8000): Promise<void> {
  await expect(byId(page, 'player')).toBeVisible();
  const timeEl = byId(page, 'player-time');
  const hasTime = (await timeEl.count()) > 0;
  const snapshot = async () => {
    if (hasTime) return (await timeEl.first().textContent()) ?? '';
    return await page.evaluate(() => {
      const audio = document.querySelector('audio') as HTMLAudioElement | null;
      return audio ? `${audio.currentTime}:${audio.paused}` : '';
    });
  };
  const before = await snapshot();
  await expect.poll(snapshot, { timeout, message: 'playback position should advance' }).not.toBe(before);
}
