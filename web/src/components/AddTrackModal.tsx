import { useEffect, useRef, useState } from 'react';
import { FilePlus2, FolderOpen, Loader2, X } from 'lucide-react';
import { api, isApiError } from '../lib/api';
import { displayTitleFor } from '../lib/format';
import { errorMessage, useI18n } from '../lib/i18n';
import { useToast } from '../lib/toast';
import { DirectoryBrowser } from './DirectoryBrowser';
import { Modal } from './Modal';

interface AddTrackModalProps {
  open: boolean;
  onClose: () => void;
  onChanged: () => Promise<void> | void;
}

export function AddTrackModal({ open, onClose, onChanged }: AddTrackModalProps) {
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
      const result = await api.addTrack(value);
      if (result.added) {
        const title = result.track
          ? displayTitleFor(result.track, t('library.untitled')).title
          : t('library.untitled');
        toast.success(t('addTrack.success', { title }));
      } else if (result.existing_track_id !== null) {
        toast.info(t('addTrack.duplicate', { id: result.existing_track_id }));
      } else {
        toast.info(t('addTrack.duplicateToast'));
      }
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
        testId="add-track-modal"
        labelledBy="add-track-title"
        initialFocusRef={inputRef}
      >
        <form className="form-modal" onSubmit={handleSubmit}>
          <header className="form-modal__head">
            <div>
              <p className="micro eyebrow">ADD TRACK / 添加曲目</p>
              <h2 id="add-track-title" className="modal__title">{t('addTrack.title')}</h2>
            </div>
            <button type="button" className="icon-btn" aria-label={t('common.close')} onClick={onClose} disabled={busy}>
              <X size={18} aria-hidden="true" />
            </button>
          </header>
          <p className="form-modal__lead">{t('addTrack.lead')}</p>
          <div className="field">
            <label className="field__label" htmlFor="add-track-path-input">
              {t('addTrack.pathLabel')}
            </label>
            <div className="field__row">
              <input
                ref={inputRef}
                id="add-track-path-input"
                name="path"
                data-testid="add-track-path-input"
                className={'input input--mono' + (fieldError ? ' has-error' : '')}
                type="text"
                value={path}
                onChange={(event) => {
                  setPath(event.target.value);
                  if (fieldError) setFieldError(null);
                }}
                placeholder="/home/you/Music/track.flac"
                autoComplete="off"
                spellCheck={false}
                aria-invalid={fieldError ? true : undefined}
                aria-describedby="add-track-path-hint"
              />
              <button
                type="button"
                className="btn btn--ghost"
                data-testid="add-track-browse"
                onClick={() => setBrowseOpen(true)}
                disabled={busy}
              >
                <FolderOpen size={15} aria-hidden="true" />
                {t('addTrack.browse')}
              </button>
            </div>
            <p className="field__hint" id="add-track-path-hint">{t('addTrack.pathHint')}</p>
            {fieldError ? (
              <p className="field__error" role="alert">{fieldError}</p>
            ) : null}
          </div>
          <p className="form-modal__note">{t('addTrack.helpFormats')}</p>
          <footer className="form-modal__foot">
            <button
              type="button"
              className="btn btn--ghost"
              data-testid="add-track-cancel"
              onClick={onClose}
              disabled={busy}
            >
              {t('common.cancel')}
            </button>
            <button type="submit" className="btn btn--accent" data-testid="add-track-submit" disabled={busy}>
              {busy ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <FilePlus2 size={15} aria-hidden="true" />}
              {busy ? t('addTrack.adding') : t('addTrack.submit')}
            </button>
          </footer>
        </form>
      </Modal>
      <DirectoryBrowser
        open={open && browseOpen}
        pick="file"
        initialPath={path.trim() ? undefined : undefined}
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
