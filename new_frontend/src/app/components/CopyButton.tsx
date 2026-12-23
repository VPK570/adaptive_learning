"use client";

import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { copyText } from '@/lib/copyText';
import { useToast } from './ToastContext';

/** Copy button that confirms in place. `getText` is read on click, so it can come from the DOM. */
export default function CopyButton({ getText, className }: { getText: () => string; className?: string }) {
  const { showToast } = useToast();
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const handleClick = async () => {
    try {
      await copyText(getText());
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 2000);
    } catch {
      showToast('Couldn’t copy that', 'error');
    }
  };

  return (
    <button type="button" className={className} onClick={handleClick}>
      {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
      <span aria-live="polite">{copied ? 'Copied' : 'Copy'}</span>
    </button>
  );
}
