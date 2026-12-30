import { expect, Locator, Page } from '@playwright/test';
import { ADMIN_PASSWORD, BASE_URL } from './paths';
import { ApiClient } from './api';

export const tid = (id: string) => `[data-testid="${id}"]`;

export function byId(page: Page, id: string): Locator {
  return page.getByTestId(id);
}

/** Log the browser context in via the real API (CSRF-aware). Works for both
 * uninitialized (creates the admin password) and initialized servers. */
export async function bootstrapAuth(page: Page, password = ADMIN_PASSWORD): Promise<void> {
  const res = await page.request.get('/api/auth/session');
  expect(res.status(), 'session bootstrap').toBe(200);
  const info = await res.json();
  let csrf: string = info.csrf_token;
  const post = async (path: string, data: any) => {
    const r = await page.request.post(path, { data, headers: { 'X-CSRF-Token': csrf } });
    if (!r.ok()) throw new Error(`${path} failed: HTTP ${r.status()} ${await r.text()}`);
    const body = await r.json();
    if (body?.csrf_token) csrf = body.csrf_token;
    return body;
  };
  if (!info.initialized) {
    await post('/api/auth/setup', { password });
  } else if (!info.authenticated) {
    await post('/api/auth/login', { password, remember: false });
  }
}

export async function gotoLibrary(page: Page): Promise<void> {
  await page.goto('/admin/');
  await expect(page.getByTestId('library-page')).toBeVisible();
}

export async function loginViaUi(page: Page, password = ADMIN_PASSWORD, remember = false): Promise<void> {
  await expect(page.getByTestId('login-password')).toBeVisible();
  await page.getByTestId('login-password').fill(password);
  if (remember) {
    await page.locator('label[for="login-remember"]').click();
    await expect(page.getByTestId('login-remember')).toBeChecked();
  }
  await page.getByTestId('login-submit').click();
  await expect(page.getByTestId('nav-library')).toBeVisible();
  if (!(await page.getByTestId('library-page').isVisible().catch(() => false))) {
    await page.getByTestId('nav-library').click();
  }
  await expect(page.getByTestId('library-page')).toBeVisible();
}

export async function logoutViaUi(page: Page): Promise<void> {
  const settingsLink = page.getByTestId('nav-settings');
  if (await settingsLink.isVisible().catch(() => false)) {
    await settingsLink.click();
    await expect(page.getByTestId('settings-page')).toBeVisible();
  } else {
    await page.goto('/admin/settings');
    await expect(page.getByTestId('settings-page')).toBeVisible();
  }
  await page.getByTestId('logout-button').click();
  await expect(page.getByTestId('login-password')).toBeVisible();
}

export async function waitSettled(page: Page, ms = 300): Promise<void> {
  await page.evaluate(async () => {
    try {
      await (document as any).fonts?.ready;
    } catch {}
  });
  await page.waitForTimeout(ms);
}

export function rowById(page: Page, trackId: number): Locator {
  return page.locator(`[data-testid="track-row"][data-track-id="${trackId}"]`);
}

export function rowByText(page: Page, text: string): Locator {
  return page.locator('[data-testid="track-row"]').filter({ hasText: text }).first();
}

export async function selectTracks(page: Page, ids: number[]): Promise<void> {
  for (const id of ids) {
    const row = rowById(page, id);
    await expect(row, `track row ${id}`).toBeVisible();
    const cb = row.getByTestId('track-checkbox');
    await cb.click();
  }
  await expect(page.getByTestId('batch-bar')).toBeVisible();
}

export async function clearSelection(page: Page): Promise<void> {
  const bar = page.getByTestId('batch-bar');
  if (await bar.isVisible().catch(() => false)) {
    const all = page.getByTestId('select-all-checkbox');
    // Toggle select-all on then off is risky; instead click rows already selected or press clear button if present.
    const clear = page.getByTestId('batch-clear');
    if (await clear.isVisible().catch(() => false)) {
      await clear.click();
      return;
    }
    await page.keyboard.press('Escape');
  }
}

export async function confirmDialog(page: Page): Promise<void> {
  const dialog = page.getByTestId('confirm-dialog');
  await expect(dialog).toBeVisible();
  await page.getByTestId('confirm-ok').click();
  await expect(dialog).toBeHidden();
}

export async function cancelDialog(page: Page): Promise<void> {
  const dialog = page.getByTestId('confirm-dialog');
  await expect(dialog).toBeVisible();
  await page.getByTestId('confirm-cancel').click();
  await expect(dialog).toBeHidden();
}

export async function waitForToast(page: Page, pattern: RegExp, timeout = 10_000): Promise<Locator> {
  const toast = page.locator('[data-testid="toast"]').filter({ hasText: pattern }).first();
  await expect(toast).toBeVisible({ timeout });
  return toast;
}

/** Open the browse modal, navigate to a directory, optionally pick a file. */
export async function browseTo(page: Page, dir: string): Promise<Locator> {
  const modal = page.getByTestId('browse-modal');
  await expect(modal).toBeVisible();
  const input = page.getByTestId('browse-path-input');
  await input.fill(dir);
  await input.press('Enter');
  // Breadcrumb / path display should reflect target dir once loaded.
  await expect(modal).toContainText(dir.split('/').filter(Boolean).slice(-1)[0], { timeout: 10_000 });
  return modal;
}

export async function clickRowAction(page: Page, trackId: number, action: string): Promise<void> {
  const row = rowById(page, trackId);
  await expect(row).toBeVisible();
  await row.scrollIntoViewIfNeeded();
  await page.waitForTimeout(250); // let programmatic scroll events settle (menu closes on scroll)
  const camel = action.replace(/-([a-z])/g, (_m, ch: string) => ch.toUpperCase());
  const item = page.getByTestId(`row-action-${action}`).or(page.getByTestId(`row-action-${camel}`)).first();
  const trigger = row.getByTestId('row-actions');
  const menu = page.getByTestId('row-menu');
  let lastError: unknown = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await trigger.click();
    try {
      await expect(menu).toBeVisible({ timeout: 2500 });
      await expect(item).toBeVisible({ timeout: 2000 });
      await item.click();
      return;
    } catch (error) {
      // A late scroll/layout event can dismiss the portal menu; close and retry.
      lastError = error;
      await page.keyboard.press('Escape').catch(() => undefined);
      await page.waitForTimeout(200);
    }
  }
  await expect(item, `row action ${action} (${String(lastError)})`).toBeVisible();
  await item.click();
}
export async function clientFor(page: Page): Promise<ApiClient> {
  const api = new ApiClient(page.request, BASE_URL);
  await api.session();
  return api;
}