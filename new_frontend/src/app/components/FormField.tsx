import React, { useId } from 'react';
import styles from './FormField.module.css';

export default function FormField({ 
  label, type = "text", value, onChange, placeholder = undefined, min = undefined, max = undefined, required = false, autoComplete = undefined, className = ""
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
}) {
  const fieldId = useId();
  return (
    <div className={`${styles.fieldWrapper} ${className}`}>
      {label && <label htmlFor={fieldId} className={styles.label}>{label}</label>}
      <input 
        id={fieldId}
        type={type}
        value={value}
        onChange={onChange}
        placeholder={placeholder}
        className={styles.input}
        min={min}
        max={max}
        required={required}
        autoComplete={autoComplete}
      />
    </div>
  );
}