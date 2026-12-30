import { useEffect, useRef, useState } from 'react';
import { FolderSearch, FolderOpen, Loader2, X } from 'lucide-react';
import { api, isApiError } from '../lib/api';
import { errorMessage, useI18n } from '../lib/i18n';
import { useToast } from '../lib/toast';
import type { ScanResult } from '../lib/types';
import { DirectoryBrowser } from './DirectoryBrowser';
import { Modal } from './Modal';

interface ScanModalProps {
  open: boolean;
  onClose: () => void;
  onChanged: () => Promise<void> | void;
  onScanned?: (result: ScanResult) => void;
}

export function ScanModal({ open, onClose, onChanged, onScanned }: ScanModalProps) {
  const { t } = useI18n();
  const toast = useToast();
  const [path, setPath] = useState('');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [browseOpen, setBrowseOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setPath('');
      setFieldError(null);
      setBusy(false);
      setBrowseOpen(false);
    }
  }, [open]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const value = path.trim();
    if (!value) {
      setFieldError(t('addTrack.emptyPath'));
      inputRef.current?.focus();
      return;
    }
    setBusy(true);
    setFieldError(null);
    try {
      const result = await api.scanFolder(value);
      toast.success(
        t('scan.success', {
          files: result.scanned_files,
          added: result.added_count,
          skipped: result.skipped_count,
        }),
      );
      if (result.errors.length > 0) {
        toast.error(t('scan.errorsSummary', { n: result.errors.length }));
      }
      const check = result.check;
      if (
        check.invalidated_track_ids.length > 0 ||
        check.recovered_track_ids.length > 0 ||
        check.removed_track_ids.length > 0
      ) {
        toast.info(
          t('scan.checkSummary', {
            invalidated: check.invalidated_track_ids.length,
            recovered: check.recovered_track_ids.length,
            removed: check.removed_track_ids.length,
          }),
        );
      }
      onScanned?.(result);
      await onChanged();
      onClose();
    } catch (error) {
      const code = isApiError(error) ? error.code : 'unknown_error';
      setFieldError(errorMessage(t, code));
      toast.error(errorMessage(t, code));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Modal
        open={open}
        onClose={() => {
          if (!busy) onClose();
        }}
        dismissible={!busy}
        closeOnBackdrop={!busy}
        size="md"
        testId="scan-modal"
        labelledBy="scan-modal-title"
        initialFocusRef={inputRef}
      >
        <form className="form-modal" onSubmit={handleSubmit}>
          <header className="form-modal__head">
            <div>
              <p className="micro eyebrow">SCAN FOLDER / 扫描文件夹</p>
              <h2 id="scan-modal-title" className="modal__title">{t('scan.title')}</h2>
            </div>
            <button type="button" className="icon-btn" aria-label={t('common.close')} onClick={onClose} disabled={busy}>
              <X size={18} aria-hidden="true" />
            </button>
          </header>
          <p className="form-modal__lead">{t('scan.lead')}</p>
          <div className="field">
            <label className="field__label" htmlFor="scan-path-input">
              {t('scan.pathLabel')}
            </label>
            <div className="field__row">
              <input
                ref={inputRef}
                id="scan-path-input"
                name="path"
                data-testid="scan-path-input"
                className={'input input--mono' + (fieldError ? ' has-error' : '')}
                type="text"
                value={path}
                onChange={(event) => {
                  setPath(event.target.value);
                  if (fieldError) setFieldError(null);
                }}
                placeholder="/home/you/Music"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={fieldError ? true : undefined}
                aria-describedby="scan-path-hint"
              />
              <button
                type="button"
                className="btn btn--ghost"
                data-testid="scan-browse"
                onClick={() => setBrowseOpen(true)}
                disabled={busy}
              >
                <FolderOpen size={15} aria-hidden="true" />
                {t('scan.browse')}
              </button>
            </div>
            <p className="field__hint" id="scan-path-hint">{t('addTrack.pathHint')}</p>
            {fieldError ? (
              <p className="field__error" role="alert">{fieldError}</p>
            ) : null}
          </div>
          <p className="form-modal__note">{t('addTrack.helpFormats')}</p>
          <footer className="form-modal__foot">
            <button
              type="button"
              className="btn btn--ghost"
              data-testid="scan-cancel"
              onClick={onClose}
              disabled={busy}
            >
              {t('common.cancel')}
            </button>
            <button type="submit" className="btn btn--accent" data-testid="scan-submit" disabled={busy}>
              {busy ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <FolderSearch size={15} aria-hidden="true" />}
              {busy ? t('scan.scanning') : t('scan.submit')}
            </button>
          </footer>
        </form>
      </Modal>
      <DirectoryBrowser
        open={open && browseOpen}
        pick="dir"
        initialPath={path.trim() || undefined}
        onClose={() => setBrowseOpen(false)}
        onPick={(picked) => {
          setPath(picked);
          setFieldError(null);
          setBrowseOpen(false);
        }}
      />
    </>
  );
}
