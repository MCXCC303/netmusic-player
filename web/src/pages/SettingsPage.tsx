import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  Clock,
  FileText,
  HardDrive,
  Info,
  KeyRound,
  Languages,
  Loader2,
  LogOut,
  Monitor,
  Moon,
  Palette,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Timer,
} from 'lucide-react';
import { api, errorCode, isApiError } from '../lib/api';
import { errorMessage, useI18n, type MessageKey } from '../lib/i18n';
import {
  DEFAULT_PUBLISHED_TEMPLATE,
  DEFAULT_WITHDRAWN_TEMPLATE,
  TEMPLATE_MAX_LENGTH,
  renderTemplatePreview,
  validateTemplateSyntax,
} from '../lib/printTemplate';
import { useSession } from '../lib/session';
import { useToast } from '../lib/toast';
import type {
  ConfigSections,
  Language,
  SettingsPayload,
  SettingsResponse,
  ThemePref,
} from '../lib/types';
import { EmptyState } from '../components/EmptyState';
import { Skeleton } from '../components/Skeleton';

const PLACEHOLDERS = [
  'title',
  'filename',
  'artists',
  'album',
  'album_artist',
  'track_number',
  'disc_number',
  'year',
  'genre',
  'comment',
  'duration',
  'duration_seconds',
  'url',
  'status',
  'hash',
] as const;

type PlaceholderName = (typeof PLACEHOLDERS)[number];

interface FormState {
  listenHost: string;
  listenPort: string;
  publicIp: string;
  retentionDays: string;
  checkInterval: string;
  trFormat: 'mp3' | 'flac';
  mp3Bitrate: string;
  flacSampleRate: string;
  flacBits: '16' | '24';
  publishedTemplate: string;
  withdrawnTemplate: string;
}

const FIELD_KEYS: Record<string, keyof FormState> = {
  'server.listen_host': 'listenHost',
  'server.listen_port': 'listenPort',
  'server.public_ip': 'publicIp',
  'retention.days': 'retentionDays',
  'source_check.interval_seconds': 'checkInterval',
  'transcode.format': 'trFormat',
  'transcode.mp3_bitrate_kbps': 'mp3Bitrate',
  'transcode.flac_sample_rate_hz': 'flacSampleRate',
  'transcode.flac_bits_per_sample': 'flacBits',
  'print.published_template': 'publishedTemplate',
  'print.withdrawn_template': 'withdrawnTemplate',
};

function buildForm(config: ConfigSections): FormState {
  return {
    listenHost: config.server.listen_host,
    listenPort: String(config.server.listen_port),
    publicIp: config.server.public_ip,
    retentionDays: String(config.retention.days),
    checkInterval: String(config.source_check.interval_seconds),
    trFormat: config.transcode.format === 'mp3' ? 'mp3' : 'flac',
    mp3Bitrate: String(config.transcode.mp3_bitrate_kbps),
    flacSampleRate: String(config.transcode.flac_sample_rate_hz),
    flacBits: config.transcode.flac_bits_per_sample === 24 ? '24' : '16',
    publishedTemplate: config.print.published_template,
    withdrawnTemplate: config.print.withdrawn_template,
  };
}

function extractFieldErrors(details: unknown): Record<string, string> | null {
  if (!details || typeof details !== 'object') return null;
  const candidates: unknown[] = [
    details,
    (details as { errors?: unknown }).errors,
    (details as { fields?: unknown }).fields,
    (details as { field_errors?: unknown }).field_errors,
  ];
  for (const candidate of candidates) {
    if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) continue;
    const out: Record<string, string> = {};
    for (const [key, value] of Object.entries(candidate as Record<string, unknown>)) {
      if (typeof value === 'string') out[key] = value;
      else if (Array.isArray(value)) out[key] = value.map((entry) => String(entry)).join(' ');
    }
    if (Object.keys(out).length > 0) return out;
  }
  return null;
}

function buildPreviewSample(
  lang: Language,
  t: (key: MessageKey, vars?: Record<string, string | number>) => string,
  status: 'published' | 'withdrawn',
): Record<string, string> {
  return {
    title: t('settings.previewSampleTitle'),
    filename: 'midnight-runner',
    artists: t('settings.previewSampleArtist'),
    album: t('settings.previewSampleAlbum'),
    album_artist: t('settings.previewSampleArtist'),
    track_number: '3',
    disc_number: '1',
    year: '2026',
    genre: lang === 'en' ? 'Electronic' : '电子',
    comment: '',
    duration: '3:42',
    duration_seconds: '222',
    url: 'http://127.0.0.1:1919/s/1a2b3c4d5e6f7890',
    status: t(status === 'published' ? 'status.published' : 'status.withdrawn'),
    hash: '1a2b3c4d5e6f7890',
  };
}

function Field({
  name,
  label,
  hint,
  error,
  children,
  className,
}: {
  name: string;
  label: string;
  hint?: string;
  error?: string;
  children: React.ReactNode;
  className?: string;
}) {
  const id = 'f-' + name;
  return (
    <div className={'field' + (error ? ' has-error' : '') + (className ? ' ' + className : '')}>
      <label className="field__label" htmlFor={id}>
        {label}
      </label>
      {children}
      {hint ? (
        <p className="field__hint" id={id + '-hint'}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="field__error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function SettingsPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const session = useSession();

  const [saved, setSaved] = useState<SettingsResponse | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formErrors, setFormErrors] = useState<string[]>([]);

  const [curPassword, setCurPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [pwErrors, setPwErrors] = useState<{ current?: string; next?: string; confirm?: string }>({});
  const [pwBusy, setPwBusy] = useState(false);

  const textareaRefs = useRef<Record<'published' | 'withdrawn', HTMLTextAreaElement | null>>({
    published: null,
    withdrawn: null,
  });
  const [activeTemplate, setActiveTemplate] = useState<'published' | 'withdrawn'>('published');

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(false);
    try {
      const res = await api.getSettings();
      setSaved(res);
      setForm(buildForm(res.config));
      setFieldErrors({});
      setFormErrors([]);
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const savedForm = useMemo(() => (saved ? buildForm(saved.config) : null), [saved]);

  const dirty = useMemo(() => {
    if (!form || !savedForm) return false;
    return (
      form.listenHost.trim() !== savedForm.listenHost.trim() ||
      Number(form.listenPort) !== Number(savedForm.listenPort) ||
      form.publicIp.trim() !== savedForm.publicIp.trim() ||
      Number(form.retentionDays) !== Number(savedForm.retentionDays) ||
      Number(form.checkInterval) !== Number(savedForm.checkInterval) ||
      form.trFormat !== savedForm.trFormat ||
      Number(form.mp3Bitrate) !== Number(savedForm.mp3Bitrate) ||
      Number(form.flacSampleRate) !== Number(savedForm.flacSampleRate) ||
      form.flacBits !== savedForm.flacBits ||
      form.publishedTemplate !== savedForm.publishedTemplate ||
      form.withdrawnTemplate !== savedForm.withdrawnTemplate
    );
  }, [form, savedForm]);

  const sectionDirty = useMemo(() => {
    if (!form || !savedForm) {
      return { server: false, retention: false, check: false, transcode: false, template: false };
    }
    return {
      server:
        form.listenHost.trim() !== savedForm.listenHost.trim() ||
        Number(form.listenPort) !== Number(savedForm.listenPort) ||
        form.publicIp.trim() !== savedForm.publicIp.trim(),
      retention: Number(form.retentionDays) !== Number(savedForm.retentionDays),
      check: Number(form.checkInterval) !== Number(savedForm.checkInterval),
      transcode:
        form.trFormat !== savedForm.trFormat ||
        Number(form.mp3Bitrate) !== Number(savedForm.mp3Bitrate) ||
        Number(form.flacSampleRate) !== Number(savedForm.flacSampleRate) ||
        form.flacBits !== savedForm.flacBits,
      template:
        form.publishedTemplate !== savedForm.publishedTemplate ||
        form.withdrawnTemplate !== savedForm.withdrawnTemplate,
    };
  }, [form, savedForm]);

  const update = useCallback(<K extends keyof FormState>(key: K, value: FormState[K], errorKey?: string) => {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
    if (errorKey) {
      setFieldErrors((prev) => {
        if (!(errorKey in prev)) return prev;
        const next = { ...prev };
        delete next[errorKey];
        return next;
      });
    }
  }, []);

  const validateForm = (current: FormState): Record<string, string> => {
    const errors: Record<string, string> = {};
    const host = current.listenHost.trim();
    if (!host || /[\s/]|:\/\//.test(host)) errors['server.listen_host'] = t('settings.err.host');
    const port = current.listenPort.trim();
    if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
      errors['server.listen_port'] = t('settings.err.port');
    }
    const pub = current.publicIp.trim();
    if (!pub || /[\s/]|:\/\//.test(pub)) errors['server.public_ip'] = t('settings.err.host');
    if (!/^\d+$/.test(current.retentionDays.trim())) {
      errors['retention.days'] = t('settings.err.retention');
    }
    const interval = current.checkInterval.trim();
    if (!/^\d+$/.test(interval) || Number(interval) < 1) {
      errors['source_check.interval_seconds'] = t('settings.err.interval');
    }
    const bitrate = current.mp3Bitrate.trim();
    if (!/^\d+$/.test(bitrate) || Number(bitrate) < 32 || Number(bitrate) > 320) {
      errors['transcode.mp3_bitrate_kbps'] = t('settings.err.bitrate');
    }
    const rate = current.flacSampleRate.trim();
    if (!/^\d+$/.test(rate) || Number(rate) < 8000 || Number(rate) > 192000) {
      errors['transcode.flac_sample_rate_hz'] = t('settings.err.sampleRate');
    }
    for (const [value, key] of [
      [current.publishedTemplate, 'print.published_template'],
      [current.withdrawnTemplate, 'print.withdrawn_template'],
    ] as const) {
      if (value.length > TEMPLATE_MAX_LENGTH) {
        errors[key] = t('settings.err.templateLength');
      } else if (validateTemplateSyntax(value)) {
        errors[key] = t('settings.err.templateSyntax');
      }
    }
    return errors;
  };

  const focusFirstError = (errors: Record<string, string>) => {
    const firstKey = Object.keys(errors).find((key) => key in FIELD_KEYS);
    if (!firstKey) return;
    window.setTimeout(() => {
      const el = document.getElementById('f-' + firstKey);
      if (el instanceof HTMLElement) {
        el.focus();
        el.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    }, 20);
  };

  const handleSave = async () => {
    if (!form || !saved || !savedForm || saving) return;
    const errors = validateForm(form);
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      setFormErrors([]);
      toast.error(t('settings.validationErrors'));
      focusFirstError(errors);
      return;
    }
    setSaving(true);
    setFieldErrors({});
    setFormErrors([]);
    const payload: SettingsPayload = {};
    if (sectionDirty.server) {
      payload.server = {
        listen_host: form.listenHost.trim(),
        listen_port: Number(form.listenPort),
        public_ip: form.publicIp.trim(),
      };
    }
    if (sectionDirty.retention) payload.retention = { days: Number(form.retentionDays) };
    if (sectionDirty.check) payload.source_check = { interval_seconds: Number(form.checkInterval) };
    if (sectionDirty.transcode) {
      payload.transcode = {
        format: form.trFormat,
        mp3_bitrate_kbps: Number(form.mp3Bitrate),
        flac_sample_rate_hz: Number(form.flacSampleRate),
        flac_bits_per_sample: form.flacBits === '24' ? 24 : 16,
      };
    }
    if (sectionDirty.template) {
      payload.print = {
        published_template: form.publishedTemplate,
        withdrawn_template: form.withdrawnTemplate,
      };
    }
    if (Object.keys(payload).length === 0) {
      setSaving(false);
      return;
    }
    try {
      const res = await api.putSettings(payload);
      setSaved(res);
      setForm(buildForm(res.config));
      toast.success(t('settings.saved'));
    } catch (error) {
      if (isApiError(error)) {
        const mapped = extractFieldErrors(error.details);
        if (mapped) {
          setFieldErrors(mapped);
          const unmapped = Object.entries(mapped)
            .filter(([key]) => !(key in FIELD_KEYS))
            .map(([, message]) => message);
          setFormErrors(unmapped);
          focusFirstError(mapped);
        }
        toast.error(errorMessage(t, error.code));
      } else {
        toast.error(t('common.networkError'));
      }
    } finally {
      setSaving(false);
    }
  };

  const handleDiscard = () => {
    if (!savedForm) return;
    setForm(savedForm);
    setFieldErrors({});
    setFormErrors([]);
  };

  const handleLanguage = async (next: Language) => {
    if (next === session.language) return;
    try {
      await session.setLanguage(next);
    } catch (error) {
      toast.error(errorMessage(t, errorCode(error)));
    }
  };

  const handleTheme = async (next: ThemePref) => {
    if (next === session.theme) return;
    try {
      await session.setTheme(next);
    } catch (error) {
      toast.error(errorMessage(t, errorCode(error)));
    }
  };

  const insertPlaceholder = (name: PlaceholderName) => {
    if (!form) return;
    const target = activeTemplate;
    const fieldKey = target === 'published' ? 'publishedTemplate' : 'withdrawnTemplate';
    const errorKey = target === 'published' ? 'print.published_template' : 'print.withdrawn_template';
    const currentValue = form[fieldKey];
    const token = '{' + name + '}';
    const el = textareaRefs.current[target];
    const start = el && el.selectionStart !== null ? el.selectionStart : currentValue.length;
    const end = el && el.selectionEnd !== null ? el.selectionEnd : start;
    const nextTemplate = currentValue.slice(0, start) + token + currentValue.slice(end);
    update(fieldKey, nextTemplate, errorKey);
    window.requestAnimationFrame(() => {
      if (!el) return;
      el.focus();
      const pos = start + token.length;
      el.setSelectionRange(pos, pos);
    });
  };

  const resetTemplate = (target: 'published' | 'withdrawn') => {
    if (target === 'published') {
      update('publishedTemplate', DEFAULT_PUBLISHED_TEMPLATE, 'print.published_template');
    } else {
      update('withdrawnTemplate', DEFAULT_WITHDRAWN_TEMPLATE, 'print.withdrawn_template');
    }
    setActiveTemplate(target);
    toast.info(t('settings.templateResetDone'));
  };

  const handlePassword = async (event: React.FormEvent) => {
    event.preventDefault();
    if (pwBusy) return;
    const errors: { current?: string; next?: string; confirm?: string } = {};
    if (!curPassword) errors.current = t('settings.passwordCurrentRequired');
    if (newPassword.length < 8) errors.next = t('settings.passwordTooShort');
    if (newPassword !== confirmPassword) errors.confirm = t('settings.passwordMismatch');
    if (Object.keys(errors).length > 0) {
      setPwErrors(errors);
      return;
    }
    setPwBusy(true);
    setPwErrors({});
    try {
      await session.changePassword(curPassword, newPassword);
      setCurPassword('');
      setNewPassword('');
      setConfirmPassword('');
      toast.success(t('settings.passwordDone'));
    } catch (error) {
      if (isApiError(error)) {
        if (error.code === 'invalid_current_password') {
          setPwErrors({ current: errorMessage(t, error.code) });
        } else if (error.code === 'weak_password') {
          setPwErrors({ next: errorMessage(t, error.code) });
        }
        toast.error(errorMessage(t, error.code));
      } else {
        toast.error(t('common.networkError'));
      }
    } finally {
      setPwBusy(false);
    }
  };

  const handleLogout = async () => {
    try {
      await session.logout();
      toast.info(t('auth.logoutDone'));
    } catch {
      toast.error(t('errors.unknown_error'));
    }
  };

  const restartRequired = saved?.runtime.restart_required ?? false;
  const bindingDirty = Boolean(
    form &&
      savedForm &&
      (form.listenHost.trim() !== savedForm.listenHost.trim() ||
        Number(form.listenPort) !== Number(savedForm.listenPort)),
  );
  const showRestartBanner = restartRequired || bindingDirty;

  const previewPublished = useMemo(
    () =>
      form
        ? renderTemplatePreview(
            form.publishedTemplate,
            buildPreviewSample(lang, t, 'published'),
          )
        : '',
    [form, lang, t],
  );
  const previewWithdrawn = useMemo(
    () =>
      form
        ? renderTemplatePreview(
            form.withdrawnTemplate,
            buildPreviewSample(lang, t, 'withdrawn'),
          )
        : '',
    [form, lang, t],
  );

  const runtime = saved?.runtime ?? null;

  return (
    <section className="page settings-page" data-testid="settings-page">
      <header className="page-head">
        <div className="page-head__main">
          <p className="micro eyebrow">
            <span className="eyebrow__mark" aria-hidden="true" />
            {t('micro.settings')}
          </p>
          <h1 className="page-title">
            {t('settings.title')}
            <span className="page-title__alt">{t('settings.titleAlt')}</span>
          </h1>
          <p className="page-lede">{t('settings.lede')}</p>
        </div>
        <aside className="page-head__side set-version">
          <p className="micro">{t('settings.sectionAccount')}</p>
          <p className="set-version__num mono">{t('settings.version', { version: session.version || '0.1.0' })}</p>
          <p className="set-version__hint mono">midnight-pressing-room</p>
        </aside>
      </header>

      {loading ? (
        <div className="settings-layout">
          <div className="settings-main">
            <div className="set-card">
              <Skeleton className="skeleton--line skeleton--w35" />
              <Skeleton className="skeleton--field" />
              <Skeleton className="skeleton--field" />
              <Skeleton className="skeleton--field" />
            </div>
            <div className="set-card">
              <Skeleton className="skeleton--line skeleton--w40" />
              <Skeleton className="skeleton--paper" />
            </div>
          </div>
          <aside className="settings-side">
            <div className="set-card">
              <Skeleton className="skeleton--line skeleton--w50" />
              <Skeleton className="skeleton--field" />
              <Skeleton className="skeleton--field" />
            </div>
          </aside>
        </div>
      ) : loadError || !form || !saved ? (
        <EmptyState
          tone="error"
          index="ERR"
          icon={<AlertTriangle size={30} />}
          title={t('settings.errorTitle')}
          body={t('settings.errorBody')}
          testId="settings-error"
          action={
            <button type="button" className="btn btn--accent" onClick={() => void load()}>
              <RefreshCw size={15} aria-hidden="true" />
              {t('common.retry')}
            </button>
          }
        />
      ) : (
        <>
          {showRestartBanner ? (
            <div
              className={'restart-banner' + (restartRequired ? ' is-required' : ' is-pending')}
              role="status"
              data-testid="restart-banner"
              data-state={restartRequired ? 'required' : 'pending'}
            >
              <span className="restart-banner__icon" aria-hidden="true">
                <Clock size={18} />
              </span>
              <div>
                <p className="restart-banner__title">{t('settings.restartBannerTitle')}</p>
                <p className="restart-banner__body">
                  {restartRequired ? t('settings.restartBannerBody') : t('settings.restartBannerPending')}
                </p>
              </div>
            </div>
          ) : null}

          {formErrors.length > 0 ? (
            <div className="notice notice--warn" role="alert">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>{formErrors.join(' · ')}</span>
            </div>
          ) : null}

          <div className="settings-layout">
            <div className="settings-main">
              <section className={'set-card' + (sectionDirty.server ? ' is-dirty' : '')}>
                <header className="set-card__head">
                  <span className="set-card__num mono" aria-hidden="true">01</span>
                  <div className="set-card__titles">
                    <p className="micro">SERVER / 服务器</p>
                    <h2 className="section-title">{t('settings.sectionServer')}</h2>
                  </div>
                  <Server size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <div className="field-grid field-grid--3">
                  <Field
                    name="server.listen_host"
                    label={t('settings.field.listenHost')}
                    hint={t('settings.field.listenHostHint')}
                    error={fieldErrors['server.listen_host']}
                  >
                    <input
                      id="f-server.listen_host"
                      name="server.listen_host"
                      data-field="server.listen_host"
                      className={'input input--mono' + (fieldErrors['server.listen_host'] ? ' has-error' : '')}
                      type="text"
                      value={form.listenHost}
                      onChange={(event) => update('listenHost', event.target.value, 'server.listen_host')}
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </Field>
                  <Field
                    name="server.listen_port"
                    label={t('settings.field.listenPort')}
                    hint={t('settings.field.listenPortHint')}
                    error={fieldErrors['server.listen_port']}
                  >
                    <input
                      id="f-server.listen_port"
                      name="server.listen_port"
                      data-field="server.listen_port"
                      className={'input input--mono' + (fieldErrors['server.listen_port'] ? ' has-error' : '')}
                      type="number"
                      inputMode="numeric"
                      min={1}
                      max={65535}
                      value={form.listenPort}
                      onChange={(event) => update('listenPort', event.target.value, 'server.listen_port')}
                    />
                  </Field>
                  <Field
                    name="server.public_ip"
                    label={t('settings.field.publicIp')}
                    hint={t('settings.field.publicIpHint')}
                    error={fieldErrors['server.public_ip']}
                  >
                    <input
                      id="f-server.public_ip"
                      name="server.public_ip"
                      data-field="server.public_ip"
                      className={'input input--mono' + (fieldErrors['server.public_ip'] ? ' has-error' : '')}
                      type="text"
                      value={form.publicIp}
                      onChange={(event) => update('publicIp', event.target.value, 'server.public_ip')}
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </Field>
                </div>
              </section>

              <div className="set-grid">
                <section className={'set-card' + (sectionDirty.retention ? ' is-dirty' : '')}>
                  <header className="set-card__head">
                    <span className="set-card__num mono" aria-hidden="true">02</span>
                    <div className="set-card__titles">
                      <p className="micro">RETENTION / 保留</p>
                      <h2 className="section-title">{t('settings.sectionRetention')}</h2>
                    </div>
                    <Timer size={18} className="set-card__icon" aria-hidden="true" />
                  </header>
                  <Field
                    name="retention.days"
                    label={t('settings.field.retentionDays')}
                    hint={t('settings.field.retentionDaysHint')}
                    error={fieldErrors['retention.days']}
                  >
                    <div className="input-suffix">
                      <input
                        id="f-retention.days"
                        name="retention.days"
                        data-field="retention.days"
                        className={'input input--mono' + (fieldErrors['retention.days'] ? ' has-error' : '')}
                        type="number"
                        inputMode="numeric"
                        min={0}
                        value={form.retentionDays}
                        onChange={(event) => update('retentionDays', event.target.value, 'retention.days')}
                      />
                      <span className="input-suffix__unit micro">{lang === 'en' ? 'DAYS' : '天'}</span>
                    </div>
                  </Field>
                </section>

                <section className={'set-card' + (sectionDirty.check ? ' is-dirty' : '')}>
                  <header className="set-card__head">
                    <span className="set-card__num mono" aria-hidden="true">03</span>
                    <div className="set-card__titles">
                      <p className="micro">SOURCE CHECK / 源检查</p>
                      <h2 className="section-title">{t('settings.sectionCheck')}</h2>
                    </div>
                    <ShieldCheck size={18} className="set-card__icon" aria-hidden="true" />
                  </header>
                  <Field
                    name="source_check.interval_seconds"
                    label={t('settings.field.checkInterval')}
                    hint={t('settings.field.checkIntervalHint')}
                    error={fieldErrors['source_check.interval_seconds']}
                  >
                    <div className="input-suffix">
                      <input
                        id="f-source_check.interval_seconds"
                        name="source_check.interval_seconds"
                        data-field="source_check.interval_seconds"
                        className={'input input--mono' + (fieldErrors['source_check.interval_seconds'] ? ' has-error' : '')}
                        type="number"
                        inputMode="numeric"
                        min={1}
                        value={form.checkInterval}
                        onChange={(event) => update('checkInterval', event.target.value, 'source_check.interval_seconds')}
                      />
                      <span className="input-suffix__unit micro">{lang === 'en' ? 'SEC' : '秒'}</span>
                    </div>
                  </Field>
                </section>
              </div>

              <section className={'set-card' + (sectionDirty.transcode ? ' is-dirty' : '')}>
                <header className="set-card__head">
                  <span className="set-card__num mono" aria-hidden="true">04</span>
                  <div className="set-card__titles">
                    <p className="micro">TRANSCODE / 转码</p>
                    <h2 className="section-title">{t('settings.sectionTranscode')}</h2>
                  </div>
                  <SlidersHorizontal size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <div className="field-grid field-grid--4">
                  <Field
                    name="transcode.format"
                    label={t('settings.field.transcodeFormat')}
                    error={fieldErrors['transcode.format']}
                  >
                    <select
                      id="f-transcode.format"
                      name="transcode.format"
                      data-field="transcode.format"
                      className="input select"
                      value={form.trFormat}
                      onChange={(event) => update('trFormat', event.target.value === 'mp3' ? 'mp3' : 'flac', 'transcode.format')}
                    >
                      <option value="flac">FLAC</option>
                      <option value="mp3">MP3</option>
                    </select>
                  </Field>
                  <Field
                    name="transcode.mp3_bitrate_kbps"
                    label={t('settings.field.mp3Bitrate')}
                    hint={t('settings.field.mp3BitrateHint')}
                    error={fieldErrors['transcode.mp3_bitrate_kbps']}
                    className={form.trFormat === 'mp3' ? 'is-active' : 'is-dim'}
                  >
                    <input
                      id="f-transcode.mp3_bitrate_kbps"
                      name="transcode.mp3_bitrate_kbps"
                      data-field="transcode.mp3_bitrate_kbps"
                      className={'input input--mono' + (fieldErrors['transcode.mp3_bitrate_kbps'] ? ' has-error' : '')}
                      type="number"
                      inputMode="numeric"
                      min={32}
                      max={320}
                      value={form.mp3Bitrate}
                      onChange={(event) => update('mp3Bitrate', event.target.value, 'transcode.mp3_bitrate_kbps')}
                    />
                  </Field>
                  <Field
                    name="transcode.flac_sample_rate_hz"
                    label={t('settings.field.flacSampleRate')}
                    hint={t('settings.field.flacSampleRateHint')}
                    error={fieldErrors['transcode.flac_sample_rate_hz']}
                    className={form.trFormat === 'flac' ? 'is-active' : 'is-dim'}
                  >
                    <input
                      id="f-transcode.flac_sample_rate_hz"
                      name="transcode.flac_sample_rate_hz"
                      data-field="transcode.flac_sample_rate_hz"
                      className={'input input--mono' + (fieldErrors['transcode.flac_sample_rate_hz'] ? ' has-error' : '')}
                      type="number"
                      inputMode="numeric"
                      min={8000}
                      max={192000}
                      value={form.flacSampleRate}
                      onChange={(event) => update('flacSampleRate', event.target.value, 'transcode.flac_sample_rate_hz')}
                    />
                  </Field>
                  <Field
                    name="transcode.flac_bits_per_sample"
                    label={t('settings.field.flacBits')}
                    hint={t('settings.field.flacBitsHint')}
                    error={fieldErrors['transcode.flac_bits_per_sample']}
                    className={form.trFormat === 'flac' ? 'is-active' : 'is-dim'}
                  >
                    <select
                      id="f-transcode.flac_bits_per_sample"
                      name="transcode.flac_bits_per_sample"
                      data-field="transcode.flac_bits_per_sample"
                      className="input select"
                      value={form.flacBits}
                      onChange={(event) => update('flacBits', event.target.value === '24' ? '24' : '16', 'transcode.flac_bits_per_sample')}
                    >
                      <option value="16">16-bit</option>
                      <option value="24">24-bit</option>
                    </select>
                  </Field>
                </div>
              </section>

              <section className={'set-card set-card--template' + (sectionDirty.template ? ' is-dirty' : '')}>
                <header className="set-card__head">
                  <span className="set-card__num mono" aria-hidden="true">05</span>
                  <div className="set-card__titles">
                    <p className="micro">PRINT TEMPLATE / 模板</p>
                    <h2 className="section-title">{t('settings.sectionPrint')}</h2>
                  </div>
                  <FileText size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <div className="tpl-sections">
                  {(['published', 'withdrawn'] as const).map((key) => {
                    const isPublished = key === 'published';
                    const value = isPublished ? form.publishedTemplate : form.withdrawnTemplate;
                    const preview = isPublished ? previewPublished : previewWithdrawn;
                    const errorKey = isPublished ? 'print.published_template' : 'print.withdrawn_template';
                    const fieldError = fieldErrors[errorKey];
                    const labelKey = isPublished ? 'settings.templatePublished' : 'settings.templateWithdrawn';
                    return (
                      <div className="tpl-section" key={key} data-template={key}>
                        <div className="tpl-section__head">
                          <p className="micro">{isPublished ? 'PUBLISHED / 已发布' : 'WITHDRAWN / 已撤回'}</p>
                          <h3 className="section-title">{t(labelKey)}</h3>
                        </div>
                        <div className="tpl-grid">
                          <div className="tpl-editor-col">
                            <Field
                              name={errorKey}
                              label={t(
                                isPublished
                                  ? 'settings.field.templatePublished'
                                  : 'settings.field.templateWithdrawn',
                              )}
                              hint={t('settings.field.templateHint')}
                              error={fieldError}
                            >
                              <textarea
                                ref={(el) => {
                                  textareaRefs.current[key] = el;
                                }}
                                id={'f-' + errorKey}
                                name={errorKey}
                                data-field={errorKey}
                                data-testid={'template-editor-' + key}
                                className={'input textarea tpl-editor mono' + (fieldError ? ' has-error' : '')}
                                value={value}
                                onFocus={() => setActiveTemplate(key)}
                                onChange={(event) =>
                                  update(isPublished ? 'publishedTemplate' : 'withdrawnTemplate', event.target.value, errorKey)
                                }
                                rows={9}
                                spellCheck={false}
                              />
                            </Field>
                            <div className="tpl-tools">
                              <button
                                type="button"
                                className="btn btn--ghost btn--sm"
                                data-testid={'template-reset-' + key}
                                onClick={() => resetTemplate(key)}
                              >
                                <RotateCcw size={14} aria-hidden="true" />
                                {t('settings.templateReset')}
                              </button>
                            </div>
                          </div>
                          <div className="tpl-preview-col">
                            <div className="tpl-preview">
                              <div className="tpl-preview__head">
                                <p className="micro">{t('settings.templatePreviewTitle')}</p>
                                <span className="micro tpl-preview__badge">LIVE</span>
                              </div>
                              <pre className="tpl-preview__text" data-testid={'template-preview-' + key}>
                                {preview || t('print.emptyResult')}
                              </pre>
                              <p className="tpl-preview__note">{t('settings.templatePreviewNote')}</p>
                            </div>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
                <div className="tpl-chips">
                  <p className="micro tpl-chips__title">
                    {t('settings.placeholdersTitle')} ·{' '}
                    {t('settings.placeholdersTarget', {
                      target: t(activeTemplate === 'published' ? 'settings.templatePublished' : 'settings.templateWithdrawn'),
                    })}
                  </p>
                  <div className="tpl-chips__row">
                    {PLACEHOLDERS.map((name) => (
                      <button
                        key={name}
                        type="button"
                        className="chip-btn mono"
                        data-testid="template-placeholder"
                        data-placeholder={name}
                        aria-label={t('settings.placeholderInsertAria', { name })}
                        onClick={() => insertPlaceholder(name)}
                      >
                        {'{' + name + '}'}
                      </button>
                    ))}
                  </div>
                </div>
                <details className="tpl-help">
                  <summary>{t('settings.placeholderHelpTitle')}</summary>
                  <p className="tpl-syntax-note">{t('settings.templateSyntaxNote')}</p>
                  <ul>
                    {PLACEHOLDERS.map((name) => (
                      <li key={name}>
                        <code>{'{' + name + '}'}</code>
                        <span>{t(('settings.placeholder.' + name) as MessageKey)}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              </section>

              <section className="set-card">
                <header className="set-card__head">
                  <span className="set-card__num mono" aria-hidden="true">06</span>
                  <div className="set-card__titles">
                    <p className="micro">INTERFACE / 界面</p>
                    <h2 className="section-title">{t('settings.sectionUi')}</h2>
                  </div>
                  <Palette size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <div className="ui-grid">
                  <div className="ui-block">
                    <p className="field__label">
                      <Languages size={14} aria-hidden="true" />
                      {t('settings.languageTitle')}
                    </p>
                    <div className="segmented segmented--lg" role="group" aria-label={t('settings.languageTitle')}>
                      <button
                        type="button"
                        data-testid="language-zh"
                        className={session.language === 'zh-CN' ? 'is-active' : ''}
                        aria-pressed={session.language === 'zh-CN'}
                        onClick={() => void handleLanguage('zh-CN')}
                      >
                        {t('lang.zh')}
                      </button>
                      <button
                        type="button"
                        data-testid="language-en"
                        className={session.language === 'en' ? 'is-active' : ''}
                        aria-pressed={session.language === 'en'}
                        onClick={() => void handleLanguage('en')}
                      >
                        {t('lang.en')}
                      </button>
                    </div>
                    <input
                      type="radio"
                      className="sr-only"
                      name="ui.language"
                      data-field="ui.language"
                      value="zh-CN"
                      checked={session.language === 'zh-CN'}
                      onChange={() => void handleLanguage('zh-CN')}
                      tabIndex={-1}
                      aria-hidden="true"
                    />
                    <input
                      type="radio"
                      className="sr-only"
                      name="ui.language"
                      data-field="ui.language"
                      value="en"
                      checked={session.language === 'en'}
                      onChange={() => void handleLanguage('en')}
                      tabIndex={-1}
                      aria-hidden="true"
                    />
                    <p className="field__hint">{t('settings.languageHint')}</p>
                  </div>
                  <div className="ui-block">
                    <p className="field__label">
                      <Palette size={14} aria-hidden="true" />
                      {t('settings.themeTitle')}
                    </p>
                    <div className="segmented segmented--lg" role="group" aria-label={t('settings.themeTitle')}>
                      <button
                        type="button"
                        data-testid="theme-system"
                        className={session.theme === 'system' ? 'is-active' : ''}
                        aria-pressed={session.theme === 'system'}
                        onClick={() => void handleTheme('system')}
                      >
                        <Monitor size={14} aria-hidden="true" />
                        {t('theme.system')}
                      </button>
                      <button
                        type="button"
                        data-testid="theme-light"
                        className={session.theme === 'light' ? 'is-active' : ''}
                        aria-pressed={session.theme === 'light'}
                        onClick={() => void handleTheme('light')}
                      >
                        <Sun size={14} aria-hidden="true" />
                        {t('theme.light')}
                      </button>
                      <button
                        type="button"
                        data-testid="theme-dark"
                        className={session.theme === 'dark' ? 'is-active' : ''}
                        aria-pressed={session.theme === 'dark'}
                        onClick={() => void handleTheme('dark')}
                      >
                        <Moon size={14} aria-hidden="true" />
                        {t('theme.dark')}
                      </button>
                    </div>
                    <input
                      type="radio"
                      className="sr-only"
                      name="ui.theme"
                      data-field="ui.theme"
                      value="system"
                      checked={session.theme === 'system'}
                      onChange={() => void handleTheme('system')}
                      tabIndex={-1}
                      aria-hidden="true"
                    />
                    <input
                      type="radio"
                      className="sr-only"
                      name="ui.theme"
                      data-field="ui.theme"
                      value="light"
                      checked={session.theme === 'light'}
                      onChange={() => void handleTheme('light')}
                      tabIndex={-1}
                      aria-hidden="true"
                    />
                    <input
                      type="radio"
                      className="sr-only"
                      name="ui.theme"
                      data-field="ui.theme"
                      value="dark"
                      checked={session.theme === 'dark'}
                      onChange={() => void handleTheme('dark')}
                      tabIndex={-1}
                      aria-hidden="true"
                    />
                    <p className="field__hint">{t('settings.themeHint')}</p>
                  </div>
                </div>
              </section>
            </div>

            <aside className="settings-side">
              <section className="set-card set-card--runtime">
                <header className="set-card__head set-card__head--sm">
                  <div className="set-card__titles">
                    <p className="micro">RUNTIME / 运行环境</p>
                    <h2 className="section-title">{t('settings.runtimeTitle')}</h2>
                  </div>
                  <HardDrive size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <dl className="runtime-list">
                  <div className="runtime-row">
                    <dt className="micro">{t('settings.runtimeConfigFile')}</dt>
                    <dd><code data-testid="runtime-config-file">{runtime?.config_file ?? '—'}</code></dd>
                  </div>
                  <div className="runtime-row">
                    <dt className="micro">{t('settings.runtimeConfigDir')}</dt>
                    <dd><code data-testid="runtime-config-dir">{runtime?.config_dir ?? '—'}</code></dd>
                  </div>
                  <div className="runtime-row">
                    <dt className="micro">{t('settings.runtimeDataDir')}</dt>
                    <dd><code data-testid="runtime-data-dir">{runtime?.data_dir ?? '—'}</code></dd>
                  </div>
                  <div className="runtime-row">
                    <dt className="micro">{t('settings.runtimeDb')}</dt>
                    <dd><code data-testid="runtime-db-path">{runtime?.db_path ?? '—'}</code></dd>
                  </div>
                  <div className="runtime-row">
                    <dt className="micro">{t('settings.runtimeListen')}</dt>
                    <dd><code data-testid="runtime-listen">{runtime ? runtime.listen_host + ':' + runtime.listen_port : '—'}</code></dd>
                  </div>
                  <div className="runtime-row">
                    <dt className="micro">{t('settings.runtimeBase')}</dt>
                    <dd><code data-testid="runtime-public-base">{runtime?.public_base_url ?? '—'}</code></dd>
                  </div>
                </dl>
                <p className="runtime-note">
                  <Info size={13} aria-hidden="true" />
                  <span>{t('settings.runtimeReadOnly')}</span>
                </p>
              </section>

              <section className="set-card">
                <header className="set-card__head set-card__head--sm">
                  <div className="set-card__titles">
                    <p className="micro">ACCESS / 访问</p>
                    <h2 className="section-title">{t('settings.sectionPassword')}</h2>
                  </div>
                  <KeyRound size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <form className="pw-form" onSubmit={handlePassword} noValidate>
                  <div className={'field field--tight' + (pwErrors.current ? ' has-error' : '')}>
                    <label className="field__label" htmlFor="password-current">{t('settings.passwordCurrent')}</label>
                    <input
                      id="password-current"
                      name="current_password"
                      data-testid="password-current"
                      className={'input' + (pwErrors.current ? ' has-error' : '')}
                      type="password"
                      autoComplete="current-password"
                      value={curPassword}
                      onChange={(event) => {
                        setCurPassword(event.target.value);
                        if (pwErrors.current) setPwErrors((prev) => ({ ...prev, current: undefined }));
                      }}
                      disabled={pwBusy}
                    />
                    {pwErrors.current ? <p className="field__error" role="alert">{pwErrors.current}</p> : null}
                  </div>
                  <div className={'field field--tight' + (pwErrors.next ? ' has-error' : '')}>
                    <label className="field__label" htmlFor="password-new">{t('settings.passwordNew')}</label>
                    <input
                      id="password-new"
                      name="new_password"
                      data-testid="password-new"
                      className={'input' + (pwErrors.next ? ' has-error' : '')}
                      type="password"
                      autoComplete="new-password"
                      value={newPassword}
                      onChange={(event) => {
                        setNewPassword(event.target.value);
                        if (pwErrors.next) setPwErrors((prev) => ({ ...prev, next: undefined }));
                      }}
                      disabled={pwBusy}
                    />
                    {pwErrors.next ? <p className="field__error" role="alert">{pwErrors.next}</p> : null}
                  </div>
                  <div className={'field field--tight' + (pwErrors.confirm ? ' has-error' : '')}>
                    <label className="field__label" htmlFor="password-confirm">{t('settings.passwordConfirm')}</label>
                    <input
                      id="password-confirm"
                      name="confirm_password"
                      data-testid="password-confirm"
                      className={'input' + (pwErrors.confirm ? ' has-error' : '')}
                      type="password"
                      autoComplete="new-password"
                      value={confirmPassword}
                      onChange={(event) => {
                        setConfirmPassword(event.target.value);
                        if (pwErrors.confirm) setPwErrors((prev) => ({ ...prev, confirm: undefined }));
                      }}
                      disabled={pwBusy}
                    />
                    {pwErrors.confirm ? <p className="field__error" role="alert">{pwErrors.confirm}</p> : null}
                  </div>
                  <p className="field__hint">{t('settings.passwordNote')}</p>
                  <button type="submit" className="btn btn--outline btn--full" data-testid="password-submit" disabled={pwBusy}>
                    {pwBusy ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <Check size={15} aria-hidden="true" />}
                    {pwBusy ? t('settings.passwordSubmitting') : t('settings.passwordSubmit')}
                  </button>
                </form>
              </section>

              <section className="set-card">
                <header className="set-card__head set-card__head--sm">
                  <div className="set-card__titles">
                    <p className="micro">ACCOUNT / 账号</p>
                    <h2 className="section-title">{t('settings.sectionAccount')}</h2>
                  </div>
                  <LogOut size={18} className="set-card__icon" aria-hidden="true" />
                </header>
                <p className="account-note">{t('settings.accountNote')}</p>
                <button
                  type="button"
                  className="btn btn--danger-ghost btn--full"
                  data-testid="logout-button"
                  aria-label={t('settings.logoutAria')}
                  onClick={() => void handleLogout()}
                >
                  <LogOut size={15} aria-hidden="true" />
                  {t('settings.logout')}
                </button>
                <div className="cli-note">
                  <p className="cli-note__title">
                    <Info size={14} aria-hidden="true" />
                    {t('settings.cliNoteTitle')}
                  </p>
                  <p className="cli-note__body">{t('settings.cliNote')}</p>
                </div>
              </section>
            </aside>
          </div>

          <div className="save-dock" role="region" aria-label={t('settings.save')}>
            <div className="save-dock__inner">
              <div className="save-dock__status">
                <span className={'save-dot' + (dirty ? ' is-dirty' : '')} aria-hidden="true" />
                <span className="micro">{dirty ? t('settings.unsaved') : t('settings.allSaved')}</span>
              </div>
              <div className="save-dock__actions">
                {dirty ? (
                  <button type="button" className="btn btn--ghost btn--sm" data-testid="settings-discard" onClick={handleDiscard} disabled={saving}>
                    {t('settings.discard')}
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn btn--accent"
                  data-testid="settings-save"
                  onClick={() => void handleSave()}
                  disabled={!dirty || saving}
                >
                  {saving ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <Save size={15} aria-hidden="true" />}
                  {saving ? t('settings.saving') : t('settings.save')}
                </button>
              </div>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
