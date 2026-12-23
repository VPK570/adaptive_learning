"use client";

import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import DataTable from '@/app/components/DataTable';
import { Button, Tag } from '@/app/components/ui';
import { useToast } from '@/app/components/ToastContext';
import { adminApi, type Lockouts } from '@/lib/api/admin';
import { getErrorMessage } from '@/lib/errors';
import styles from './Admin.module.css';

type Target = { email?: string; ip?: string };

const minutes = (seconds: number) => {
  const m = Math.max(1, Math.round(seconds / 60));
  return `${m} minute${m === 1 ? '' : 's'}`;
};

/** Failed sign-ins held by the login throttle, with a way to clear each one. */
export default function LockoutsPanel() {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['admin-lockouts'],
    queryFn: ({ signal }) => adminApi.getLockouts(signal),
    staleTime: 0,
    refetchInterval: 30_000,
  });
  const clear = useMutation({
    mutationFn: (target: Target) => adminApi.clearLockout(target),
    onSuccess: (_res, target) => showToast(`Cleared failed sign-ins for ${target.email ?? target.ip}`, 'success'),
    onError: err => showToast(getErrorMessage(err, 'Couldn’t clear the lockout'), 'error'),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['admin-lockouts'] }),
  });

  const sharedColumns = [
    { key: 'failures', label: 'Failed sign-ins' },
    {
      key: 'locked', label: 'Status',
      render: (locked: boolean, row: Lockouts['ips'][number]) =>
        locked ? <Tag tone="bad">Locked for about {minutes(row.retry_after)}</Tag> : 'Not locked',
    },
  ];
  const actionColumn = (target: (row: any) => Target, describe: (row: any) => string) => ({
    key: 'retry_after', label: 'Actions', actions: true,
    render: (_val: number, row: any) => (
      <Button
        size="sm"
        disabled={clear.isPending}
        aria-label={`${row.locked ? 'Unlock' : 'Clear'} ${describe(row)}`}
        onClick={() => clear.mutate(target(row))}
      >
        {row.locked ? 'Unlock' : 'Clear'}
      </Button>
    ),
  });
  const shared = {
    isLoading,
    error: isError && !data ? getErrorMessage(error, 'Couldn’t load lockouts.') : undefined,
    onRetry: () => { refetch(); },
    skeletonRows: 2,
  };
  const more = (shown: number, total: number) =>
    total > shown ? <p className={styles.hint}>Showing the first {shown} of {total}.</p> : null;

  return (
    <>
      {data && (
        <p className={styles.limitsNote}>
          {data.limits.per_account} wrong passwords for one account from one address lock that pair for up to{' '}
          {minutes(data.limits.window_seconds)}. {data.limits.per_ip} from one address lock the address for every account.
        </p>
      )}
      <div className={styles.section}>
        <h2 className={styles.sectionTitle}>Accounts</h2>
        <DataTable
          ariaLabel="Accounts with failed sign-ins"
          columns={[
            { key: 'email', label: 'Email tried' },
            { key: 'ip', label: 'IP address' },
            ...sharedColumns,
            actionColumn(r => ({ email: r.email, ip: r.ip }), r => `${r.email} from ${r.ip}`),
          ]}
          data={data?.accounts ?? []}
          rowKey={r => `${r.email}|${r.ip}`}
          emptyMessage="No failed sign-ins on record."
          {...shared}
        />
        {data && more(data.accounts.length, data.total_accounts)}
      </div>
      <div className={styles.section}>
        <h2 className={styles.sectionTitle}>IP addresses</h2>
        <DataTable
          ariaLabel="IP addresses with many failed sign-ins"
          columns={[{ key: 'ip', label: 'IP address' }, ...sharedColumns, actionColumn(r => ({ ip: r.ip }), r => r.ip)]}
          data={data?.ips ?? []}
          rowKey={r => r.ip}
          emptyMessage="No address has many failed sign-ins."
          {...shared}
        />
        {data && more(data.ips.length, data.total_ips)}
      </div>
    </>
  );
}
