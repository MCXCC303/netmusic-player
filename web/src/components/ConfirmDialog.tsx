import { useRef, type ReactNode } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';
import { useI18n } from '../lib/i18n';
import { Modal } from './Modal';

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  tone?: 'accent' | 'danger';
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  cancelLabel,
  tone = 'accent',
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const { t } = useI18n();
  const cancelRef = useRef<HTMLButtonElement | null>(null);
  return (
    <Modal
      open={open}
      onClose={() => {
        if (!busy) onCancel();
      }}
      dismissible={!busy}
      closeOnBackdrop={!busy}
      labelledBy="confirm-dialog-title"
      size="sm"
      testId="confirm-dialog"
      initialFocusRef={cancelRef}
    >
      <div className="confirm">
        <div className={'confirm__seal confirm__seal--' + tone} aria-hidden="true">
          {tone === 'danger' ? <AlertTriangle size={20} /> : null}
        </div>
        <h2 className="confirm__title" id="confirm-dialog-title" data-testid="confirm-title">
          {title}
        </h2>
        <div className="confirm__body" data-testid="confirm-body">
          {body}
        </div>
        <div className="confirm__actions">
          <button
            type="button"
            ref={cancelRef}
            className="btn btn--ghost"
            data-testid="confirm-cancel"
            onClick={onCancel}
            disabled={busy}
          >
            {cancelLabel ?? t('common.cancel')}
          </button>
          <button
            type="button"
            className={'btn ' + (tone === 'danger' ? 'btn--danger' : 'btn--accent')}
            data-testid="confirm-ok"
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? <Loader2 size={15} className="spin" aria-hidden="true" /> : null}
            {confirmLabel}
          </button>
        </div>
      </div>
    </Modal>
  );
}
