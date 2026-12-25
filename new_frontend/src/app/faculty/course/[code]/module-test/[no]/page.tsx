"use client";

import React, { use } from 'react';
import AppShell from '@/app/components/AppShell';
import { PageHead } from '@/app/components/ui';
import { usePageTitle } from '@/lib/usePageTitle';
import TestPaper from './TestPaper';

/** The test at the end of a module, for its faculty (#212). */
export default function ModuleTestPage({ params }: { params: Promise<{ code: string; no: string }> }) {
  const { code: raw, no } = use(params);
  const code = decodeURIComponent(raw);
  usePageTitle(`Module test in ${code}`);
  return (
    <AppShell role="faculty" nav="home" back={{ href: `/faculty/course/${encodeURIComponent(code)}?tab=roadmap`, label: 'Back to the roadmap' }}>
      <PageHead title="Module test">Every student gets this same test, once they have finished the units of the module.</PageHead>
      <TestPaper courseCode={code} moduleNo={Number(no)} />
    </AppShell>
  );
}
