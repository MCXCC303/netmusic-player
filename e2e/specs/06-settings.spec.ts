import { test, expect } from '../helpers/test';
import {
  ADMIN_PASSWORD,
  DEFAULT_PUBLISHED_TEMPLATE_TS,
  DEFAULT_WITHDRAWN_TEMPLATE_TS,
  EXPECTED,
  FIX,
} from '../helpers/paths';
import {
  bootstrapAuth,
  byId,
  clientFor,
  waitForToast,
} from '../helpers/ui';
import { ensurePublished, ensureScanned, ensureWithdrawn } from '../helpers/state';

const field = (page: any, name: string) => page.locator(`[data-testid="settings-page"] [name="${name}"]`).first();

test.describe('06 settings: load/save, immediate language & theme, templates, restart banner, validation', () => {
  test.beforeEach(async ({ page }) => {
    await bootstrapAuth(page);
    await page.goto('/admin/settings');
    await expect(byId(page, 'settings-page')).toBeVisible();
  });

  test('defaults load, theme and language apply immediately and persist, dual templates take effect live', async ({ page, pageErrors }) => {
    const api = await clientFor(page);
    const settings = await api.getSettings();
    expect(settings.config.server.listen_port).toBe(1931);
    expect(settings.config.server.listen_host).toBe('127.0.0.1');
    expect(settings.config.retention.days).toBe(30);
    expect(settings.config.source_check.interval_seconds).toBe(300);
    expect(settings.config.transcode).toEqual({ format: 'flac', mp3_bitrate_kbps: 320, flac_sample_rate_hz: 44100, flac_bits_per_sample: 16 });
    expect(settings.config.print).toEqual({
      published_template: DEFAULT_PUBLISHED_TEMPLATE_TS,
      withdrawn_template: DEFAULT_WITHDRAWN_TEMPLATE_TS,
    });
    expect(settings.config.ui).toEqual({ language: 'zh-CN', theme: 'light' });
    expect(settings.runtime.restart_required).toBe(false);
    // Read-only runtime paths are shown.
    await expect(byId(page, 'runtime-config-file')).toContainText('config.toml');
    await expect(byId(page, 'runtime-data-dir')).toContainText('.e2e');

    // Field values match loaded config.
    await expect(field(page, 'server.listen_port')).toHaveValue('1931');
    await expect(field(page, 'retention.days')).toHaveValue('30');
    await expect(field(page, 'transcode.format')).toHaveValue('flac');
    await expect(field(page, 'print.published_template')).toHaveValue(DEFAULT_PUBLISHED_TEMPLATE_TS);
    await expect(field(page, 'print.withdrawn_template')).toHaveValue(DEFAULT_WITHDRAWN_TEMPLATE_TS);

    // --- Theme applies immediately + persists via save ---
    await byId(page, 'theme-dark').click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect.poll(async () => (await api.getSettings()).config.ui.theme, { timeout: 10_000 }).toBe('dark');
    await byId(page, 'theme-light').click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await expect.poll(async () => (await api.getSettings()).config.ui.theme, { timeout: 10_000 }).toBe('light');

    // --- Language applies immediately + persists ---
    const saveLabelBefore = (await byId(page, 'settings-save').textContent()) ?? '';
    await byId(page, 'language-en').click();
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect.poll(async () => (await api.getSettings()).config.ui.language, { timeout: 10_000 }).toBe('en');
    await expect.poll(async () => (await byId(page, 'settings-save').textContent()) ?? '', { timeout: 5000 }).not.toBe(saveLabelBefore);
    const saveLabelEn = (await byId(page, 'settings-save').textContent()) ?? '';
    await byId(page, 'language-zh').click();
    await expect(page.locator('html')).toHaveAttribute('lang', 'zh-CN');
    await expect.poll(async () => (await api.getSettings()).config.ui.language, { timeout: 10_000 }).toBe('zh-CN');
    await expect.poll(async () => (await byId(page, 'settings-save').textContent()) ?? '', { timeout: 5000 }).toBe(saveLabelBefore);
    expect(saveLabelEn).not.toBe(saveLabelBefore);

    // --- Dual template editors: save is immediately effective server-side ---
    await ensureScanned(api);
    const published = await ensurePublished(api, FIX.taggedMp3);
    const withdrawn = await ensureWithdrawn(api, FIX.taggedFlac);
    const pubEditor = field(page, 'print.published_template');
    const wdEditor = field(page, 'print.withdrawn_template');
    const customPub = [
      '<text>',
      '今日歌单：',
      '</text>',
      '<tracks>',
      'CUSTOM {title} | {filename} | {status} | {hash} | {duration} | {duration_seconds} | {unknown}',
      '</tracks>',
      '',
    ].join('\n');
    const customWd = [
      '<text>',
      '最近这些歌已经过期了：',
      '</text>',
      '<tracks>',
      'WD {title} | {status} | {url}',
      '</tracks>',
      '',
    ].join('\n');
    await pubEditor.fill(customPub);
    await wdEditor.fill(customWd);
    await byId(page, 'settings-save').click();
    await waitForToast(page, /保存|saved|成功|success/i);
    await expect.poll(async () => (await api.getSettings()).config.print.published_template, { timeout: 10_000 }).toBe(customPub);
    await expect.poll(async () => (await api.getSettings()).config.print.withdrawn_template, { timeout: 10_000 }).toBe(customWd);
    const secs = published.duration_seconds!;
    const dur = `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;
    const rendered = await api.renderPrint([withdrawn.id, published.id]);
    expect(rendered.text).toBe(
      `今日歌单：\nCUSTOM ${EXPECTED.taggedMp3Title} | tagged_tone | 已发布 | ${published.short_hash} | ${dur} | ${secs} | {unknown}` +
        `\n\n最近这些歌已经过期了：\nWD ${EXPECTED.taggedFlacTitle} | 已撤回 | http://127.0.0.1:1931/s/${withdrawn.short_hash}`,
    );
    expect(rendered.sections.map((s: any) => s.status)).toEqual(['published', 'withdrawn']);
    expect(rendered.sections[0].track_ids).toEqual([published.id]);
    expect(rendered.sections[1].track_ids).toEqual([withdrawn.id]);

    // Status placeholder follows the saved UI language immediately.
    await byId(page, 'language-en').click();
    await expect.poll(async () => (await api.getSettings()).config.ui.language, { timeout: 10_000 }).toBe('en');
    const renderEn = await api.renderPrint([published.id]);
    expect(renderEn.text).toContain('Published');
    expect(renderEn.text).not.toContain('已发布');
    await byId(page, 'language-zh').click();
    await expect.poll(async () => (await api.getSettings()).config.ui.language, { timeout: 10_000 }).toBe('zh-CN');
    const renderZh = await api.renderPrint([published.id]);
    expect(renderZh.text).toContain('已发布');

    // Placeholder chips insert at the caret of the focused editor.
    await pubEditor.fill('');
    await pubEditor.focus();
    await page.locator('[data-testid="template-placeholder"][data-placeholder="title"]').click();
    await expect(pubEditor).toHaveValue('{title}');
    await page.waitForTimeout(150);
    await page.locator('[data-testid="template-placeholder"][data-placeholder="status"]').click();
    await expect(pubEditor).toHaveValue('{title}{status}');
    await wdEditor.fill('');
    await wdEditor.focus();
    await page.locator('[data-testid="template-placeholder"][data-placeholder="filename"]').click();
    await expect(wdEditor).toHaveValue('{filename}');
    await expect(pubEditor).toHaveValue('{title}{status}');

    // Reset each template independently, then save the defaults back.
    await byId(page, 'template-reset-published').click();
    await expect(pubEditor).toHaveValue(DEFAULT_PUBLISHED_TEMPLATE_TS);
    await byId(page, 'template-reset-withdrawn').click();
    await expect(wdEditor).toHaveValue(DEFAULT_WITHDRAWN_TEMPLATE_TS);
    const saveBtn = byId(page, 'settings-save');
    if (await saveBtn.isEnabled().catch(() => false)) {
      await saveBtn.click();
      await waitForToast(page, /保存|saved|成功|success/i).catch(() => {});
    }
    await expect.poll(async () => (await api.getSettings()).config.print, { timeout: 10_000 }).toEqual({
      published_template: DEFAULT_PUBLISHED_TEMPLATE_TS,
      withdrawn_template: DEFAULT_WITHDRAWN_TEMPLATE_TS,
    });
    const restored = await api.renderPrint([published.id]);
    expect(restored.text).toContain('今日歌单：');
    expect(restored.text).toContain(EXPECTED.taggedMp3Title);

    // Unbalanced template tags are rejected client-side with inline feedback.
    await pubEditor.fill('<tracks>{title}');
    await byId(page, 'settings-save').click();
    await expect(
      page.getByTestId('settings-page').getByRole('alert').filter({ hasText: /标签|tag/i }).first(),
    ).toBeVisible({ timeout: 10_000 });
    expect((await api.getSettings()).config.print.published_template).toBe(DEFAULT_PUBLISHED_TEMPLATE_TS);
    await byId(page, 'template-reset-published').click();
    expect(pageErrors, 'no uncaught page errors').toEqual([]);
  });

  test('server field changes show the restart-required banner without rebinding; reverting hides it; validation errors are shown inline', async ({ page }) => {
    const api = await clientFor(page);
    const port = field(page, 'server.listen_port');
    await port.fill('1932');
    await byId(page, 'settings-save').click();
    await waitForToast(page, /保存|saved|成功|success/i);
    const banner = byId(page, 'restart-banner');
    await expect(banner).toBeVisible({ timeout: 10_000 });
    await expect(banner).toHaveAttribute('data-state', 'required');
    await expect(banner).toContainText(/重启|restart/i);
    const s1 = await api.getSettings();
    expect(s1.config.server.listen_port).toBe(1932);
    expect(s1.runtime.restart_required).toBe(true);
    // The running server is still bound to 1931.
    expect((await page.request.get('/api/health')).status()).toBe(200);

    // Revert -> banner disappears and restart_required clears.
    await port.fill('1931');
    await byId(page, 'settings-save').click();
    await waitForToast(page, /保存|saved|成功|success/i);
    await expect(banner).toBeHidden({ timeout: 10_000 });
    const s2 = await api.getSettings();
    expect(s2.runtime.restart_required).toBe(false);

    // Invalid value rejected with inline feedback and no config change.
    const host = field(page, 'server.listen_host');
    await host.fill('');
    await byId(page, 'settings-save').click();
    await expect(
      page.getByTestId('settings-page').getByRole('alert').filter({ hasText: /non-empty|must be|请输入|主机名|不能为空|必填|required/i }).first(),
    ).toBeVisible({ timeout: 10_000 });
    const s3 = await api.getSettings();
    expect(s3.config.server.listen_host).toBe('127.0.0.1');
    await host.fill('127.0.0.1');
    const s4 = await api.getSettings();
    expect(s4.config.server.listen_host).toBe('127.0.0.1');
    expect(s4.runtime.restart_required).toBe(false);
  });
});
