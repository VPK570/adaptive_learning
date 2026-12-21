import React, { useId } from 'react';
import styles from './FormField.module.css';

export default function FormField({
  label, type = "text", value, onChange, placeholder = undefined, min = undefined, max = undefined, required = false, autoComplete = undefined, className = "",
  name = undefined, disabled = false, minLength = undefined, maxLength = undefined, error = undefined, hint = undefined, autoFocus = false,
}: {
  label?: string;
  type?: string;
  value: string | number;
  onChange: (e: React.ChangeEvent<HTMLInputElement>) => void;
  placeholder?: string;
  min?: string | number;
  max?: string | number;
  required?: boolean;
  autoComplete?: string;
  className?: string;
  name?: string;
  disabled?: boolean;
  minLength?: number;
  maxLength?: number;
  /** Validation message shown under the field and linked via aria-describedby. */
  error?: string;
  hint?: string;
  autoFocus?: boolean;
}) {
  const fieldId = useId();
  const hintId = `${fieldId}-hint`;
  const errorId = `${fieldId}-error`;
  const describedBy = error ? errorId : hint ? hintId : undefined;
  return (
    <div className={`${styles.fieldWrapper} ${className}`}>
      {label && <label htmlFor={fieldId} className={styles.label}>{label}</label>}
      <input
        id={fieldId}
        type={type}
        name={name}
        value={value}
        onChange={onChange}
        placeholder={placeholder}
        className={`${styles.input} ${error ? styles.invalid : ''}`}
        min={min}
        max={max}
        minLength={minLength}
        maxLength={maxLength}
        required={required}
        disabled={disabled}
        autoComplete={autoComplete}
        autoFocus={autoFocus}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
      />
      {hint && !error && <span id={hintId} className={styles.hint}>{hint}</span>}
      {error && <span id={errorId} className={styles.error}>{error}</span>}
    </div>
  );
}
