"use client";

import axios from 'axios';
import { useQueryClient, type QueryKey } from '@tanstack/react-query';
import { useToast } from '@/app/components/ToastContext';
import { getErrorMessage } from '@/lib/errors';

/**
 * Remove an item from a cached list right away, then delete it on the server; on failure put
 * the list back and show the error. A 404 means it is already gone, so the removal stands.
 */
export function useOptimisticDelete<T extends { id: string }>(
  queryKey: QueryKey,
  remove: (id: string) => Promise<unknown>,
  messages: { success: string; error: string },
) {
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  return async (id: string) => {
    await queryClient.cancelQueries({ queryKey });
    const previous = queryClient.getQueryData<T[]>(queryKey);
    queryClient.setQueryData<T[]>(queryKey, old => old?.filter(item => item.id !== id));
    try {
      await remove(id);
      showToast(messages.success, 'success');
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 404) return;
      if (previous) queryClient.setQueryData<T[]>(queryKey, previous);
      showToast(getErrorMessage(err, messages.error), 'error');
    } finally {
      void queryClient.invalidateQueries({ queryKey });
    }
  };
}
