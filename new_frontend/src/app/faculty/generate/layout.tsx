import type { Metadata } from 'next';

export const metadata: Metadata = { title: 'Question papers' };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
