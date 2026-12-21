"use client";

import React, { useState, useEffect, useRef, useSyncExternalStore } from 'react';
import { useRouter } from "next/navigation";
import axios from 'axios';
import { GraduationCap, Mail, Lock, ArrowRight, Shield, Eye, EyeOff, Info } from 'lucide-react';
import { useAuthStore } from '@/lib/store/authStore';
import { getErrorMessage } from '@/lib/errors';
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
    return 'Too many sign-in attempts. Wait a minute and try again.';
  }
  return getErrorMessage(err, 'Sign in failed. Please try again.');
}

const validateEmail = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim().toLowerCase());

export default function Home() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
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
    if (!email.trim()) newErrors.email = 'Email address is required.';
    else if (!validateEmail(email)) newErrors.email = 'Please enter a valid email address.';
    if (!password) newErrors.password = 'Password is required.';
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
  if (isClient && hasHydrated && isAuthenticated) {
    return (
      <div className="page-container">
        <p role="status" aria-live="polite" className={styles.redirecting}>Signing you in…</p>
      </div>
    );
  }

  return (
    <div className="page-container">
      <div className="glow-bg"></div>
      <main className="auth-card">
        <header className="auth-header">
          <div className="brand-logo" aria-hidden="true">
            <GraduationCap size={24} />
          </div>
          <h1 className="auth-title">Vbook LM</h1>
          <p className="auth-subtitle">University AI Platform</p>
        </header>

        {expired && (
          <div className={styles.notice} role="status">
            <Info size={16} aria-hidden="true" />
            <span>Your session expired. Please sign in again.</span>
          </div>
        )}

        <form className="auth-form" noValidate onSubmit={handleSubmit} aria-busy={isLoading}>
          <div className="form-group">
            <label htmlFor="email" className="form-label">Institutional Email</label>
            <div className="input-wrapper">
              <span className="input-icon" aria-hidden="true">
                <Mail size={18} />
              </span>
              <input
                type="email"
                id="email"
                name="email"
                autoComplete="username"
                inputMode="email"
                autoCapitalize="none"
                spellCheck={false}
                className={`form-input ${errors.email ? 'is-invalid' : ''}`}
                placeholder="name@university.edu"
                required
                value={email}
                aria-invalid={!!errors.email}
                aria-describedby={errors.email ? 'email-error' : undefined}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (errors.email) setErrors({ ...errors, email: '' });
                }}
              />
            </div>
            {errors.email && <span id="email-error" className="form-error is-visible">{errors.email}</span>}
          </div>

          <div className="form-group">
            <label htmlFor="password" className="form-label">Password</label>
            <div className="input-wrapper">
              <span className="input-icon" aria-hidden="true">
                <Lock size={18} />
              </span>
              <input
                type={showPassword ? 'text' : 'password'}
                id="password"
                name="password"
                autoComplete="current-password"
                className={`form-input ${styles.passwordInput} ${errors.password ? 'is-invalid' : ''}`}
                placeholder="••••••••"
                required
                value={password}
                aria-invalid={!!errors.password}
                aria-describedby={errors.password ? 'password-error' : undefined}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (errors.password) setErrors({ ...errors, password: '' });
                }}
              />
              <button
                type="button"
                className={styles.revealBtn}
                onClick={() => setShowPassword(v => !v)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                aria-pressed={showPassword}
                aria-controls="password"
              >
                {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            </div>
            {errors.password && <span id="password-error" className="form-error is-visible">{errors.password}</span>}
          </div>

          {serverError && (
            <div className={`form-error is-visible ${styles.serverError}`} role="alert">{serverError}</div>
          )}

          <button
            type="submit"
            className={`btn btn-primary ${isLoading ? 'is-loading' : ''}`}
            disabled={isLoading}
          >
            <span className="btn-text">{isLoading ? 'Signing in…' : 'Sign In'}</span>
            {!isLoading ? (
              <ArrowRight size={18} className="btn-icon" aria-hidden="true" />
            ) : (
              <span className="btn-loader btn-icon" aria-hidden="true">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
                  <path d="M12 2V6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M12 18V22" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M4.92993 4.93005L7.75993 7.76005" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M16.24 16.24L19.07 19.07" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M2 12H6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M18 12H22" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M4.92993 19.07L7.75993 16.24" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                  <path d="M16.24 7.76005L19.07 4.93005" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              </span>
            )}
          </button>
        </form>

        <footer className="auth-footer">
          <p className="auth-footer-text">
            Accounts are provisioned by your administrator. Forgot your password? Ask your administrator to reset it.
          </p>
          <div className="trust-badge">
            <Shield size={12} aria-hidden="true" />
            <span>Your data stays within your institution&apos;s infrastructure</span>
          </div>
        </footer>
      </main>
    </div>
  );
}
