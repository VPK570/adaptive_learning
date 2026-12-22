"use client";
import React, { useRef, useState } from 'react';
import { UploadCloud } from 'lucide-react';
import { useToast } from './ToastContext';
import styles from './Dropzone.module.css';

function matchesAccept(file: File, accept: string): boolean {
  const tokens = accept.split(',').map(t => t.trim().toLowerCase()).filter(Boolean);
  if (tokens.length === 0) return true;
  const name = file.name.toLowerCase();
  const type = (file.type || '').toLowerCase();
  return tokens.some(t => {
    if (t.startsWith('.')) return name.endsWith(t);
    if (t.endsWith('/*')) return type.startsWith(t.slice(0, -1));
    return type === t;
  });
}

export default function Dropzone({
  onDrop,
  accept = 'application/pdf,.pdf',
  maxSizeMB = 15,
  multiple = true,
  disabled = false,
  title = multiple ? 'Drop PDFs here' : 'Drop a PDF here',
  helper = multiple
    ? 'Drag and drop your files, or browse your computer.'
    : 'Drag and drop a file, or browse your computer.',
  onReject = undefined,
}: {
  onDrop: (files: File[]) => void;
  /** Same format as the input `accept` attribute; also enforced for dropped files. */
  accept?: string;
  maxSizeMB?: number;
  multiple?: boolean;
  disabled?: boolean;
  title?: string;
  helper?: string;
  /** Called with a readable reason per rejected file. Defaults to an error toast. */
  onReject?: (reasons: string[]) => void;
}) {
  const [isDragOver, setIsDragOver] = useState(false);
  const dragDepth = useRef(0);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { showToast } = useToast();

  const handleFiles = (list: FileList | null) => {
    if (disabled || !list || list.length === 0) return;
    let files = Array.from(list);
    const reasons: string[] = [];
    if (!multiple && files.length > 1) {
      reasons.push(`Only one file can be uploaded here; using "${files[0].name}".`);
      files = files.slice(0, 1);
    }
    const accepted = files.filter(f => {
      if (!matchesAccept(f, accept)) {
        reasons.push(`"${f.name}" isn't a supported file type.`);
        return false;
      }
      if (maxSizeMB && f.size > maxSizeMB * 1024 * 1024) {
        reasons.push(`"${f.name}" is larger than ${maxSizeMB} MB.`);
        return false;
      }
      return true;
    });
    if (reasons.length) {
      if (onReject) onReject(reasons);
      else reasons.forEach(r => showToast(r, 'error'));
    }
    if (accepted.length > 0) onDrop(accepted);
  };

  const handleDragEnter = (e: React.DragEvent) => {
    e.preventDefault();
    if (disabled) return;
    dragDepth.current += 1;
    setIsDragOver(true);
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    if (disabled) e.dataTransfer.dropEffect = 'none';
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    dragDepth.current = Math.max(0, dragDepth.current - 1);
    if (dragDepth.current === 0) setIsDragOver(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    dragDepth.current = 0;
    setIsDragOver(false);
    handleFiles(e.dataTransfer.files);
  };

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    handleFiles(e.target.files);
    // Reset so choosing the same file again (e.g. after a failed upload) fires onChange.
    e.target.value = '';
  };

  const openPicker = () => {
    if (!disabled) fileInputRef.current?.click();
  };

  return (
    <div
      className={`${styles.dropzone} ${isDragOver ? styles.dragOver : ''} ${disabled ? styles.disabled : ''}`}
      onDragEnter={handleDragEnter}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      onClick={(e) => { if (e.target !== fileInputRef.current) openPicker(); }}
      aria-disabled={disabled || undefined}
    >
      <div className={styles.iconCircle} aria-hidden="true">
        <UploadCloud size={28} />
      </div>
      <h3 className={styles.title}>{title}</h3>
      <p className={styles.helper}>{helper}{maxSizeMB ? ` Max ${maxSizeMB} MB${multiple ? ' each' : ''}.` : ''}</p>

      <button
        type="button"
        className={styles.browseBtn}
        disabled={disabled}
        onClick={(e) => { e.stopPropagation(); openPicker(); }}
      >
        Browse Files
      </button>

      <input
        type="file"
        multiple={multiple}
        accept={accept}
        className={styles.hiddenInput}
        ref={fileInputRef}
        onChange={handleFileSelect}
        tabIndex={-1}
        aria-hidden="true"
      />
    </div>
  );
}
