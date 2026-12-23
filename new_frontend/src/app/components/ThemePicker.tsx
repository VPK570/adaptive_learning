"use client";

import { Monitor, Moon, Sun } from 'lucide-react';
import { useTheme, type ThemeChoice } from '../context/ThemeContext';
import styles from './ThemePicker.module.css';

const CHOICES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: 'light', label: 'Light', icon: Sun },
  { value: 'dark', label: 'Dark', icon: Moon },
  { value: 'system', label: 'Match device', icon: Monitor },
];

/** `surface` is what it sits on: the green board or a sheet of paper. */
export default function ThemePicker({ surface = 'board' }: { surface?: 'board' | 'paper' }) {
  const { choice, setChoice } = useTheme();
  return (
    <div className={`${styles.picker} ${styles[surface]}`} role="group" aria-label="Theme">
      {CHOICES.map(({ value, label, icon: Icon }) => (
        <button key={value} type="button" aria-pressed={choice === value} aria-label={label} title={label} onClick={() => setChoice(value)}>
          <Icon size={17} aria-hidden="true" />
          {surface === 'paper' && label}
        </button>
      ))}
    </div>
  );
}
