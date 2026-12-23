import { useCallback, useEffect, useRef, useState } from 'react';
import { chatApi } from '@/lib/api/chat';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from '@/app/components/ToastContext';
import type { Attachment } from './chatTypes';

// Must match the backend limits (backend/app/validation.py MAX_IMAGE_SIZE, MAX_IMAGES_PER_MESSAGE).
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
export const MAX_IMAGES = 5;

/**
 * Images waiting to be sent with the next question. The server ties an image to the
 * conversation it was uploaded in, so each one is kept (and shown) only for that conversation.
 */
export function useImageAttachments(code: string, sessionId: string | null) {
  const { showToast } = useToast();
  const [all, setAll] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const uploadingRef = useRef(false);
  const allRef = useRef(all);
  useEffect(() => { allRef.current = all; }, [all]);
  useEffect(() => () => allRef.current.forEach(a => URL.revokeObjectURL(a.url)), []);

  const attachments = all.filter(a => a.sessionId === sessionId);

  const add = useCallback(async (files: File[]) => {
    if (!files.length || !sessionId || uploadingRef.current) return;
    const valid = files.filter(file => {
      if (!['image/jpeg', 'image/png'].includes(file.type)) {
        showToast('Only JPEG or PNG images can be attached.', 'error');
        return false;
      }
      if (file.size > MAX_IMAGE_BYTES) {
        showToast('Images must be 5 MB or smaller.', 'error');
        return false;
      }
      return true;
    });
    const room = MAX_IMAGES - allRef.current.filter(a => a.sessionId === sessionId).length;
    if (valid.length > room) showToast(`You can attach up to ${MAX_IMAGES} images per question.`, 'error');
    const batch = valid.slice(0, room);
    if (!batch.length) return;
    uploadingRef.current = true;
    setUploading(true);
    for (const file of batch) {
      try {
        const { image_id: id, url: signedUrl } = await chatApi.uploadImage(file, code, sessionId);
        setAll(prev => [...prev, { id, sessionId, url: URL.createObjectURL(file), signedUrl, name: file.name }]);
      } catch (err) {
        showToast(getErrorMessage(err, 'Image upload failed. Use a JPEG or PNG under 5MB and try again.'), 'error');
      }
    }
    uploadingRef.current = false;
    setUploading(false);
  }, [code, sessionId, showToast]);

  const remove = useCallback((ids: string[]) => {
    allRef.current.filter(a => ids.includes(a.id)).forEach(a => URL.revokeObjectURL(a.url));
    setAll(prev => prev.filter(a => !ids.includes(a.id)));
  }, []);

  return { attachments, uploading, add, remove };
}
