/**
 * Bookings ·
 * web/src/pages/Instructors.tsx
 *
 * Instructors: who teaches what in a week, their hours this week and month, and the classes that
 * need cover (whoever runs them is away or switched off). A schedule, not pay.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { useState } from 'preact/hooks';
import { api } from '../api';
import { Link } from '../router';
import { useSession } from '../session';
import { addDays, dateIn, formatDay, formatTime, type Hours } from '../time';
import { Button, EmptyState, Loading, PageHeader, useLoad } from '../ui';

interface Taught {
  id: string; title: string; start_utc: string; end_utc: string; room: string | null; booked: number; capacity: number;
  teacher: string; user_id: string; needs_cover: boolean;
}
interface Instructor {
  id: string; name: string; email: string; classes: Taught[]; hours_week: number; hours_month: number;
  weekly_email: boolean; class_emails: boolean; has_link: boolean;
}
interface Overview { week: string; month: string; time_zone: string; people: Instructor[]; needs_cover: Taught[] }

const hoursText = (h: number) => `${h % 1 ? h.toFixed(1) : h} ${h === 1 ? 'hour' : 'hours'}`;

export function Instructors() {
  const { session } = useSession();
  const zone = session.organisation.time_zone;
  const hours = session.organisation.time_format as Hours;
  const [week, setWeek] = useState(dateIn(new Date(), zone));
  const [found] = useLoad(() => api<Overview>(`/instructors?week=${week}`), [week]);
  const when = (t: Taught) => `${formatDay(dateIn(t.start_utc, zone), 'short')}, ${formatTime(t.start_utc, zone, hours)}`;
  return (
    <>
      <PageHeader title="Instructors" intro="Who's teaching what, and the classes that need someone to cover." />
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
            {o.people.every((p) => !p.classes.length) ? <EmptyState title="No classes this week">Nobody is teaching a class this week.</EmptyState> : (
              <div class="instructors">
                {o.people.filter((p) => p.classes.length || p.hours_month).map((p) => (
                  <section key={p.id} class="card">
                    <div class="card__head"><h2>{p.name}</h2>
                      <span class="muted small">{hoursText(p.hours_week)} this week · {hoursText(p.hours_month)} in {o.month}</span></div>
                    {p.classes.length === 0 ? <p class="muted">No classes this week.</p> : (
                      <ul class="plain-list">{p.classes.map((t) => (
                        <li key={t.id}><Link href={`/sessions/${t.id}`}>{t.title}</Link>
                          <span class="muted small">{when(t)}{t.room ? ` · ${t.room}` : ''} · {t.booked}/{t.capacity}{t.needs_cover ? ' · needs cover' : ''}</span></li>
                      ))}</ul>
                    )}
                    {!p.has_link && <p class="muted small">No calendar link yet: send one from Settings › Team.</p>}
                  </section>
                ))}
              </div>
            )}
          </>
        );
      }}</Loading>
    </>
  );
}
