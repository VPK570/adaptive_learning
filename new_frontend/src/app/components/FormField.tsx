"use client";

import React, { useId, useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import styles from './FormField.module.css';

type Props = {
  label: React.ReactNode;
  /** Validation message, shown under the field instead of the hint. */
  error?: string;
  hint?: React.ReactNode;
  /** Wraps the label, field and message. */
  className?: string;
} & Omit<React.ComponentProps<'input'>, 'className' | 'children'>;

/** Label, text field and its message. Password fields get a show/hide button and a Caps Lock warning. */
export default function FormField({ label, error, hint, className, type = 'text', id, ...input }: Props) {
  const autoId = useId();
  const fieldId = id ?? autoId;
  const messageId = `${fieldId}-message`;
  const [shown, setShown] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const isPassword = type === 'password';
  // Autofill can dispatch key events without getModifierState.
  const checkCaps = (e: React.KeyboardEvent<HTMLInputElement>) =>
    setCapsLock(e.nativeEvent.getModifierState?.('CapsLock') ?? false);

  const message = error || (capsLock && isPassword ? 'Caps Lock is on.' : hint);
  return (
    <div className={className}>
      <label htmlFor={fieldId} className={styles.label}>{label}</label>
      <div className={styles.control}>
        <input
          id={fieldId}
          type={isPassword && shown ? 'text' : type}
          className={isPassword ? styles.withReveal : undefined}
          aria-invalid={error ? true : undefined}
          aria-describedby={message ? messageId : undefined}
          {...(isPassword ? { onKeyDown: checkCaps, onKeyUp: checkCaps, onBlur: () => setCapsLock(false) } : {})}
          {...input}
        />
        {isPassword && (
          <button
            type="button"
            className={styles.reveal}
            onClick={() => setShown(v => !v)}
            aria-label={shown ? 'Hide password' : 'Show password'}
            aria-pressed={shown}
            aria-controls={fieldId}
          >
            {shown ? <EyeOff size={19} aria-hidden="true" /> : <Eye size={19} aria-hidden="true" />}
          </button>
        )}
      </div>
      {message && <span id={messageId} className={error ? styles.error : styles.hint}>{message}</span>}
    </div>
  );
}
