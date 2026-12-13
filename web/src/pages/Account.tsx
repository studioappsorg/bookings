/**
 * Bookings ·
 * web/src/pages/Account.tsx
 *
 * My account: name, booking address and time zone; password; two-factor login.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Tabs } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type Session, type TwoFactor, type User } from '../api';
import { ZonePicker } from '../pickers';
import { href, HUB, usePath } from '../router';
import { useSession } from '../session';
import { Button, Checkbox, CopyText, Field, Notice, PageHeader, useSubmit } from '../ui';

export function Account() {
  const { session, updateUser } = useSession();
  const path = usePath();
  const user = session.user;
  const refresh = async () => updateUser(await api<Session>('/auth/me'));
  if (user.signs_in_with !== 'password') return <><PageHeader title="My account" intro={user.email} /><You /></>;
  return (
    <>
      <PageHeader title="My account" intro={user.email} />
      <Tabs label="My account" address={path} tabs={[
        ['/account', 'You', () => <You />],
        ['/account/password', 'Password', () => <PasswordCard />],
        ['/account/two-factor', 'Two-factor login', () => <TwoFactorCard detail={user.two_factor_detail!} onChanged={refresh} />],
      ]} />
    </>
  );
}

/** Your name, booking page and time zone. Behind StudioHub it's a tab of Settings. */
export function You() {
  const { session, updateUser } = useSession();
  return <Profile user={session.user} onSaved={async () => updateUser(await api<Session>('/auth/me'))} />;
}

function Profile({ user, onSaved }: { user: User; onSaved: () => Promise<void> }) {
  const [name, setName] = useState(user.name);
  const [slug, setSlug] = useState(user.slug);
  const [zone, setZone] = useState(user.time_zone);
  const [classEmails, setClassEmails] = useState(user.class_emails ?? true);
  const [weekly, setWeekly] = useState(user.weekly_email ?? false);
  const [saved, setSaved] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api<User>('/me', 'PATCH', { name, slug, time_zone: zone, class_emails: classEmails, weekly_email: weekly });
    await onSaved();
    setSaved(true);
  });
  const link = `${location.origin}${href(`/book/${user.slug}`)}`;
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>You</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <div class="form-grid">
        <Field
          label="Name"
          value={name}
          onValue={setName}
          required
          readOnly={HUB}
          hint={HUB ? 'Customers see this on your booking page. Change it in StudioHub.' : 'Customers see this on your booking page.'}
        />
        <Field label="Booking address" value={slug} onValue={setSlug} required hint="Letters, numbers and hyphens." />
      </div>
      <ZonePicker
        label="Your time zone"
        value={zone}
        onValue={setZone}
        hint="Your working hours are in this zone. Customers see times in their own."
      />
      <p class="small">
        Your booking page: <CopyText text={link} />
      </p>
      <Checkbox label="Email me when a class of mine changes" hint="Cover, a new time, or cancelled. Not when you made the change."
                checked={classEmails} onChecked={setClassEmails} />
      <Checkbox label="Email me next week's classes" hint="On Sunday afternoon, with how many are booked."
                checked={weekly} onChecked={setWeekly} />
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
      </div>
    </form>
  );
}

function PasswordCard() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [done, setDone] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setDone(false);
    await api('/auth/password', 'POST', { current_password: current, new_password: next });
    setCurrent('');
    setNext('');
    setDone(true);
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Password</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {done && <Notice tone="success">Changed. You've been logged out everywhere else.</Notice>}
      <div class="form-grid">
        <Field label="Current password" type="password" value={current} onValue={setCurrent} autoComplete="current-password" required />
        <Field label="New password" type="password" value={next} onValue={setNext} autoComplete="new-password" hint="At least 10 characters." required />
      </div>
      <div class="actions">
        <Button type="submit" busy={busy}>Change password</Button>
      </div>
    </form>
  );
}

function TwoFactorCard({ detail, onChanged }: { detail: TwoFactor; onChanged: () => Promise<void> }) {
  const [challenge, setChallenge] = useState<{ challenge: string; sent_to: string } | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const start = useSubmit(async () => {
    setChallenge(await api('/auth/two-factor/start', 'POST'));
  });
  const confirm = useSubmit(async () => {
    await api('/auth/two-factor/confirm', 'POST', { challenge: challenge!.challenge, code });
    setChallenge(null);
    setCode('');
    await onChanged();
  });
  const off = useSubmit(async () => {
    await api('/auth/two-factor/off', 'POST', { password });
    setPassword('');
    await onChanged();
  });
  return (
    <div class="card form-card">
      <h2>Two-factor login</h2>
      <p class="muted">After your password, enter a 6-digit code we email you. It stops anyone who learns your password.</p>
      {detail.on ? (
        <>
          <Notice tone="success">On{detail.required ? ' (the owner requires it)' : ''}.</Notice>
          {!detail.required && (
            <form class="form" onSubmit={off.onSubmit}>
              {off.error && <Notice tone="error">{off.error}</Notice>}
              <Field label="Your password, to turn it off" type="password" value={password} onValue={setPassword} required />
              <div class="actions"><Button type="submit" busy={off.busy}>Turn off</Button></div>
            </form>
          )}
        </>
      ) : !detail.can_send ? (
        <Notice>Codes are sent by email, which the owner hasn't set up yet (Settings, Email).</Notice>
      ) : challenge ? (
        <form class="form" onSubmit={confirm.onSubmit}>
          <p>We've sent a code to {challenge.sent_to}.</p>
          {confirm.error && <Notice tone="error">{confirm.error}</Notice>}
          <Field label="Code" value={code} onValue={(v) => setCode(v.replace(/\D/g, '').slice(0, 6))} required />
          <div class="actions"><Button type="submit" variant="primary" busy={confirm.busy}>Turn on</Button></div>
        </form>
      ) : (
        <>
          {start.error && <Notice tone="error">{start.error}</Notice>}
          <div class="actions"><Button onClick={() => start.onSubmit(new Event('submit'))} busy={start.busy}>Turn on</Button></div>
        </>
      )}
    </div>
  );
}
