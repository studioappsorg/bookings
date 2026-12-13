/**
 * Bookings ·
 * web/src/pages/SessionDetail.tsx
 *
 * One group session: who's booked and how many places are left, adding someone, cancelling a
 * place or the whole session, changing this session only (time, who runs it, room, places), and
 * its history. Also adding a session.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Modal, Pages, Steps, Tabs } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, ApiError, type Booking, type BookingType, type GroupSession, type Room, type TeamMember, type WaitEntry } from '../api';
import { ask, FormBox } from '../box';
import { LOCATION, STATUS } from '../labels';
import { Link, navigate, usePath } from '../router';
import { useManages, useSession, useStaff } from '../session';
import { sidesChanged } from '../sides';
import { startOf } from '../slots';
import { browserZone, dateIn, duration, formatDay, formatTime, partsIn, type Hours } from '../time';
import {
  Button, Checkbox, describe, EmptyState, Field, formatDate, Loading, Notice, PageHeader, Select, TextArea, useLoad, useSubmit,
} from '../ui';

/** A local date and time in `zone`, as an instant. */
function instant(date: string, time: string, zone: string): string {
  return startOf({ slot: null, force: true, date, time }, zone);
}

export function SessionDetail({ id }: { id: string }) {
  const [found, reload] = useLoad(() => api<GroupSession>(`/sessions/${id}`), [id]);
  if (found.state !== 'ready') return <Loading result={found}>{() => null}</Loading>;
  return <Detail s={found.data} reload={() => { reload(); sidesChanged(); }} />;
}

function Detail({ s, reload }: { s: GroupSession; reload: () => void }) {
  const { session } = useSession();
  const path = usePath();
  const zone = session.user.time_zone;
  const hours = session.organisation.time_format as Hours;
  const [box, setBox] = useState<'add' | 'cancel' | null>(null);
  const live = s.status === 'scheduled';
  const finished = Date.parse(s.end_utc) < Date.now();
  const base = `/sessions/${s.id}`;
  const done = () => { setBox(null); reload(); };
  const where = [s.user_name, s.room_name].filter(Boolean).join(' · ');
  const people = (s.places ?? []).filter((p) => p.status !== 'cancelled' && p.status !== 'declined');
  const may = s.can_change !== false;

  return (
    <>
      <div class="crumbs"><Link href="/">← Bookings</Link></div>
      <PageHeader
        title={s.title}
        intro={`${formatDay(dateIn(s.start_utc, zone))}, ${formatTime(s.start_utc, zone, hours)} – ${formatTime(s.end_utc, zone, hours)}${where ? ` · ${where}` : ''}`}
        actions={(
          <>
            {live && s.needs_cover && <span class="badge badge--big badge--cancelled">Needs cover</span>}
            {live
              ? <span class={`badge badge--big${s.booked >= s.capacity ? ' badge--full' : ''}`}>{s.booked} / {s.capacity}</span>
              : <span class="badge badge--big badge--cancelled">Cancelled</span>}
            {may && live && !finished && <Button variant="primary" onClick={() => setBox('add')}>Add someone</Button>}
            {may && live && !finished && <Button variant="danger" onClick={() => setBox('cancel')}>Cancel session</Button>}
          </>
        )}
      />
      {!may && <Notice>This is {s.user_name ?? 'someone else'}'s class: you can see it, and the owner or a manager can change it.</Notice>}
      {box === 'add' && <AddPerson s={s} onDone={done} onClose={() => setBox(null)} />}
      {box === 'cancel' && <CancelSession s={s} people={people.length} onDone={done} onClose={() => setBox(null)} />}
      <Tabs label="This session" address={path} tabs={[
        [base, `People (${people.length})`, () => <People s={s} zone={zone} onChanged={reload} />],
        ...(may && live && !finished ? [[`${base}/details`, 'Change', () => <Change s={s} zone={zone} onSaved={reload} />] as [string, string, () => preact.JSX.Element]] : []),
        [`${base}/history`, 'History', () => <History s={s} />],
      ]} />
    </>
  );
}

function People({ s, zone, onChanged }: { s: GroupSession; zone: string; onChanged: () => void }) {
  const [problem, setProblem] = useState<string | null>(null);
  const started = Date.parse(s.start_utc) < Date.now();
  const places = s.places ?? [];
  const act = (b: Booking, what: string, body?: unknown) => {
    setProblem(null);
    api(`/bookings/${b.id}/${what}`, 'POST', body).then(onChanged).catch((e: unknown) => setProblem(describe(e)));
  };
  const cancel = async (b: Booking) => {
    if (b.credit === 'held') {
      const back = await ask(`Cancel ${b.customer_name}'s place?`, 'Yes, cancel it',
        'They get an email saying so, and the class goes back to their pack.');
      if (back) act(b, 'cancel', { notify: true, give_back: true });
      return;
    }
    if (await ask(`Cancel ${b.customer_name}'s place?`, 'Yes, cancel it', 'They get an email saying so.')) act(b, 'cancel', { notify: true });
  };
  const lateCancel = async (b: Booking) => {
    if (await ask(`Cancel ${b.customer_name}'s place as a late cancel?`, 'Yes, the class is used', 'Their class is used, as when someone cancels after the cut-off. They get an email saying the place is cancelled.')) {
      act(b, 'cancel', { notify: true, give_back: false });
    }
  };
  return (
    <section class="card">
      {problem && <Notice tone="error">{problem}</Notice>}
      {s.status === 'scheduled' && (
        <p class="muted">
          {s.places_left > 0 ? `${s.places_left} of ${s.capacity} places left.` : s.booked > s.capacity ? `${s.booked - s.capacity} over the ${s.capacity} places.` : 'Full.'}{s.kept ? ` ${s.kept} kept for the waiting list.` : ''}
          {' '}{LOCATION[s.location_kind]}{s.location_value ? `: ${s.location_value}` : ''}
        </p>
      )}
      {s.note && <Notice>{s.note}</Notice>}
      {s.needs_cover && s.status === 'scheduled' && <Notice tone="error">{s.user_name} is away then. Choose who covers it under Change; everyone booked is told.</Notice>}
      {places.length === 0 ? (
        <EmptyState title="Nobody yet"><p>Add someone who rang or walked in.</p></EmptyState>
      ) : (
        <Pages items={places} row={52}>{(shown) => (
        <table class="table table--tight">
          <thead><tr><th>Who</th><th>Booked</th><th aria-label="Status" /><th aria-label="Actions" /></tr></thead>
          <tbody>
            {shown.map((b) => {
              const active = b.status === 'confirmed';
              return (
                <tr key={b.id} class={`row--${b.status}`}>
                  <td>
                    <Link href={`/customers/${b.customer_id}`}><strong>{b.customer_name}</strong></Link>
                    <span class="muted small"> · {b.customer_email}{b.customer_phone ? ` · ${b.customer_phone}` : ''}</span>
                  </td>
                  <td class="muted small">{formatDay(dateIn(b.created_at, zone), 'short')}{b.created_by === 'customer' ? '' : ', by the team'}</td>
                  <td>
                    {b.status !== 'confirmed' && <span class={`badge badge--${b.status}`}>{STATUS[b.status]}</span>}
                    {b.over && active && <span class="badge">Over the limit</span>}
                    {b.credit && <span class="badge" title="Their class pack or membership">{CREDIT[b.credit]}</span>}
                  </td>
                  <td class="row-actions">
                    {s.can_change !== false && started && (b.status === 'confirmed' || b.status === 'no_show') && (
                      <Button onClick={() => act(b, 'no-show', { no_show: b.status !== 'no_show' })}>{b.status === 'no_show' ? 'They did come' : "Didn't come"}</Button>
                    )}
                    {s.can_change !== false && active && !started && <Button variant="danger" onClick={() => void cancel(b)}>Cancel place</Button>}
                    {s.can_change !== false && active && !started && b.credit === 'held' && <Button onClick={() => void lateCancel(b)}>Cancel, class used</Button>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        )}</Pages>
      )}
      {(s.waitlist ?? []).length > 0 && <Waiting s={s} onChange={onChanged} />}
    </section>
  );
}

function Waiting({ s, onChange }: { s: GroupSession; onChange: () => void }) {
  const [problem, setProblem] = useState<string | null>(null);
  const remove = async (w: WaitEntry) => {
    if (!(await ask(`Take ${w.name} off the waiting list?`, 'Yes, take them off', w.status === 'offered' ? 'The place offered to them goes to the next in line.' : ''))) return;
    try { await api(`/sessions/${s.id}/waitlist/${w.id}`, 'DELETE'); onChange(); } catch (e) { setProblem(describe(e)); }
  };
  return (
    <div class="waitlist">
      <h3>Waiting list</h3>
      {problem && <Notice tone="error">{problem}</Notice>}
      <ol class="plain-list">
        {(s.waitlist ?? []).map((w) => (
          <li key={w.id}>
            <span><strong>{w.name}</strong> <span class="muted small">{w.email}</span>
              {w.status === 'offered' && w.offer_until && <span class="badge">Offered a place until {formatTime(w.offer_until, browserZone(), '24h')}</span>}
            </span>
            {s.can_change !== false && <Button onClick={() => void remove(w)}>Take off</Button>}
          </li>
        ))}
      </ol>
      <p class="muted small">When a place comes free, the first in line is emailed and has until the time shown to take it. It's kept for them until then.</p>
    </div>
  );
}

const CREDIT: Record<string, string> = {
  held: 'Using a class', use: 'Class used', used: 'Class used', return: 'Class given back', returned: 'Class given back',
  waived: 'No class used',
};

function AddPerson({ s, onDone, onClose }: { s: GroupSession; onDone: () => void; onClose: () => void }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [notes, setNotes] = useState('');
  const [notify, setNotify] = useState(true);
  const full = s.booked + (s.kept ?? 0) >= s.capacity;
  const [over, setOver] = useState(false);
  const [noClass, setNoClass] = useState<{ packs: Array<{ name: string }> } | null>(null);
  const [free, setFree] = useState(false);
  const [wait, setWait] = useState(false);
  const { busy, error, onSubmit } = useSubmit(async () => {
    if (wait) {
      await api(`/sessions/${s.id}/waitlist`, 'POST', { customer: { name, email, phone } });
      onDone();
      return;
    }
    try {
      await api(`/sessions/${s.id}/places`, 'POST', { customer: { name, email, phone }, staff_notes: notes, notify, over, use_credit: !free });
    } catch (e) {
      if (e instanceof ApiError && e.type.endsWith('/no-credit')) {
        setNoClass({ packs: (e.body?.packs as Array<{ name: string }> | undefined) ?? [] });
        return;
      }
      throw e;
    }
    onDone();
  });
  return (
    <FormBox title={`Add someone to ${s.title}`} intro={full ? 'This session is full.' : `${s.places_left} ${s.places_left === 1 ? 'place' : 'places'} left.`}
             action="Add them" busy={busy} error={error} disabled={full && !over} onSubmit={onSubmit} onClose={onClose}>
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} required />
        <Field label="Phone" value={phone} onValue={setPhone} />
      </div>
      <TextArea label="Notes, just for your team" value={notes} onValue={setNotes} rows={2} />
      {full && <Checkbox label="Add them anyway, over the limit" checked={over && !wait} onChecked={(v) => { setOver(v); if (v) setWait(false); }} />}
      {full && <Checkbox label="Put them on the waiting list instead" hint="They're emailed when a place comes free." checked={wait} onChecked={(v) => { setWait(v); if (v) setOver(false); }} />}
      {noClass && <Notice tone="error">
        {email} has no classes left to book with.{noClass.packs.length > 0 && ` They can buy one in the member area: ${noClass.packs.map((p) => p.name).join(', ')}.`}
      </Notice>}
      {noClass && <Checkbox label="Give them the place without using a class" hint="Recorded on the place. Their pack isn't touched."
                            checked={free} onChecked={setFree} />}
      <Checkbox label="Email them a confirmation" checked={notify} onChecked={setNotify} />
    </FormBox>
  );
}

function CancelSession({ s, people, onDone, onClose }: { s: GroupSession; people: number; onDone: () => void; onClose: () => void }) {
  const [reason, setReason] = useState('');
  const [notify, setNotify] = useState(true);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api(`/sessions/${s.id}/cancel`, 'POST', { reason, notify });
    onDone();
  });
  return (
    <FormBox title={`Cancel this ${s.title}?`} intro={people ? `${people} ${people === 1 ? 'person loses their place' : 'people lose their places'}.` : 'Nobody has booked it yet.'}
             action="Yes, cancel it" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose} close="Keep it">
      <TextArea label="Reason (included in their email)" value={reason} onValue={setReason} rows={2} />
      {people > 0 && <Checkbox label="Email everyone booked" checked={notify} onChecked={setNotify} />}
    </FormBox>
  );
}

/** This session only: its time, who runs it, its room, its places, a note for the team. */
function Change({ s, zone, onSaved }: { s: GroupSession; zone: string; onSaved: () => void }) {
  const staff = useStaff();
  const owner = useManages();
  const at = partsIn(s.start_utc, zone);
  const [date, setDate] = useState(at.date);
  const [time, setTime] = useState(at.time);
  const [userId, setUserId] = useState(s.user_id);
  const [roomId, setRoomId] = useState(s.room_id ?? '');
  const [capacity, setCapacity] = useState(String(s.capacity));
  const [note, setNote] = useState(s.note);
  const [notify, setNotify] = useState(true);
  const [result, setResult] = useState<string | null>(null);
  const [team] = useLoad(() => (owner ? api<{ data: TeamMember[] }>('/users') : Promise.resolve({ data: [] })));
  const [rooms] = useLoad(() => api<{ data: Room[] }>('/rooms'));
  const moved = date !== at.date || time !== at.time;
  const { busy, error, onSubmit } = useSubmit(async () => {
    setResult(null);
    const changed = await api<GroupSession & { over: number }>(`/sessions/${s.id}`, 'PATCH', {
      ...(moved ? { start: instant(date, time, zone) } : {}),
      user_id: userId,
      room_id: roomId,
      capacity: Number(capacity),
      note,
      notify,
    });
    setResult(changed.over ? `Saved. ${changed.over} more ${changed.over === 1 ? 'person is' : 'people are'} booked than it now has places for.` : 'Saved.');
    onSaved();
  });
  const people = team.state === 'ready' ? team.data.data.filter((m) => m.active || m.id === s.user_id) : [];
  const roomList = rooms.state === 'ready' ? rooms.data.data.filter((r) => r.active || r.id === s.room_id) : [];
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <p class="muted">Changes this session only{s.timetable_id ? '; the timetable stays as it is' : ''}.</p>
      {error && <Notice tone="error">{error}</Notice>}
      {result && <Notice tone="success">{result}</Notice>}
      <div class="form-grid">
        <Field label="Date" type="date" value={date} onValue={setDate} required />
        <Field label="Starts" type="time" value={time} onValue={setTime} required />
        {people.length > 1 && <Select label="Run by" value={userId} onValue={setUserId} options={people.map((m) => [m.id, m.name])} />}
        {roomList.length > 0 && (
          <Select label="Room" value={roomId} onValue={setRoomId}
                  options={[['', 'No room'], ...roomList.map((r): [string, string] => [r.id, `${r.name} (holds ${r.capacity})`])]} />
        )}
        <Field label="Places" type="number" value={capacity} onValue={setCapacity} required />
      </div>
      <TextArea label="Note, just for your team" value={note} onValue={setNote} rows={2} />
      {(moved || userId !== s.user_id) && s.booked > 0 && (
        <Checkbox label={`Email the ${s.booked} booked about the ${moved ? 'new time' : `change of ${staff.oneLower}`}`} checked={notify} onChecked={setNotify} />
      )}
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

const ACTIONS: Record<string, string> = {
  'session.created': 'Added',
  'session.changed': 'Changed',
  'session.cancelled': 'Cancelled',
};

function History({ s }: { s: GroupSession }) {
  return (
    <section class="card">
      <ul class="plain-list small">
        {(s.history ?? []).map((h) => (
          <li key={h.id}>
            <span>{ACTIONS[h.action] ?? h.action} · {h.actor_name ?? (h.actor.startsWith('api:') ? 'an API key' : h.actor)}</span>
            <span class="muted">{formatDate(h.at)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

const STEPS = ['Which', 'When', 'Where'];

/** Adding one session of a group, a step at a time. */
export function NewSession({ onClose }: { onClose: () => void }) {
  const { session } = useSession();
  const owner = useManages();
  const zone = session.user.time_zone;
  const asked = new URLSearchParams(location.search);
  const [types] = useLoad(() => api<{ data: BookingType[] }>(`/types${owner ? '?everyone=true' : ''}`));
  const [team] = useLoad(() => (owner ? api<{ data: TeamMember[] }>('/users') : Promise.resolve({ data: [] })));
  const [rooms] = useLoad(() => api<{ data: Room[] }>('/rooms'));
  const [step, setStep] = useState(0);
  const [reached, setReached] = useState(0);
  const [typeId, setTypeId] = useState('');
  const [date, setDate] = useState(asked.get('date') ?? dateIn(new Date(), zone));
  const [time, setTime] = useState('09:00');
  const [userId, setUserId] = useState('');
  const [roomId, setRoomId] = useState('');
  const [capacity, setCapacity] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const groups = types.state === 'ready' ? types.data.data.filter((t) => t.active && t.kind === 'group') : [];
  const kind = groups.find((t) => t.id === typeId) ?? groups[0];
  const roomList = rooms.state === 'ready' ? rooms.data.data.filter((r) => r.active) : [];
  const room = roomList.find((r) => r.id === roomId);
  const people = team.state === 'ready' ? team.data.data.filter((m) => m.active) : [];
  const go = (n: number) => { setStep(n); setReached((r) => Math.max(r, n)); };
  const submit = async (event: Event) => {
    event.preventDefault();
    setError(null);
    if (step < 2) return go(step + 1);
    setBusy(true);
    try {
      const made = await api<GroupSession>('/sessions', 'POST', {
        type_id: kind!.id,
        start: instant(date, time, zone),
        user_id: userId || kind!.user_id,
        room_id: roomId || null,
        capacity: capacity ? Number(capacity) : null,
      });
      sidesChanged();
      navigate(`/sessions/${made.id}`, { replace: true });
    } catch (e) {
      setError(describe(e));
      setBusy(false);
    }
  };
  const places = capacity || String(kind ? (room ? Math.min(room.capacity, kind.capacity) : kind.capacity) : '');
  return (
    <Modal title="New session" intro="One session of a group, on one day." onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => void submit(e)}>
        <Steps label="New session" steps={STEPS} at={step} reached={reached} onStep={(n) => { if (n <= reached) setStep(n); }} />
        <div class="ui-modal__body">
          <div class="form">
            {error && <Notice tone="error">{error}</Notice>}
            {step === 0 && (
              <Loading result={types}>
                {() => (groups.length === 0 ? (
                  <Notice>First, <Link href="/types/new">make a booking type</Link> that's a place in a group.</Notice>
                ) : (
                  <div class="presets presets--grid">
                    {groups.map((t) => (
                      <button key={t.id} type="button" class={`preset${t.id === kind?.id ? ' is-active' : ''}`} aria-pressed={t.id === kind?.id}
                              onClick={() => setTypeId(t.id)}>
                        <strong>{t.name}</strong>
                        <small>{duration(t.duration)} · {t.capacity} places{owner && t.user_name ? ` · ${t.user_name}` : ''}</small>
                      </button>
                    ))}
                  </div>
                ))}
              </Loading>
            )}
            {step === 1 && (
              <div class="form-grid">
                <Field label="Date" type="date" value={date} onValue={setDate} required />
                <Field label="Starts" type="time" value={time} onValue={setTime} required
                       hint={kind ? `Runs ${duration(kind.duration)}.` : undefined} />
              </div>
            )}
            {step === 2 && kind && (
              <div class="form-grid">
                {people.length > 1 && (
                  <Select label="Run by" value={userId || kind.user_id} onValue={setUserId} options={people.map((m) => [m.id, m.name])} />
                )}
                {roomList.length > 0 && (
                  <Select label="Room" value={roomId} onValue={setRoomId}
                          options={[['', 'No room'], ...roomList.map((r): [string, string] => [r.id, `${r.name} (holds ${r.capacity})`])]} />
                )}
                <Field label="Places" type="number" value={places} onValue={setCapacity} required />
              </div>
            )}
          </div>
        </div>
        <div class="ui-modal__foot">
          <Button type="submit" variant="primary" busy={busy} disabled={!kind}>{step < 2 ? 'Next' : 'Add it'}</Button>
          <span class="row-actions">
            {step > 0 && <Button onClick={() => setStep(step - 1)}>Back</Button>}
            <Button onClick={onClose}>Cancel</Button>
          </span>
        </div>
      </form>
    </Modal>
  );
}
