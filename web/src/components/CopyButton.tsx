import { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { copyText } from '../lib/clipboard';
import { useI18n } from '../lib/i18n';
import { useToast } from '../lib/toast';

interface CopyButtonProps {
  text: string;
  ariaLabel: string;
  label?: string;
  toastMessage?: string;
  className?: string;
  testId?: string;
  disabled?: boolean;
}

export function CopyButton({
  text,
  ariaLabel,
  label,
  toastMessage,
  className,
  testId,
  disabled,
}: CopyButtonProps) {
  const { t } = useI18n();
  const toast = useToast();
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    return () => {
      if (timerRef.current !== undefined) window.clearTimeout(timerRef.current);
    };
  }, []);

  const handleClick = async (event: React.MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    const ok = await copyText(text);
    if (ok) {
      setCopied(true);
      if (timerRef.current !== undefined) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(() => setCopied(false), 1600);
      if (toastMessage) toast.success(toastMessage);
    } else {
      toast.error(t('common.copyFailed'));
    }
  };

  return (
    <button
      type="button"
      className={'copy-btn' + (copied ? ' is-copied' : '') + (className ? ' ' + className : '')}
      aria-label={ariaLabel}
      title={ariaLabel}
      data-testid={testId}
      disabled={disabled}
      onClick={(event) => void handleClick(event)}
    >
      {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      {label ? <span>{copied ? t('common.copied') : label}</span> : null}
    </button>
  );
}
