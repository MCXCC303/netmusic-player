import { useEffect, useId, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';

const modalStack: string[] = [];
let lockedOverflow: string | null = null;

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'textarea:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

interface ModalProps {
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  labelledBy?: string;
  ariaLabel?: string;
  className?: string;
  testId?: string;
  initialFocusRef?: RefObject<HTMLElement | null>;
  dismissible?: boolean;
  closeOnBackdrop?: boolean;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  dataAttrs?: Record<string, string>;
}

export function Modal({
  open,
  onClose,
  children,
  labelledBy,
  ariaLabel,
  className,
  testId,
  initialFocusRef,
  dismissible = true,
  closeOnBackdrop = true,
  size = 'md',
  dataAttrs,
}: ModalProps) {
  const reactId = useId();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const onCloseRef = useRef(onClose);
  const dismissibleRef = useRef(dismissible);
  const initialFocusRefRef = useRef(initialFocusRef);
  const backdropDownRef = useRef(false);
  onCloseRef.current = onClose;
  dismissibleRef.current = dismissible;
  initialFocusRefRef.current = initialFocusRef;

  useEffect(() => {
    if (!open) return;
    const panel = panelRef.current;
    if (!panel) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    modalStack.push(reactId);
    if (modalStack.length === 1) {
      lockedOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }

    const getFocusable = (): HTMLElement[] => {
      if (!panel) return [];
      const nodes = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
      return nodes.filter(
        (node) => node.getClientRects().length > 0 && node.getAttribute('aria-hidden') !== 'true',
      );
    };

    const focusTimer = window.setTimeout(() => {
      if (modalStack[modalStack.length - 1] !== reactId) return;
      const preferred = initialFocusRefRef.current?.current;
      if (preferred && panel.contains(preferred)) {
        preferred.focus({ preventScroll: true });
        return;
      }
      const list = getFocusable();
      if (list.length > 0) list[0].focus({ preventScroll: true });
      else panel.focus({ preventScroll: true });
    }, 20);

    const handleKeyDown = (event: KeyboardEvent) => {
      if (modalStack[modalStack.length - 1] !== reactId) return;
      if (event.key === 'Escape') {
        if (!dismissibleRef.current) return;
        if (event.defaultPrevented) return;
        event.preventDefault();
        event.stopPropagation();
        onCloseRef.current();
        return;
      }
      if (event.key !== 'Tab') return;
      const list = getFocusable();
      if (list.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = list[0];
      const last = list[list.length - 1];
      const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      if (!active || !panel.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
        return;
      }
      if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener('keydown', handleKeyDown, true);

    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener('keydown', handleKeyDown, true);
      const index = modalStack.lastIndexOf(reactId);
      if (index !== -1) modalStack.splice(index, 1);
      if (modalStack.length === 0 && lockedOverflow !== null) {
        document.body.style.overflow = lockedOverflow;
        lockedOverflow = null;
      }
      if (previous && document.contains(previous) && modalStack.length >= 0) {
        previous.focus({ preventScroll: true });
      }
    };
  }, [open, reactId]);

  if (!open) return null;

  return createPortal(
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        backdropDownRef.current = event.target === event.currentTarget;
      }}
      onMouseUp={(event) => {
        if (
          backdropDownRef.current &&
          event.target === event.currentTarget &&
          closeOnBackdrop &&
          dismissible &&
          modalStack[modalStack.length - 1] === reactId
        ) {
          onCloseRef.current();
        }
        backdropDownRef.current = false;
      }}
    >
      <div
        ref={panelRef}
        className={'modal modal--' + size + (className ? ' ' + className : '')}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-label={!labelledBy ? ariaLabel : undefined}
        tabIndex={-1}
        data-testid={testId}
        {...dataAttrs}
      >
        {children}
      </div>
    </div>,
    document.body,
  );
}
