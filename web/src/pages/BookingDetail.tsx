/**
 * Bookings ·
 * web/src/pages/BookingDetail.tsx
 *
 * One booking: who, when, where, their answers, the team's notes and its history; and moving,
 * cancelling, approving or marking a no-show. Also booking on a customer's behalf.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Tabs } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type Booking, type TeamMember } from '../api';
import { askWords, FormBox } from '../box';
import { LOCATION, STATUS } from '../labels';
import { Link, usePath } from '../router';
import { useManages, useSession } from '../session';
import { sidesChanged } from '../sides';
import { startOf, TimePicker, type Chosen } from '../slots';
import { dateIn, formatDay, formatTime, type Hours } from '../time';
import { Button, Checkbox, describe, formatDate, Loading, Notice, PageHeader, Select, TextArea, useLoad, useSubmit } from '../ui';

export function BookingDetail({ id }: { id: string }) {
  const [booking, reload] = useLoad(() => api<Booking>(`/bookings/${id}`), [id]);
  if (booking.state !== 'ready') return <Loading result={booking}>{() => null}</Loading>;
  return <Detail b={booking.data} reload={() => { reload(); sidesChanged(); }} />;
}

function Detail({ b, reload }: { b: Booking; reload: () => void }) {
  const { session } = useSession();
  const owner = useManages();
  const may = b.can_change !== false;
  const path = usePath();
  const zone = session.user.time_zone;
  const hours = session.organisation.time_format as Hours;
  const [box, setBox] = useState<'move' | 'cancel' | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const active = b.status === 'confirmed' || b.status === 'pending';
  const past = Date.parse(b.start_utc) < Date.now();
  const act = (what: string, body?: unknown) => {
    setProblem(null);
    api(`/bookings/${b.id}/${what}`, 'POST', body).then(reload).catch((e: unknown) => setProblem(describe(e)));
  };
  const decline = async () => {
    const reason = await askWords(`Say no to ${b.customer_name}?`, 'Tell them why (if you like)', 'Decline it');
    if (reason !== null) act('decline', { reason });
  };
  const done = () => { setBox(null); reload(); };
  const base = `/bookings/${b.id}`;

  return (
    <>
      <div class="crumbs"><Link href="/">← Bookings</Link></div>
      <PageHeader
        title={`${b.customer_name}: ${b.title}`}
        intro={`${formatDay(dateIn(b.start_utc, zone))}, ${formatTime(b.start_utc, zone, hours)} – ${formatTime(b.end_utc, zone, hours)}`}
        actions={(
          <>
            <span class={`badge badge--big badge--${b.status}`}>{STATUS[b.status]}</span>
            {may && b.status === 'pending' && <Button variant="primary" onClick={() => act('approve')}>Approve</Button>}
            {may && b.status === 'pending' && <Button onClick={() => void decline()}>Decline</Button>}
            {may && past && (b.status === 'confirmed' || b.status === 'no_show') && (
              <Button onClick={() => act('no-show', { no_show: b.status !== 'no_show' })}>{b.status === 'no_show' ? 'They did come' : "They didn't come"}</Button>
            )}
            {b.session_id && <Link class="btn" href={`/sessions/${b.session_id}`}>Open the session</Link>}
            {may && active && !b.session_id && <Button onClick={() => setBox('move')}>Move</Button>}
            {may && active && <Button variant="danger" onClick={() => setBox('cancel')}>Cancel booking</Button>}
          </>
        )}
      />
      {problem && <Notice tone="error">{problem}</Notice>}
      {!may && <Notice>This is {b.user_name ?? 'someone else'}'s booking: you can see it, and the owner or a manager can change it.</Notice>}
      {box === 'move' && <MoveBox b={b} zone={zone} hours={hours} owner={owner} onDone={done} onClose={() => setBox(null)} />}
      {box === 'cancel' && <CancelBox b={b} onDone={done} onClose={() => setBox(null)} />}
      <Tabs label="This booking" address={path} tabs={[
        [base, 'Details', () => <Facts b={b} hours={hours} />],
        [`${base}/notes`, b.staff_notes ? 'Notes ●' : 'Notes', () => <Notes b={b} onSaved={reload} />],
        [`${base}/history`, 'History', () => <History b={b} />],
      ]} />
    </>
  );
}

function Facts({ b, hours }: { b: Booking; hours: Hours }) {
  return (
    <div class="columns">
      <section class="card">
        <h2 class="card__title">Customer</h2>
        <dl class="facts">
          <div><dt>Name</dt><dd><Link href={`/customers/${b.customer_id}`}>{b.customer_name}</Link></dd></div>
          <div><dt>Email</dt><dd><a href={`mailto:${b.customer_email}`}>{b.customer_email}</a></dd></div>
          {b.customer_phone && <div><dt>Phone</dt><dd><a href={`tel:${b.customer_phone}`}>{b.customer_phone}</a></dd></div>}
          <div><dt>Their time</dt><dd>{formatTime(b.start_utc, b.customer_tz, hours)} ({b.customer_tz.replace(/_/g, ' ')})</dd></div>
          {b.newsletter && <div><dt>Newsletter</dt><dd>Asked to join</dd></div>}
        </dl>
        {b.answers.length > 0 && (
          <dl class="facts answers">
            {b.answers.map((a) => (
              <div key={a.id}><dt>{a.label}</dt><dd>{typeof a.answer === 'boolean' ? (a.answer ? 'Yes' : 'No') : a.answer || '—'}</dd></div>
            ))}
          </dl>
        )}
      </section>
      <section class="card">
        <h2 class="card__title">{b.session_id ? 'Place in a group' : 'Appointment'}</h2>
        <dl class="facts">
          <div><dt>With</dt><dd>{b.user_name}</dd></div>
          <div><dt>How</dt><dd>{LOCATION[b.location_kind]}</dd></div>
          {b.location_value && <div><dt>Where</dt><dd>{/^https?:/.test(b.location_value) ? <a href={b.location_value} target="_blank" rel="noopener">{b.location_value}</a> : b.location_value}</dd></div>}
          <div><dt>Booked</dt><dd>{formatDate(b.created_at)}{b.created_by === 'customer' ? ' by the customer' : ' by the team'}</dd></div>
          {b.cancel_reason && <div><dt>Reason</dt><dd>{b.cancel_reason}</dd></div>}
        </dl>
      </section>
    </div>
  );
}

function Notes({ b, onSaved }: { b: Booking; onSaved: () => void }) {
  const [notes, setNotes] = useState(b.staff_notes);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/bookings/${b.id}`, 'PATCH', { staff_notes: notes });
    onSaved();
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      {error && <Notice tone="error">{error}</Notice>}
      <TextArea label="Notes, just for your team" value={notes} onValue={setNotes} rows={8} />
      <div class="actions">
        <Button type="submit" variant="primary" busy={busy} disabled={notes === b.staff_notes || b.can_change === false}>{notes === b.staff_notes && notes ? 'Saved' : 'Save notes'}</Button>
      </div>
    </form>
  );
}

function History({ b }: { b: Booking }) {
  return (
    <section class="card">
      <ul class="plain-list small">
        {(b.history ?? []).map((h) => (
          <li key={h.id}>
            <span>{h.action.replace('booking.', '').replace('_', ' ')} · {h.actor_name ?? (h.actor === 'customer' ? 'the customer' : h.actor.startsWith('api:') ? 'an API key' : h.actor)}</span>
            <span class="muted">{formatDate(h.at)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function MoveBox({ b, zone, hours, owner, onDone, onClose }: {
  b: Booking; zone: string; hours: Hours; owner: boolean; onDone: () => void; onClose: () => void;
}) {
  const today = dateIn(new Date(), zone);
  const day = dateIn(b.start_utc, zone);
  const [userId, setUserId] = useState(b.user_id);
  const [chosen, setChosen] = useState<Chosen>({ slot: null, force: false, date: day, time: '' });
  const [notify, setNotify] = useState(true);
  const [team] = useLoad(() => (owner ? api<{ data: TeamMember[] }>('/users') : Promise.resolve({ data: [] })));
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/bookings/${b.id}/reschedule`, 'POST', { start: startOf(chosen, zone), user_id: userId, force: chosen.force, notify });
    onDone();
  });
  return (
    <FormBox title="Move this booking" intro={`Now ${formatDay(day)}, ${formatTime(b.start_utc, zone, hours)}`} action="Move it"
             busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      {owner && team.state === 'ready' && team.data.data.length > 1 && (
        <Select label="With" value={userId} onValue={(v) => { setUserId(v); setChosen({ ...chosen, slot: null }); }}
                options={team.data.data.filter((m) => m.active || m.id === b.user_id).map((m) => [m.id, m.name])} />
      )}
      <TimePicker of={userId} zone={zone} hours={hours} start={day < today ? today : day} chosen={chosen} onChoose={setChosen}
                  load={(from, days) => api(`/bookings/${b.id}/slots?start=${from}&days=${days}${userId !== b.user_id ? `&user_id=${userId}` : ''}`)} />
      <Checkbox label="Email the customer" checked={notify} onChecked={setNotify} />
    </FormBox>
  );
}

function CancelBox({ b, onDone, onClose }: { b: Booking; onDone: () => void; onClose: () => void }) {
  const [reason, setReason] = useState('');
  const [notify, setNotify] = useState(true);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/bookings/${b.id}/cancel`, 'POST', { reason, notify });
    onDone();
  });
  return (
    <FormBox title={`Cancel ${b.customer_name}'s booking?`} action="Yes, cancel it" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose} close="Keep it">
      <TextArea label="Reason (included in the customer's email)" value={reason} onValue={setReason} rows={2} />
      <Checkbox label="Email the customer" checked={notify} onChecked={setNotify} />
    </FormBox>
  );
}
