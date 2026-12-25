"use client";

import React, { use } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import { useToast } from '@/app/components/ToastContext';
import { ButtonLink, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import { moduleTestApi } from '@/lib/api/moduleTest';
import type { StepReward, StudentTest } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName, moduleTestQuery, roadmapHref, roadmapQuery } from '@/lib/queries';
import { refreshRewards } from '@/lib/rewards';
import { usePageTitle } from '@/lib/usePageTitle';
import Booklet from './Booklet';
import Cover from './Cover';
import Report from './Report';

/** The test at the end of a module (#213): its cover, the booklet while it is taken, and the report card (#216). */
export default function ModuleTestPage({ params }: { params: Promise<{ code: string; no: string }> }) {
  const { code: raw, no: rawNo } = use(params);
  const code = decodeURIComponent(raw);
  const no = Number(rawNo);
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const query = moduleTestQuery(code, no);
  const { data, error, isFetching, refetch } = useQuery({
    ...query,
    staleTime: Infinity,
    refetchOnWindowFocus: false, // the booklet keeps its own answers
    refetchOnReconnect: false,
    refetchOnMount: 'always',
  });
  const rewardKey = ['module-test-reward', code, no];
  const reward = queryClient.getQueryData<StepReward>(rewardKey) ?? null;
  usePageTitle(data ? `Module test: ${data.title}` : 'Module test');

  const start = useMutation({
    mutationFn: () => moduleTestApi.start(code, no),
    onSuccess: test => {
      queryClient.setQueryData(query.queryKey, test);
      void queryClient.invalidateQueries({ queryKey: roadmapQuery(code).queryKey });
    },
    onError: err => {
      showToast(getErrorMessage(err, 'Couldn’t start the test'), 'error');
      void refetch();
    },
  });

  /** Handed in, here or in another tab. */
  const closed = (earned: StepReward | null) => {
    if (earned) queryClient.setQueryData(rewardKey, earned);
    queryClient.setQueryData<StudentTest>(query.queryKey, old => old && { ...old, state: 'marking', items: undefined, answers: undefined });
    void queryClient.invalidateQueries({ queryKey: roadmapQuery(code).queryKey });
    void refreshRewards(queryClient);
    void refetch();
  };

  if (data?.state === 'in_progress' && data.items) return <Booklet key={data.script_id} courseCode={code} test={data} onClosed={closed} />;

  const back = { href: roadmapHref(code), label: 'Back to the roadmap' };
  return (
    <AppShell role="student" nav="home" back={back}>
      {error && !data ? (
        <><PageHead title="Module test" /><Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the test.')}</Notice></>
      ) : !data ? (
        <><PageHead title="Module test" /><Loading label="Loading the test" lines={8} /></>
      ) : data.state === 'open' ? (
        <Cover courseCode={code} test={data} busy={start.isPending} onStart={() => start.mutate()} />
      ) : data.state === 'marking' || data.state === 'ready' ? (
        <Report courseCode={code} moduleNo={no} reward={reward} />
      ) : (
        <>
          <PageHead title="Module test">{moduleName(data)}</PageHead>
          {data.state === 'locked' ? (
            <Empty title="Finish the module first" action={<ButtonLink variant="primary" href={roadmapHref(code, null, data.units_left[0]?.id)}>Go to {data.units_left[0]?.title ?? 'the roadmap'}</ButtonLink>}>
              {data.units_left.length === 1 ? 'One unit is' : `${data.units_left.length} units are`} left: {data.units_left.map(u => u.title).join(', ')}. The test opens when you’ve done {data.units_left.length === 1 ? 'it' : 'them'}.
            </Empty>
          ) : <Empty title="The test isn’t ready yet">You’ve done your part. It opens here once your faculty publishes it.</Empty>}
        </>
      )}
    </AppShell>
  );
}
