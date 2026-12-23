"use client";

import React, { useState, useEffect, useRef, useSyncExternalStore } from 'react';
import { useRouter } from 'next/navigation';
import axios from 'axios';
import { useAuthStore } from '@/lib/store/authStore';
import { getErrorMessage } from '@/lib/errors';
import FormField from './components/FormField';
import Logo from './components/Logo';
import ThemePicker from './components/ThemePicker';
import { BoardLoading } from './components/StatusPage';
import { Button, Mark, Notice } from './components/ui';
import styles from './Login.module.css';

function safeRedirect(value: string | null): string | null {
  return value && /^\/(?!\/|\\)/.test(value) ? value : null;
}

const HOME: Record<string, string> = {
  faculty: '/faculty/dashboard',
  admin: '/admin/dashboard',
  student: '/student/dashboard',
};

const subscribe = () => () => {};
/** false during SSR and the hydration render, true afterwards. */
function useIsClient() {
  return useSyncExternalStore(subscribe, () => true, () => false);
}

function loginErrorMessage(err: unknown): string {
  if (axios.isAxiosError(err) && err.response?.status === 429) {
    // The login throttle says how long to wait; the generic rate limiter doesn't.
    const detail = (err.response.data as { detail?: unknown } | undefined)?.detail;
    if (typeof detail === 'string' && detail.startsWith('Too many failed')) return detail;
    return 'Too many sign-in attempts. Wait a minute and try again.';
  }
  return getErrorMessage(err, 'Sign in failed. Please try again.');
}

const validateEmail = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim().toLowerCase());

export default function Home() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState({ email: '', password: '' });
  const [serverError, setServerError] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const submittingRef = useRef(false);
  const isClient = useIsClient();
  const isAuthenticated = useAuthStore(s => s.isAuthenticated);
  const hasHydrated = useAuthStore(s => s.hasHydrated);
  const user = useAuthStore(s => s.user);
  const storeLogin = useAuthStore(s => s.login);
  const router = useRouter();

  // Single place that navigates after login (or when a session already exists).
  useEffect(() => {
    if (isAuthenticated && user) {
      const params = new URLSearchParams(window.location.search);
      const redirect = safeRedirect(params.get('redirect'));
      router.replace(redirect || HOME[user.role] || HOME.student);
    }
  }, [isAuthenticated, user, router]);

  const expired = isClient && new URLSearchParams(window.location.search).get('expired') === '1';

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (submittingRef.current) return;
    setServerError('');

    const newErrors = { email: '', password: '' };
    if (!email.trim()) newErrors.email = 'Enter your email address.';
    else if (!validateEmail(email)) newErrors.email = 'Enter a full email address, like name@university.edu.';
    if (!password) newErrors.password = 'Enter your password.';
    setErrors(newErrors);
    if (newErrors.email || newErrors.password) {
      document.getElementById(newErrors.email ? 'email' : 'password')?.focus();
      return;
    }

    submittingRef.current = true;
    setIsLoading(true);
    try {
      await storeLogin(email.trim(), password);
      // The effect above redirects once the store has the user.
    } catch (err) {
      setServerError(loginErrorMessage(err));
      submittingRef.current = false;
      setIsLoading(false);
    }
  };

  // Already signed in (or just signed in): don't flash the form while redirecting.
  if (isClient && hasHydrated && isAuthenticated) return <BoardLoading>Signing you in…</BoardLoading>;

  return (
    <div className={styles.board}>
      <div className={styles.brand}><Logo size={34} />Vbook LM</div>

      <section className={styles.pitch}>
        <p className={styles.claim}>A tutor that has read your course notes.</p>
        {/* What an answer looks like: the words, and the page they came from. */}
        <figure className={styles.example}>
          <p className={styles.asked}>Why does an AVL tree rotate?</p>
          <blockquote>
            After an insertion, one side of a node can grow two levels taller than the other.{' '}
            <Mark value={1} delay={500}>A rotation moves the taller side up</Mark>, so a search never has far to go.
          </blockquote>
          <figcaption>Trees and balancing.pdf, page 14</figcaption>
        </figure>
      </section>

      <main className={styles.sheet}>
        <h1 className={styles.title}>Sign in</h1>
        {expired && <Notice tone="info">You were signed out after a while. Sign in to carry on where you were.</Notice>}

        <form className={styles.form} noValidate onSubmit={handleSubmit} aria-busy={isLoading}>
          <FormField
            label="University email"
            type="email"
            id="email"
            name="email"
            autoComplete="username"
            inputMode="email"
            autoCapitalize="none"
            spellCheck={false}
            required
            value={email}
            error={errors.email}
            onChange={e => { setEmail(e.target.value); setErrors(p => ({ ...p, email: '' })); }}
          />
          <FormField
            label="Password"
            type="password"
            id="password"
            name="password"
            autoComplete="current-password"
            required
            value={password}
            error={errors.password}
            onChange={e => { setPassword(e.target.value); setErrors(p => ({ ...p, password: '' })); }}
          />
          {serverError && <Notice>{serverError}</Notice>}
          <Button type="submit" variant="primary" size="lg" wide busy={isLoading} disabled={isLoading}>
            {isLoading ? 'Signing in…' : 'Sign in'}
          </Button>
        </form>

        <p className={styles.help}>
          Your university creates your account. No account, or forgot your password? Ask your administrator.
        </p>
        <div className={styles.theme}><ThemePicker surface="paper" /></div>
      </main>
    </div>
  );
}
