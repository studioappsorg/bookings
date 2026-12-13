/**
 * Bookings ·
 * web/src/public/Classes.tsx
 *
 * Classes for customers, no login needed:
 *
 *   /book/classes            every listed group's sessions, a week at a time, with places left
 *   /book/classes/<group>    one group's
 *   /book/session/<id>       one session: details, then booked
 *
 * Times are in the customer's own zone. Both lists embed on a website (?embed=1).
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { useState } from 'preact/hooks';
import { api, ApiError } from '../api';
import { ZonePicker } from '../pickers';
import { oneOf, usePref } from '../prefs';
import { Link } from '../router';
import { addDays, browserZone, dateIn, duration, formatDay, formatTime, type Hours } from '../time';
import { Button, Checkbox, Loading, Notice, useLoad, useSubmit } from '../ui';
import { embedded, Place, PublicFrame, QuestionField, type PublicOrg, type PublicType } from './index';
import { Manage } from './Manage';

export interface PublicSession {
  id: string;
  title: string;
  type_slug: string;
  colour: string;
  start_utc: string;
  end_utc: string;
  with: string;
  room: string | null;
  places_left: number;
  full: boolean;
  open: boolean;
  /** Needs a pack or membership: booked in the member area, signed in there. */
  members_url?: string | null;
  /** A full class has a waiting list. */
  waitlist?: boolean;
}

interface Week {
  organisation: PublicOrg;
  time_zone: string;
  groups: Array<PublicType & { capacity: number }>;
  group: PublicType | null;
  days: Record<string, PublicSession[]>;
}

const validHours = oneOf<Hours>('12h', '24h');
/** Links stay inside the frame on a website. (Worked out when used: this module and index.tsx import each other.) */
const embedSuffix = () => (embedded ? '?embed=1' : '');

export function ClassesPage({ group }: { group?: string }) {
  const suffix = embedSuffix();
  const [zone, setZone] = useState(browserZone());
  const [hours, setHours] = usePref<Hours>('hours', '24h', validHours);
  const today = dateIn(new Date(), zone);
  const [first, setFirst] = useState(today);
  const [week] = useLoad(
    () => api<Week>(`/public/classes?start=${first}&days=7&tz=${encodeURIComponent(zone)}${group ? `&group=${encodeURIComponent(group)}` : ''}`),
    [first, zone, group],
  );
  const days = Array.from({ length: 7 }, (_, i) => addDays(first, i));
  const data = week.state === 'ready' ? week.data : null;
  if (week.state === 'error') {
    return <PublicFrame org={null}><div class="card public__card"><Notice tone="error">{week.error}</Notice></div></PublicFrame>;
  }
  return (
    <PublicFrame org={data?.organisation ?? null}>
      <div class="card public__card public__classes">
        <div class="public__classes-head">
          <div>
            {!embedded && group && <Link href={`/book/classes${suffix}`} class="small">← All classes</Link>}
            <h1>{data?.group?.name ?? 'Classes'}</h1>
            {data?.group?.description && <p class="public__description">{data.group.description}</p>}
          </div>
          <div class="public__classes-nav">
            <button type="button" class="icon-button" aria-label="Earlier" disabled={first <= today} onClick={() => setFirst(addDays(first, -7) < today ? today : addDays(first, -7))}>‹</button>
            <strong>{formatDay(first, 'short')} – {formatDay(addDays(first, 6), 'short')}</strong>
            <button type="button" class="icon-button" aria-label="Later" onClick={() => setFirst(addDays(first, 7))}>›</button>
          </div>
        </div>
        {!group && data && data.groups.length > 1 && (
          <div class="chips public__group-filter">
            {data.groups.map((g) => (
              <Link key={g.slug} class="chip" href={`/book/classes/${g.slug}${suffix}`} style={{ '--type-colour': g.colour }}>{g.name}</Link>
            ))}
          </div>
        )}
        <Loading result={week}>
          {() => data && (
            <div class="public__days">
              {days.map((d) => {
                const sessions = data.days[d] ?? [];
                return (
                  <section key={d} class={`public__day${sessions.length ? '' : ' is-empty'}`}>
                    <h2>{formatDay(d, 'short')}</h2>
                    {sessions.length === 0 && <p class="muted small">No classes</p>}
                    {sessions.map((s) => (
                      <div key={s.id} class={`public__session${s.full || !s.open ? ' is-off' : ''}`} style={{ '--type-colour': s.colour }}>
                        <span class="public__session-time">{formatTime(s.start_utc, zone, hours)}</span>
                        <span class="public__session-what">
                          <strong>{s.title}</strong>
                          <span class="muted small">{[s.with, s.room].filter(Boolean).join(' · ')} · {duration((Date.parse(s.end_utc) - Date.parse(s.start_utc)) / 60000)}</span>
                        </span>
                        <span class="public__session-book">
                          {s.full ? <span class="badge">Full</span>
                            : !s.open ? <span class="muted small">Closed</span>
                            : <>
                                <span class="muted small">{s.places_left} {s.places_left === 1 ? 'place' : 'places'} left</span>
                                {s.members_url
                                  ? <a class="btn btn--primary" href={s.members_url} target="_top">Book</a>
                                  : <Link class="btn btn--primary" href={`/book/session/${s.id}${suffix}`}>Book</Link>}
                              </>}
                        </span>
                      </div>
                    ))}
                  </section>
                );
              })}
            </div>
          )}
        </Loading>
        <div class="public__settings">
          <ZonePicker label="Times shown in" value={zone} onValue={setZone} />
          <label class="field">
            <span>Clock</span>
            <select value={hours} onChange={(e) => setHours(e.currentTarget.value as Hours)}>
              <option value="24h">24-hour</option><option value="12h">12-hour</option>
            </select>
          </label>
        </div>
      </div>
    </PublicFrame>
  );
}

interface SessionPage extends PublicSession {
  group: PublicType;
  organisation: PublicOrg;
}

export function SessionBooking({ id }: { id: string }) {
  const suffix = embedSuffix();
  const [page, reload] = useLoad(() => api<SessionPage>(`/public/sessions/${id}`), [id]);
  const [zone] = useState(browserZone());
  const [hours] = usePref<Hours>('hours', '24h', validHours);
  const [token, setToken] = useState<string | null>(null);
  if (token) return <Manage token={token} justBooked />;
  if (page.state === 'error') {
    return (
      <PublicFrame org={null}>
        <div class="card public__card"><Notice tone="error">{page.error}</Notice>
          <p><Link href={`/book/classes${suffix}`}>See the other classes</Link></p></div>
      </PublicFrame>
    );
  }
  if (page.state !== 'ready') return null;
  const s = page.data;
  const kind = s.group;
  return (
    <PublicFrame org={s.organisation}>
      <div class="card public__card public__booking">
        <aside class="public__about" style={{ '--type-colour': s.colour }}>
          {!embedded && <Link href={`/book/classes/${s.type_slug}${suffix}`} class="small">← {kind.name} classes</Link>}
          <h1>{s.title}</h1>
          <div class="public__chosen">
            <strong>{formatDay(dateIn(s.start_utc, zone))}</strong>
            <span>{formatTime(s.start_utc, zone, hours)} – {formatTime(s.end_utc, zone, hours)}</span>
            <span class="muted small">{zone.replace(/_/g, ' ')}</span>
          </div>
          <p class="public__facts">
            <span>With {s.with}{s.room ? `, ${s.room}` : ''}</span>
            <Place kind={kind.location_kind} location={kind.location} direction={kind.phone_direction} />
            <span>{s.full ? 'Full' : `${s.places_left} ${s.places_left === 1 ? 'place' : 'places'} left`}</span>
          </p>
          {kind.description && <p class="public__description">{kind.description}</p>}
        </aside>
        <div class="public__step">
          {s.full && s.waitlist && s.members_url ? (
            <div class="public__members">
              <p>This class is full. Join its waiting list in the member area: if a place comes free, it's offered to the first in line.</p>
              <a class="btn btn--primary" href={s.members_url} target="_top">Join the waiting list</a>
            </div>
          ) : s.full && s.waitlist ? (
            <WaitForm id={s.id} zone={zone} />
          ) : s.full ? (
            <Notice>This class is full. <Link href={`/book/classes/${s.type_slug}${suffix}`}>See other times</Link>.</Notice>
          ) : !s.open ? (
            <Notice>Booking for this class has closed.</Notice>
          ) : s.members_url ? (
            <div class="public__members">
              <p>This class needs a class pack or membership. Sign in to the member area to book it with yours, or to buy one.</p>
              <a class="btn btn--primary" href={s.members_url} target="_top">Book in the member area</a>
            </div>
          ) : (
            <PlaceForm id={s.id} kind={kind} zone={zone} onBooked={setToken} onFull={reload} />
          )}
        </div>
      </div>
    </PublicFrame>
  );
}

function WaitForm({ id, zone }: { id: string; zone: string }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [website, setWebsite] = useState('');
  const [joined, setJoined] = useState<{ position: number | null; status: string } | null>(null);
  const { busy, error, onSubmit } = useSubmit(async () => {
    setJoined(await api<{ position: number | null; status: string }>(`/public/sessions/${id}/wait`, 'POST', { name, email, time_zone: zone, website }));
  });
  if (joined) {
    return (
      <div class="public__members" role="status">
        <h2>You're on the waiting list</h2>
        <p>{joined.status === 'offered'
          ? `A place has come free, and it's yours: we've emailed ${email} a link to take it.`
          : `You're number ${joined.position ?? 1} in line. If a place comes free we'll email ${email}, and it's yours if you take it in time.`}</p>
      </div>
    );
  }
  return (
    <form class="form public__form" onSubmit={onSubmit}>
      <h2>This class is full</h2>
      <p class="muted">Join the waiting list. If a place comes free, the first in line is emailed and has a little while to take it.</p>
      {error && <Notice tone="error">{error}</Notice>}
      <label class="field"><span>Name</span><input value={name} onInput={(e) => setName(e.currentTarget.value)} autoComplete="name" required /></label>
      <label class="field"><span>Email</span><input type="email" value={email} onInput={(e) => setEmail(e.currentTarget.value)} autoComplete="email" required /></label>
      <label class="trap" aria-hidden="true">Website<input tabIndex={-1} autoComplete="off" value={website} onInput={(e) => setWebsite(e.currentTarget.value)} /></label>
      <Button type="submit" variant="primary" busy={busy}>Join the waiting list</Button>
    </form>
  );
}

function PlaceForm({ id, kind, zone, onBooked, onFull }: {
  id: string; kind: PublicType; zone: string; onBooked: (token: string) => void; onFull: () => void;
}) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [answers, setAnswers] = useState<Record<string, string | boolean>>({});
  const [newsletter, setNewsletter] = useState(false);
  const [website, setWebsite] = useState('');
  const { busy, error, onSubmit } = useSubmit(async () => {
    try {
      const made = await api<{ token: string }>(`/public/sessions/${id}/book`, 'POST', {
        name, email, phone, time_zone: zone, answers, newsletter, website,
      });
      onBooked(made.token);
    } catch (e) {
      if (e instanceof ApiError && e.slug === 'session-full') return onFull();
      throw e;
    }
  });
  return (
    <form class="form public__form" onSubmit={onSubmit}>
      <h2>Your details</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <label class="field"><span>Name</span><input value={name} onInput={(e) => setName(e.currentTarget.value)} autoComplete="name" required /></label>
      <label class="field"><span>Email</span><input type="email" value={email} onInput={(e) => setEmail(e.currentTarget.value)} autoComplete="email" required />
        <small class="muted">Your confirmation goes here, with a link to cancel if you can't come.</small></label>
      <label class="field"><span>Phone <span class="muted">(optional)</span></span><input type="tel" value={phone} onInput={(e) => setPhone(e.currentTarget.value)} autoComplete="tel" /></label>
      {kind.questions.map((q) => (
        <QuestionField key={q.id} question={q} value={answers[q.id]} onValue={(v) => setAnswers({ ...answers, [q.id]: v })} />
      ))}
      {kind.newsletter && (
        <Checkbox label="Send me the newsletter" hint="Occasional news. Unsubscribe any time." checked={newsletter} onChecked={setNewsletter} />
      )}
      {/* People never see this; bots fill it in. */}
      <label class="trap" aria-hidden="true">Website<input tabIndex={-1} autoComplete="off" value={website} onInput={(e) => setWebsite(e.currentTarget.value)} /></label>
      <Button type="submit" variant="primary" busy={busy}>Book my place</Button>
    </form>
  );
}

