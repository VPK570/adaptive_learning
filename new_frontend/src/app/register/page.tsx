"use client";

import React from 'react';
import Link from 'next/link';

export default function RegisterPage() {
  return (
    <div className="page-container">
      <div className="glow-bg"></div>
      <main className="auth-card">
        <header className="auth-header">
          <div className="brand-logo" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
              <path d="M22 10v6M2 10l10-5 10 5-10 5z"/>
              <path d="M6 12v5c3 3 9 3 12 0v-5"/>
            </svg>
          </div>
          <h1 className="auth-title">Invite-Only Access</h1>
          <p className="auth-subtitle">Self-registration is disabled</p>
        </header>

        <p style={{ textAlign: 'center', color: 'var(--color-on-surface-variant)', font: 'var(--text-body-md)', lineHeight: 1.6, margin: 'var(--space-4) 0 var(--space-6)' }}>
          Accounts for students, faculty, and administrators are provisioned by your institution&apos;s administrator. Please contact your admin to receive your login credentials.
        </p>

        <Link href="/" className="btn btn-primary" style={{ display: 'flex', justifyContent: 'center', textDecoration: 'none' }}>
          <span className="btn-text">Back to Sign In</span>
        </Link>
      </main>
    </div>
  );
}
