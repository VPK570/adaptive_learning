"use client";
import React, { useEffect, useId, useRef, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import styles from './Modal.module.css';

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

// Open modals, innermost last. Only the top one reacts to Escape / Tab,
// and the body scroll lock is released only when the last one closes.
const openStack: symbol[] = [];
let savedOverflow = '';

function lockScroll() {
  if (openStack.length === 1) {
    savedOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
  }
}
function unlockScroll() {
  if (openStack.length === 0) document.body.style.overflow = savedOverflow;
}

const subscribe = () => () => {};
function useIsClient() {
  return useSyncExternalStore(subscribe, () => true, () => false);
}

export default function Modal({ isOpen, onClose, title, children, footer = undefined, busy = false }: {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  /** While true (e.g. a save is in flight) Escape, the backdrop and the close button don't close. */
  busy?: boolean;
}) {
  const titleId = useId();
  const modalRef = useRef<HTMLDivElement>(null);
  const pressStartedOnOverlay = useRef(false);
  const isClient = useIsClient();

  // Keep the latest callbacks without re-running the open/close effect.
  const onCloseRef = useRef(onClose);
  const busyRef = useRef(busy);
  useEffect(() => {
    onCloseRef.current = onClose;
    busyRef.current = busy;
  });

  const requestClose = () => {
    if (!busyRef.current) onCloseRef.current();
  };

  useEffect(() => {
    if (!isOpen) return;
    const token = Symbol('modal');
    const previousFocus = document.activeElement as HTMLElement | null;
    openStack.push(token);
    lockScroll();

    const raf = requestAnimationFrame(() => {
      const modal = modalRef.current;
      if (!modal || modal.contains(document.activeElement)) return;
      const target =
        modal.querySelector<HTMLElement>('[autofocus]') ||
        modal.querySelector<HTMLElement>(`.${styles.body} :is(input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]))`) ||
        modal.querySelector<HTMLElement>(`.${styles.body} button:not([disabled]), .${styles.footer} button:not([disabled])`) ||
        modal;
      target.focus();
    });

    const onKeyDown = (e: KeyboardEvent) => {
      if (openStack[openStack.length - 1] !== token) return;
      const modal = modalRef.current;
      if (!modal) return;
      if (e.key === 'Escape') {
        e.stopPropagation();
        if (!busyRef.current) onCloseRef.current();
        return;
      }
      if (e.key !== 'Tab') return;
      const focusable = Array.from(modal.querySelectorAll<HTMLElement>(FOCUSABLE))
        .filter(el => el.offsetParent !== null || el === document.activeElement);
      if (focusable.length === 0) {
        e.preventDefault();
        modal.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !modal.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !modal.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);

    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener('keydown', onKeyDown);
      const idx = openStack.indexOf(token);
      if (idx !== -1) openStack.splice(idx, 1);
      unlockScroll();
      if (previousFocus && document.contains(previousFocus)) previousFocus.focus();
    };
  }, [isOpen]);

  if (!isOpen || !isClient) return null;

  return createPortal(
    <div
      className={styles.overlay}
      onMouseDown={e => { pressStartedOnOverlay.current = e.target === e.currentTarget; }}
      onClick={e => {
        // Only a click that both started and ended on the backdrop closes the modal,
        // so dragging a text selection out of an input doesn't lose the form.
        if (e.target === e.currentTarget && pressStartedOnOverlay.current) requestClose();
        pressStartedOnOverlay.current = false;
      }}
    >
      <div
        className={styles.modal}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-busy={busy || undefined}
        tabIndex={-1}
        ref={modalRef}
      >
        <div className={styles.header}>
          <h2 className={styles.title} id={titleId}>{title}</h2>
          <button type="button" className={styles.closeBtn} onClick={requestClose} aria-label="Close" disabled={busy}>
            <X size={20} />
          </button>
        </div>
        <div className={styles.body}>{children}</div>
        {footer && <div className={styles.footer}>{footer}</div>}
      </div>
    </div>,
    document.body
  );
}
