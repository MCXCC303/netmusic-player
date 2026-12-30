import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowUp,
  ChevronRight,
  FileAudio,
  Folder,
  HardDrive,
  Home,
  Loader2,
  RefreshCw,
  X,
} from 'lucide-react';
import { api, isApiError } from '../lib/api';
import { formatBytes } from '../lib/format';
import { errorMessage, useI18n, type MessageKey } from '../lib/i18n';
import type { BrowseEntry } from '../lib/types';
import { Modal } from './Modal';

interface DirectoryBrowserProps {
  open: boolean;
  pick: 'file' | 'dir';
  initialPath?: string;
  onClose: () => void;
  onPick: (path: string) => void;
}

function browseErrorText(t: (key: MessageKey) => string, code: string): string {
  const map: Record<string, MessageKey> = {
    path_not_found: 'browse.error.404',
    permission_denied: 'browse.error.permission_denied',
    not_a_directory: 'browse.error.not_a_directory',
    invalid_path: 'browse.error.invalid_path',
  };
  const key = map[code];
  if (key) return t(key);
  return errorMessage(t, code);
}

export function DirectoryBrowser({ open, pick, initialPath, onClose, onPick }: DirectoryBrowserProps) {
  const { t } = useI18n();
  const [viewMode, setViewMode] = useState<'dirs' | 'files'>('files');
  const [pathInput, setPathInput] = useState('');
  const [currentPath, setCurrentPath] = useState<string | null>(null);
  const [parent, setParent] = useState<string | null>(null);
  const [entries, setEntries] = useState<BrowseEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const requestSeq = useRef(0);
  const initializedRef = useRef(false);

  const load = useCallback(async (path: string | undefined, mode: 'dirs' | 'files') => {
    const seq = requestSeq.current + 1;
    requestSeq.current = seq;
    setLoading(true);
    setErrorCode(null);
    setSelectedFile(null);
    try {
      const data = await api.browse(path, mode);
      if (requestSeq.current !== seq) return;
      setCurrentPath(data.path);
      setPathInput(data.path);
      setParent(data.parent);
      setEntries(data.entries);
    } catch (error) {
      if (requestSeq.current !== seq) return;
      setErrorCode(isApiError(error) ? error.code : 'network_error');
      setEntries([]);
    } finally {
      if (requestSeq.current === seq) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) {
      initializedRef.current = false;
      return;
    }
    if (initializedRef.current) return;
    initializedRef.current = true;
    setViewMode('files');
    setPathInput(initialPath ?? '');
    setCurrentPath(initialPath ?? null);
    setEntries([]);
    setErrorCode(null);
    setParent(null);
    void load(initialPath && initialPath.trim() ? initialPath.trim() : undefined, 'files');
  }, [open, initialPath, load]);

  const switchMode = (mode: 'dirs' | 'files') => {
    if (mode === viewMode) return;
    setViewMode(mode);
    void load(currentPath ?? undefined, mode);
  };

  const handleGo = (event: React.FormEvent) => {
    event.preventDefault();
    const value = pathInput.trim();
    void load(value ? value : undefined, viewMode);
  };

  const handleConfirm = () => {
    if (pick === 'file') {
      if (selectedFile) onPick(selectedFile);
    } else if (currentPath && !loading && !errorCode) {
      onPick(currentPath);
    }
  };

  const confirmDisabled =
    loading || Boolean(errorCode) || (pick === 'file' ? !selectedFile : !currentPath);

  const crumbs: { label: string; path: string }[] = [];
  if (currentPath) {
    crumbs.push({ label: '/', path: '/' });
    const parts = currentPath.split('/').filter(Boolean);
    let acc = '';
    for (const part of parts) {
      acc += '/' + part;
      crumbs.push({ label: part, path: acc });
    }
  }

  return (
    <Modal open={open} onClose={onClose} size="lg" testId="browse-modal" labelledBy="browse-modal-title" className="browse-modal">
      <div className="browser">
        <header className="browser__head">
          <div>
            <p className="micro eyebrow">{t('micro.plant')} · {t('browse.pathLabel')}</p>
            <h2 id="browse-modal-title" className="modal__title">
              {pick === 'file' ? t('browse.titleAdd') : t('browse.titleScan')}
            </h2>
          </div>
          <button type="button" className="icon-btn" aria-label={t('common.close')} onClick={onClose}>
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <form className="browser__pathrow" onSubmit={handleGo}>
          <label className="sr-only" htmlFor="browse-path-input">
            {t('browse.pathLabel')}
          </label>
          <input
            id="browse-path-input"
            data-testid="browse-path-input"
            className="input input--mono"
            type="text"
            value={pathInput}
            onChange={(event) => setPathInput(event.target.value)}
            placeholder="/home/you/Music"
            autoComplete="off"
            spellCheck={false}
          />
          <button type="submit" className="btn btn--ghost btn--sm" data-testid="browse-go" disabled={loading}>
            {t('browse.go')}
          </button>
        </form>

        <div className="browser__bar">
          <div className="browser__shortcuts">
            <button
              type="button"
              className="mini-btn"
              onClick={() => void load(undefined, viewMode)}
              disabled={loading}
              title={t('browse.home')}
            >
              <Home size={14} aria-hidden="true" />
              <span>{t('browse.shortcutHome')}</span>
            </button>
            <button
              type="button"
              className="mini-btn"
              onClick={() => void load('/', viewMode)}
              disabled={loading}
              title={t('browse.root')}
            >
              <HardDrive size={14} aria-hidden="true" />
              <span>{t('browse.shortcutRoot')}</span>
            </button>
            <button
              type="button"
              className="mini-btn mini-btn--icon"
              onClick={() => parent && void load(parent, viewMode)}
              disabled={!parent || loading}
              aria-label={t('browse.up')}
              title={t('browse.up')}
            >
              <ArrowUp size={14} aria-hidden="true" />
            </button>
          </div>
          <div className="segmented segmented--sm" role="group" aria-label={t('browse.modeLabel')}>
            <button
              type="button"
              data-testid="browse-mode-dirs"
              className={viewMode === 'dirs' ? 'is-active' : ''}
              aria-pressed={viewMode === 'dirs'}
              onClick={() => switchMode('dirs')}
            >
              {t('browse.modeDirs')}
            </button>
            <button
              type="button"
              data-testid="browse-mode-files"
              className={viewMode === 'files' ? 'is-active' : ''}
              aria-pressed={viewMode === 'files'}
              onClick={() => switchMode('files')}
            >
              {t('browse.modeFiles')}
            </button>
          </div>
        </div>

        {crumbs.length > 0 ? (
          <nav className="breadcrumbs" aria-label={t('browse.breadcrumb')}>
            {crumbs.map((crumb, index) => (
              <span className="breadcrumbs__item" key={crumb.path}>
                {index > 0 ? <ChevronRight size={12} aria-hidden="true" className="breadcrumbs__sep" /> : null}
                <button
                  type="button"
                  className={'breadcrumbs__btn' + (index === crumbs.length - 1 ? ' is-current' : '')}
                  onClick={() => void load(crumb.path === '/' ? '/' : crumb.path, viewMode)}
                  disabled={loading}
                >
                  {crumb.label}
                </button>
              </span>
            ))}
          </nav>
        ) : null}

        <div className="browser__list" aria-busy={loading}>
          {loading ? (
            <div className="browser__state">
              <Loader2 size={18} className="spin" aria-hidden="true" />
              <span>{t('browse.loading')}</span>
            </div>
          ) : errorCode ? (
            <div className="browser__state browser__state--error" role="alert">
              <strong>{t('browse.errorTitle')}</strong>
              <span>{browseErrorText(t, errorCode)}</span>
              <button
                type="button"
                className="btn btn--ghost btn--sm"
                onClick={() => void load(pathInput.trim() || currentPath || undefined, viewMode)}
              >
                <RefreshCw size={14} aria-hidden="true" />
                {t('common.retry')}
              </button>
            </div>
          ) : entries.length === 0 ? (
            <div className="browser__state">
              <span>{viewMode === 'files' ? t('browse.emptyFiltered') : t('browse.empty')}</span>
            </div>
          ) : (
            entries.map((entry) => {
              const isDir = entry.kind === 'dir';
              const selected = !isDir && selectedFile === entry.path;
              return (
                <button
                  type="button"
                  key={entry.path}
                  className={
                    'browse-entry' + (isDir ? ' is-dir' : ' is-file') + (selected ? ' is-selected' : '')
                  }
                  data-testid="browse-entry"
                  data-path={entry.path}
                  data-kind={entry.kind}
                  data-audio={entry.is_audio ? 'true' : 'false'}
                  data-selected={selected ? 'true' : 'false'}
                  aria-label={
                    isDir
                      ? t('browse.dirOpenAria', { name: entry.name })
                      : t('browse.filePickAria', { name: entry.name })
                  }
                  aria-pressed={isDir ? undefined : selected}
                  onClick={() => {
                    if (isDir) void load(entry.path, viewMode);
                    else setSelectedFile(entry.path);
                  }}
                >
                  <span className="browse-entry__icon" aria-hidden="true">
                    {isDir ? (
                      <Folder size={17} />
                    ) : entry.is_audio ? (
                      <FileAudio size={17} />
                    ) : (
                      <Folder size={17} />
                    )}
                  </span>
                  <span className="browse-entry__name">{entry.name}{isDir ? '/' : ''}</span>
                  <span className="browse-entry__meta">
                    {!isDir ? (
                      <>
                        {entry.is_audio ? <span className="browse-entry__badge">{t('browse.audioBadge')}</span> : null}
                        <span className="browse-entry__size">{formatBytes(entry.size)}</span>
                      </>
                    ) : (
                      <ChevronRight size={15} aria-hidden="true" />
                    )}
                  </span>
                </button>
              );
            })
          )}
        </div>

        <footer className="browser__foot">
          <div className="browser__selection">
            {pick === 'file' ? (
              selectedFile ? (
                <span data-testid="browse-selected-path">
                  <span className="micro">{t('browse.selected', { path: '' }).replace(/[:：]s*$/, '')}</span>{' '}
                  <code>{selectedFile}</code>
                </span>
              ) : (
                <span>{t('browse.selectFileHint')}</span>
              )
            ) : currentPath ? (
              <span>
                <span className="micro">{t('browse.currentFolder')}</span> <code>{currentPath}</code>
              </span>
            ) : (
              <span>{t('browse.selectFileHint')}</span>
            )}
          </div>
          <div className="browser__actions">
            <button type="button" className="btn btn--ghost" data-testid="browse-cancel" onClick={onClose}>
              {t('common.cancel')}
            </button>
            <button
              type="button"
              className="btn btn--accent"
              data-testid="browse-confirm"
              disabled={confirmDisabled}
              onClick={handleConfirm}
            >
              {pick === 'file' ? t('browse.confirmAdd') : t('browse.confirmScan')}
            </button>
          </div>
        </footer>
      </div>
    </Modal>
  );
}
