/**
 * Bookings ·
 * web/src/pages/Instructors.tsx
 *
 * The staff page (named by the business: Instructors, Stylists, Team members…): who takes what in a week, their hours this week and month, and the classes that
 * need cover (whoever runs them is away or switched off). A schedule, not pay.
 *
 * The owner and managers add and remove instructors here, one step each. An instructor needn't
 * sign in: they get their calendar link and the Sunday email. Behind StudioHub, "Can sign in"
 * has the hub invite them; removing one hands their classes on and takes Bookings away.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { useState } from 'preact/hooks';
import { api } from '../api';
import { FormBox } from '../box';
import { HUB, Link } from '../router';
import { useIsOwner, useManages, useSession, useStaff } from '../session';
import { addDays, dateIn, formatDay, formatTime, type Hours } from '../time';
import { Button, Checkbox, describe, EmptyState, Field, Loading, Notice, PageHeader, Select, useLoad, useSubmit } from '../ui';

interface Taught {
  id: string; title: string; start_utc: string; end_utc: string; room: string | null; booked: number; capacity: number;
  teacher: string; user_id: string; needs_cover: boolean;
}
interface Instructor {
  id: string; name: string; email: string; classes: Taught[]; hours_week: number; hours_month: number;
  weekly_email: boolean; class_emails: boolean; has_link: boolean; role: string; signs_in: boolean; invited: boolean;
}
interface Overview { week: string; month: string; time_zone: string; people: Instructor[]; needs_cover: Taught[] }

const hoursText = (h: number) => `${h % 1 ? h.toFixed(1) : h} ${h === 1 ? 'hour' : 'hours'}`;

export function Instructors() {
  const { session } = useSession();
  const staff = useStaff();
  const manages = useManages();
  const owner = useIsOwner();
  const zone = session.organisation.time_zone;
  const hours = session.organisation.time_format as Hours;
  const [week, setWeek] = useState(dateIn(new Date(), zone));
  const [found, reload] = useLoad(() => api<Overview>(`/instructors?week=${week}`), [week]);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<Instructor | null>(null);
  const [said, setSaid] = useState<{ tone: 'success' | 'error'; words: string } | null>(null);
  const when = (t: Taught) => `${formatDay(dateIn(t.start_utc, zone), 'short')}, ${formatTime(t.start_utc, zone, hours)}`;
  const tell = (tone: 'success' | 'error', words: string) => { setSaid({ tone, words }); reload(); };
  const sendLink = (p: Instructor) => api(`/users/${p.id}/calendar-link/send`, 'POST')
    .then(() => tell('success', `${p.name}'s calendar link is on its way to ${p.email}.`))
    .catch((e: unknown) => tell('error', describe(e)));
  const weekly = (p: Instructor, on: boolean) => api(`/users/${p.id}`, 'PATCH', { weekly_email: on })
    .then(() => reload()).catch((e: unknown) => tell('error', describe(e)));
  return (
    <>
      <PageHeader title={staff.many} intro={`Your ${staff.manyLower}: what's on the timetable for each of them, their hours, and anything that needs cover.`}
        actions={manages ? <Button variant="primary" onClick={() => setAdding(true)}>Add {staff.oneLower}</Button> : undefined} />
      {said && <Notice tone={said.tone}>{said.words}</Notice>}
      <Loading result={found}>{() => {
        if (found.state !== 'ready') return null;
        const o = found.data;
        return (
          <>
            <div class="toolbar calendar-toolbar">
              <div class="calendar-nav">
                <button type="button" class="icon-button" aria-label="The week before" onClick={() => setWeek(addDays(o.week, -7))}>‹</button>
                <Button onClick={() => setWeek(dateIn(new Date(), zone))}>This week</Button>
                <button type="button" class="icon-button" aria-label="The week after" onClick={() => setWeek(addDays(o.week, 7))}>›</button>
                <strong>Week of {formatDay(o.week)}</strong>
              </div>
            </div>
            {o.needs_cover.length > 0 && (
              <section class="card cover">
                <h2>Needs cover</h2>
                <ul class="plain-list">{o.needs_cover.map((t) => (
                  <li key={t.id}><span><strong>{t.title}</strong> <span class="muted">{when(t)} · {t.teacher} is away</span></span>
                    <Link class="btn" href={`/sessions/${t.id}`}>Choose who covers</Link></li>
                ))}</ul>
              </section>
            )}
            {o.people.length === 0 ? <EmptyState title={`No ${staff.manyLower} yet`}>{`Add your first ${staff.oneLower}: a name and an email is all it takes.`}</EmptyState> : (
              <div class="instructors">
                {o.people.map((p) => (
                  <section key={p.id} class="card">
                    <h2 class="instructor-name">{p.name}</h2>
                    <p class="muted small instructor-meta">{p.email} · {p.signs_in ? 'Signs in to Bookings' : p.invited ? 'Invited to sign in' : "Doesn't sign in"}<br />
                      {hoursText(p.hours_week)} this week · {hoursText(p.hours_month)} in {o.month}</p>
                    {p.classes.length === 0 ? <p class="muted">Nothing on the timetable this week.</p> : (
                      <ul class="plain-list">{p.classes.map((t) => (
                        <li key={t.id}><Link href={`/sessions/${t.id}`}>{t.title}</Link>
                          <span class="muted small">{when(t)}{t.room ? ` · ${t.room}` : ''} · {t.booked}/{t.capacity}{t.needs_cover ? ' · needs cover' : ''}</span></li>
                      ))}</ul>
                    )}
                    {manages && (
                      <div class="instructor-actions">
                        {owner && <label class="inline-check"><input type="checkbox" checked={p.weekly_email} onChange={(e) => void weekly(p, e.currentTarget.checked)} /> Sunday email of their week</label>}
                        <span class="row-actions">
                          <Button onClick={() => void sendLink(p)}>{p.has_link ? 'Send calendar link again' : 'Send calendar link'}</Button>
                          {p.id !== session.user.id && p.role !== 'owner' && <Button variant="danger" onClick={() => setRemoving(p)}>Remove</Button>}
                        </span>
                      </div>
                    )}
                  </section>
                ))}
              </div>
            )}
            {removing && <RemoveInstructor staff={staff} who={removing} team={o.people.filter((x) => x.id !== removing.id)} onClose={() => setRemoving(null)}
              onDone={(words) => { setRemoving(null); tell('success', words); }} />}
          </>
        );
      }}</Loading>
      {adding && <AddInstructor staff={staff} onClose={() => setAdding(false)} onDone={(tone, words) => { setAdding(false); tell(tone, words); }} />}
    </>
  );
}

type Staff = ReturnType<typeof useStaff>;

function AddInstructor({ staff, onClose, onDone }: { staff: Staff; onClose: () => void; onDone: (tone: 'success' | 'error', words: string) => void }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [signIn, setSignIn] = useState(false);
  const [weekly, setWeekly] = useState(true);
  const [link, setLink] = useState(true);
  const { busy, error, onSubmit } = useSubmit(async () => {
    const r = await api<{ invited: boolean; problem: string }>('/instructors', 'POST', { name, email, sign_in: signIn, weekly_email: weekly, send_link: link });
    const first = name.trim().split(' ')[0];
    const done = [`${name.trim()} is on the team now. Put them on the timetable under Availability › Timetable, or give them hours under Availability.`];
    if (r.invited) done.push(`StudioHub has emailed ${first} an invite to sign in.`);
    if (link && !r.problem) done.push(`Their calendar link is on its way.`);
    onDone(r.problem ? 'error' : 'success', [...done, r.problem].filter(Boolean).join(' '));
  });
  return (
    <FormBox title={`Add ${staff.oneLower}`} intro="They can be booked straight away. Signing in is only needed if they'll use Bookings themselves."
      action={`Add ${staff.oneLower}`} busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} required hint="For their calendar link and emails." />
      </div>
      {HUB
        ? <Checkbox label="Can sign in to Bookings" checked={signIn} onChecked={setSignIn}
            hint="StudioHub emails them an invite. They'll see their own classes and rosters, and take attendance." />
        : <p class="muted small">To give them a sign-in, add them in Settings › Team instead.</p>}
      <Checkbox label="Email them their calendar link now" checked={link} onChecked={setLink} hint="One tap on their phone puts their classes in their calendar." />
      <Checkbox label="Email them next week's classes each Sunday" checked={weekly} onChecked={setWeekly} />
    </FormBox>
  );
}

function RemoveInstructor({ staff, who, team, onClose, onDone }: {
  staff: Staff; who: Instructor; team: Instructor[]; onClose: () => void; onDone: (words: string) => void;
}) {
  const [handTo, setHandTo] = useState('');
  const [notify, setNotify] = useState(true);
  const coming = who.classes.length;
  const { busy, error, onSubmit } = useSubmit(async () => {
    const r = await api<{ handed: number; needs_cover: number }>(`/instructors/${who.id}/remove`, 'POST', { hand_to: handTo, notify });
    const to = team.find((t) => t.id === handTo)?.name;
    const parts = [`${who.name} has been removed.`];
    if (r.handed) parts.push(`${r.handed} ${r.handed === 1 ? 'class is' : 'classes are'} now taught by ${to}.`);
    if (r.needs_cover) parts.push(`${r.needs_cover} ${r.needs_cover === 1 ? 'class needs' : 'classes need'} cover: they're listed at the top of this page.`);
    onDone(parts.join(' '));
  });
  return (
    <FormBox title={`Remove ${who.name}?`} action={`Remove ${who.name.split(' ')[0]}`} danger busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}
      intro={<>Their past classes keep their name.{HUB && who.signs_in ? ' They can no longer open Bookings; anything else they use in StudioHub stays as it is.' : ''}</>}>
      <Select label="Who takes their classes" value={handTo} onValue={setHandTo} options={[
        ['', 'Nobody yet: show them as needing cover'], ...team.map((t): [string, string] => [t.id, t.name]),
      ]} hint={coming ? `They have ${coming} ${coming === 1 ? 'class' : 'classes'} this week, and their timetable goes on after that.` : 'Their timetable entries move too.'} />
      {handTo && <Checkbox label={`Tell people booked about the new ${staff.oneLower}`} checked={notify} onChecked={setNotify} />}
    </FormBox>
  );
}
