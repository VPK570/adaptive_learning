"use client";

import React, { use, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useSearchParams } from 'next/navigation';
import AppShell from '@/app/components/AppShell';
import { PageHead, Tabs, Tag } from '@/app/components/ui';
import { scriptsQuery, setUrlParams } from '@/lib/queries';
import { usePageTitle } from '@/lib/usePageTitle';
import Scripts from './Scripts';
import TestPaper from './TestPaper';

type Tab = 'paper' | 'scripts';

/** The test at the end of a module, for its faculty: the paper (#212) and what students handed in (#217). */
export default function ModuleTestPage({ params }: { params: Promise<{ code: string; no: string }> }) {
  const { code: raw, no } = use(params);
  const code = decodeURIComponent(raw);
  const moduleNo = Number(no);
  usePageTitle(`Module test in ${code}`);
  const wanted = useSearchParams().get('tab');
  const [tab, setTab] = useState<Tab>(wanted === 'scripts' ? 'scripts' : 'paper');
  const rechecks = useQuery(scriptsQuery(code, moduleNo)).data?.rechecks.length;
  return (
    <AppShell role="faculty" nav="home" back={{ href: `/faculty/course/${encodeURIComponent(code)}?tab=roadmap`, label: 'Back to the roadmap' }}>
      <PageHead title="Module test">Every student gets this same test, once they have finished the units of the module.</PageHead>
      <Tabs<Tab>
        label="Module test"
        idPrefix="test"
        items={[{ key: 'paper', label: 'Question paper' }, { key: 'scripts', label: rechecks ? <>Scripts <Tag tone="warn">{rechecks} to recheck</Tag></> : 'Scripts' }]}
        active={tab}
        onChange={next => { setTab(next); setUrlParams({ tab: next === 'paper' ? null : next }); }}
      />
      <div id={`test-panel-${tab}`} role="tabpanel" aria-labelledby={`test-tab-${tab}`}>
        {tab === 'paper' ? <TestPaper courseCode={code} moduleNo={moduleNo} /> : <Scripts courseCode={code} moduleNo={moduleNo} />}
      </div>
    </AppShell>
  );
}
