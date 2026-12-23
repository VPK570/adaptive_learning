import type { Metadata } from 'next';
import StatusPage from '../components/StatusPage';

export const metadata: Metadata = { title: 'Accounts' };

export default function RegisterPage() {
  return (
    <StatusPage
      title="Your university creates your account"
      body="There’s no sign-up here. Ask your administrator for your sign-in details, then come back."
      linkLabel="Sign in"
    />
  );
}
