"use client";

import React from 'react';
import Link from 'next/link';
import { GraduationCap } from 'lucide-react';

export default function RegisterPage() {
  return (
    <div className="page-container">
      <div className="glow-bg"></div>
      <main className="auth-card">
        <header className="auth-header">
          <div className="brand-logo" aria-hidden="true">
            <GraduationCap size={24} />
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
