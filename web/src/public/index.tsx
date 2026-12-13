/**
 * Bookings ·
 * web/src/public/index.tsx
 *
 * The pages customers see, no login needed:
 *
 *   /book/                      everyone who can be booked (/book works too)
 *   /book/<person>              their booking types
 *   /book/<person>/<type>       choose a time, give details, done
 *   /book/offer/<token>         a place offered from a waiting list: take it or let it go
 *   /manage/<token>             the private link from the confirmation: see, move or cancel
 *
 * `?embed=1` drops the header, for showing inside another website (see embed.js).
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import type { ComponentChildren, JSX } from 'preact';
import { useEffect, useState } from 'preact/hooks';
import { api, ApiError, type LocationKind, type Question } from '../api';
import { usePref, oneOf } from '../prefs';
import { Link, match } from '../router';
import { browserZone, duration, formatDay, formatTime, dateIn, type Hours } from '../time';
import { Button, Checkbox, Notice, useLoad, useSubmit } from '../ui';
import { ClassesPage, SessionBooking } from './Classes';
import { Offer } from './Offer';
import { Manage } from './Manage';
import { TimePicker } from './Picker';

export interface PublicOrg {
  name: string;
  accent: string;
  logo_url: string;
  website: string;
  time_format: Hours;
  week_starts: number;
}

export interface PublicType {
  slug: string;
  name: string;
  description: string;
  colour: string;
  duration: number;
  durations: number[];
  location_kind: LocationKind;
  location: string;
  phone_direction: 'we_call' | 'they_call';
  questions: Question[];
  requires_approval: boolean;
  newsletter: boolean;
  max_days_ahead: number;
}

interface PublicUser {
  name: string;
  slug: string;
  time_zone: string;
}

export const embedded = new URLSearchParams(location.search).get('embed') === '1';

export function publicPage(path: string): JSX.Element | null {
  let found: Record<string, string> | null;
  if (path === '/book' || path === '/book/') return <OrgPage />;
  // Classes first: their addresses would otherwise read as a person and a booking type.
  if (path === '/book/classes') return <ClassesPage />;
  if ((found = match('/book/classes/:group', path))) return <ClassesPage key={found.group} group={found.group!} />;
  if ((found = match('/book/session/:id', path))) return <SessionBooking key={found.id} id={found.id!} />;
  if ((found = match('/book/offer/:token', path))) return <Offer key={found.token} token={found.token!} />;
  if ((found = match('/book/:user', path))) return <UserPage key={found.user} slug={found.user!} />;
  if ((found = match('/book/:user/:type', path))) return <TypePage key={path} slug={found.user!} type={found.type!} />;
  if ((found = match('/manage/:token', path))) return <Manage key={found.token} token={found.token!} />;
  return null;
}

/** The page around everything public: the organisation's logo and name, in its colour. */
export function PublicFrame({ org, children }: { org: PublicOrg | null; children: ComponentChildren }) {
  useEffect(() => {
    if (org?.accent) {
      document.documentElement.style.setProperty('--ui-accent', org.accent);
      document.documentElement.style.setProperty('--ui-accent-hover', org.accent);
    }
    if (org?.name) document.title = org.name;
  }, [org?.accent, org?.name]);
  useEffect(() => {
    if (!embedded || window.parent === window) return;
    // Tell the page we're embedded in how tall we are, so it can size the frame (embed.js).
    const send = () => window.parent.postMessage({ bookings: 'height', height: document.body.scrollHeight }, '*');
    const observer = new ResizeObserver(send);
    observer.observe(document.body);
    send();
    return () => observer.disconnect();
  }, []);
  return (
    <div class={`public${embedded ? ' public--embedded' : ''}`}>
      {!embedded && org && (
        <header class="public__head">
          {org.logo_url ? <img src={org.logo_url} alt="" class="public__logo" /> : null}
          <span class="public__org">
            {org.website ? <a href={org.website}>{org.name}</a> : org.name}
          </span>
        </header>
      )}
      <main class="public__main">{children}</main>
      {!embedded && <footer class="public__foot muted small">Booking by Bookings</footer>}
    </div>
  );
}

function Problem({ result }: { result: { state: string; error?: string } }) {
  return result.state === 'error' ? (
    <PublicFrame org={null}>
      <div class="card public__card"><Notice tone="error">{result.error}</Notice></div>
    </PublicFrame>
  ) : null;
}

export function Place({ kind, location, direction }: { kind: LocationKind; location: string; direction: string }) {
  switch (kind) {
    case 'in_person':
      return <span>📍 {location || 'In person'}</span>;
    case 'phone':
      return <span>📞 {direction === 'they_call' && location ? `Call ${location}` : direction === 'they_call' ? 'You call us' : "We'll call you"}</span>;
    case 'jitsi':
    case 'url':
      return location ? <span>🎥 <a href={location} target="_blank" rel="noopener">{location}</a></span> : <span>🎥 Video call</span>;
    case 'ask':
      return <span>📍 {location || 'Where you choose'}</span>;
  }
}

function OrgPage() {
  const [page] = useLoad(() => api<{ organisation: PublicOrg; people: Array<PublicUser & { types: PublicType[] }>; groups: PublicType[] }>('/public/page'));
  if (page.state !== 'ready') return <Problem result={page} />;
  const { organisation, people, groups } = page.data;
  const suffix = embedded ? '?embed=1' : '';
  return (
    <PublicFrame org={organisation}>
      <div class="card public__card">
        <h1>Book with {organisation.name}</h1>
        {people.length === 0 && groups.length === 0 && <p class="muted">There's nothing to book at the moment.</p>}
        {groups.length > 0 && (
          <section class="public__person">
            <h2>Classes</h2>
            <ul class="public__types">
              <li>
                <Link href={`/book/classes${suffix}`}>
                  <strong>See the timetable</strong>
                  <span class="muted small">{groups.map((g) => g.name).join(', ')}</span>
                </Link>
              </li>
            </ul>
          </section>
        )}
        {people.map((p) => (
          <section key={p.slug} class="public__person">
            <h2>{p.name}</h2>
            <TypeLinks user={p.slug} types={p.types} />
          </section>
        ))}
      </div>
    </PublicFrame>
  );
}

function TypeLinks({ user, types }: { user: string; types: PublicType[] }) {
  const suffix = embedded ? '?embed=1' : '';
  return (
    <ul class="public__types">
      {types.map((t) => (
        <li key={t.slug} style={{ '--type-colour': t.colour }}>
          <Link href={`/book/${user}/${t.slug}${suffix}`}>
            <strong>{t.name}</strong>
            <span class="muted small">{t.durations.map(duration).join(' / ')}</span>
            {t.description && <span class="muted small public__desc">{t.description}</span>}
          </Link>
        </li>
      ))}
    </ul>
  );
}

function UserPage({ slug }: { slug: string }) {
  const [page] = useLoad(() => api<{ organisation: PublicOrg; user: PublicUser; types: PublicType[] }>(`/public/users/${slug}`));
  if (page.state !== 'ready') return <Problem result={page} />;
  const { organisation, user, types } = page.data;
  return (
    <PublicFrame org={organisation}>
      <div class="card public__card">
        <h1>{user.name}</h1>
        {types.length ? <TypeLinks user={user.slug} types={types} /> : <p class="muted">There's nothing to book at the moment.</p>}
      </div>
    </PublicFrame>
  );
}

const validHours = oneOf<Hours>('12h', '24h');

type Step = { kind: 'pick' } | { kind: 'details'; start: string } | { kind: 'done'; token: string };

function TypePage({ slug, type }: { slug: string; type: string }) {
  const [page] = useLoad(() => api<{ organisation: PublicOrg; user: PublicUser; type: PublicType }>(`/public/users/${slug}/types/${type}`));
  const [zone, setZone] = useState(browserZone());
  const [length, setLength] = useState<number | null>(null);
  const [step, setStep] = useState<Step>({ kind: 'pick' });
  const [taken, setTaken] = useState(false);
  const [hours, setHours] = usePref<Hours>('hours', '24h', validHours);
  if (page.state !== 'ready') return <Problem result={page} />;
  const { organisation, user, type: kind } = page.data;
  const minutes = length ?? kind.duration;
  if (step.kind === 'done') return <Manage token={step.token} justBooked />;
  const source = `/public/users/${slug}/types/${type}/slots${minutes !== kind.duration ? `?duration=${minutes}` : ''}`;

  return (
    <PublicFrame org={organisation}>
      <div class="card public__card public__booking">
        <aside class="public__about" style={{ '--type-colour': kind.colour }}>
          {!embedded && <Link href={`/book/${user.slug}`} class="small">← {user.name}</Link>}
          <p class="muted">{user.name}</p>
          <h1>{kind.name}</h1>
          <p class="public__facts">
            <span>⏱ {duration(minutes)}</span>
            <Place kind={kind.location_kind} location={kind.location} direction={kind.phone_direction} />
          </p>
          {kind.durations.length > 1 && (
            <div class="chips" role="group" aria-label="Length">
              {kind.durations.map((d) => (
                <button type="button" key={d} class={`chip${d === minutes ? ' is-active' : ''}`} onClick={() => { setLength(d); setStep({ kind: 'pick' }); }}>
                  {duration(d)}
                </button>
              ))}
            </div>
          )}
          {kind.description && <p class="public__description">{kind.description}</p>}
          {kind.requires_approval && <p class="muted small">Bookings are confirmed once {user.name} approves them.</p>}
          {step.kind === 'details' && (
            <div class="public__chosen">
              <strong>{formatDay(dateIn(step.start, zone))}</strong>
              <span>{formatTime(step.start, zone, hours)} – {formatTime(new Date(new Date(step.start).getTime() + minutes * 60000).toISOString(), zone, hours)}</span>
              <span class="muted small">{zone.replace(/_/g, ' ')}</span>
              <button type="button" class="link-button small" onClick={() => setStep({ kind: 'pick' })}>Change time</button>
            </div>
          )}
        </aside>
        <div class="public__step">
          {taken && <Notice tone="error">Sorry, that time has just been taken. Please choose another.</Notice>}
          {step.kind === 'pick' ? (
            <TimePicker
              source={source}
              zone={zone}
              onZone={setZone}
              hours={hours}
              onHours={setHours}
              weekStarts={organisation.week_starts}
              maxDays={kind.max_days_ahead}
              onPick={(start) => { setTaken(false); setStep({ kind: 'details', start }); }}
            />
          ) : (
            <Details
              slug={slug}
              type={type}
              kind={kind}
              start={step.start}
              minutes={minutes}
              zone={zone}
              onBooked={(token) => setStep({ kind: 'done', token })}
              onTaken={() => { setTaken(true); setStep({ kind: 'pick' }); }}
            />
          )}
        </div>
      </div>
    </PublicFrame>
  );
}

function Details({ slug, type, kind, start, minutes, zone, onBooked, onTaken }: {
  slug: string; type: string; kind: PublicType; start: string; minutes: number; zone: string;
  onBooked: (token: string) => void; onTaken: () => void;
}) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [place, setPlace] = useState('');
  const [answers, setAnswers] = useState<Record<string, string | boolean>>({});
  const [newsletter, setNewsletter] = useState(false);
  const [website, setWebsite] = useState('');
  const needsPhone = kind.location_kind === 'phone' && kind.phone_direction === 'we_call';
  const { busy, error, onSubmit } = useSubmit(async () => {
    try {
      const made = await api<{ token: string }>(`/public/users/${slug}/types/${type}/book`, 'POST', {
        start, duration: minutes, name, email, phone, time_zone: zone, answers, newsletter, website,
        location: kind.location_kind === 'ask' ? place : '',
      });
      onBooked(made.token);
    } catch (e) {
      if (e instanceof ApiError && e.slug === 'slot-taken') return onTaken();
      throw e;
    }
  });
  const answer = (id: string, value: string | boolean) => setAnswers({ ...answers, [id]: value });
  return (
    <form class="form public__form" onSubmit={onSubmit}>
      <h2>Your details</h2>
      {error && <Notice tone="error">{error}</Notice>}
      <label class="field"><span>Name</span><input value={name} onInput={(e) => setName(e.currentTarget.value)} autoComplete="name" required /></label>
      <label class="field"><span>Email</span><input type="email" value={email} onInput={(e) => setEmail(e.currentTarget.value)} autoComplete="email" required />
        <small class="muted">Your confirmation goes here, with a link to change or cancel.</small></label>
      {(needsPhone || kind.location_kind === 'ask') && (
        <label class="field"><span>{needsPhone ? 'Phone number to call you on' : 'Where shall we meet, or what number shall we call?'}</span>
          {needsPhone
            ? <input type="tel" value={phone} onInput={(e) => setPhone(e.currentTarget.value)} autoComplete="tel" required />
            : <input value={place} onInput={(e) => setPlace(e.currentTarget.value)} required />}
        </label>
      )}
      {kind.questions.map((q) => (
        <QuestionField key={q.id} question={q} value={answers[q.id]} onValue={(v) => answer(q.id, v)} />
      ))}
      {kind.newsletter && (
        <Checkbox label="Send me the newsletter" hint="Occasional news. Unsubscribe any time." checked={newsletter} onChecked={setNewsletter} />
      )}
      {/* People never see this; bots fill it in. */}
      <label class="trap" aria-hidden="true">Website<input tabIndex={-1} autoComplete="off" value={website} onInput={(e) => setWebsite(e.currentTarget.value)} /></label>
      <Button type="submit" variant="primary" busy={busy}>{kind.requires_approval ? 'Request this time' : 'Book'}</Button>
    </form>
  );
}

export function QuestionField({ question: q, value, onValue }: { question: Question; value: string | boolean | undefined; onValue: (v: string | boolean) => void }) {
  const id = `q-${q.id}`;
  const text = typeof value === 'string' ? value : '';
  const help = q.help ? <small class="muted">{q.help}</small> : null;
  const label = <span>{q.label}{!q.required && <span class="muted"> (optional)</span>}</span>;
  switch (q.kind) {
    case 'checkbox':
      return <Checkbox label={q.label} hint={q.help} checked={Boolean(value)} onChecked={onValue} />;
    case 'long_text':
      return <label class="field" for={id}>{label}<textarea id={id} rows={3} value={text} required={q.required} onInput={(e) => onValue(e.currentTarget.value)} />{help}</label>;
    case 'choice':
      return (
        <fieldset class="field choices">
          <legend>{label}</legend>
          {q.options.map((o) => (
            <label key={o} class="check"><input type="radio" name={id} checked={text === o} required={q.required} onChange={() => onValue(o)} /><span>{o}</span></label>
          ))}
          {help}
        </fieldset>
      );
    default: {
      const type = q.kind === 'phone' ? 'tel' : q.kind === 'date' ? 'date' : q.kind === 'time' ? 'time' : 'text';
      return <label class="field" for={id}>{label}<input id={id} type={type as 'text'} value={text} required={q.required} onInput={(e) => onValue(e.currentTarget.value)} />{help}</label>;
    }
  }
}

