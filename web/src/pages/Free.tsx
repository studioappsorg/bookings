/**
 * Bookings ·
 * web/src/pages/Free.tsx
 *
 * Who's free: for someone taking a call, everyone who can be booked on a day and their free times
 * for each thing they offer. The owner and managers (and each person, for their own) press a time
 * to book it; the rest of the team see them, when the team calendar is on.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { useState } from 'preact/hooks';
import { api } from '../api';
import { Link } from '../router';
import { useSeesTeam, useSession } from '../session';
import { addDays, dateIn, duration, formatDay, formatTime, type Hours } from '../time';
import { Button, EmptyState, Loading, PageHeader, useLoad } from '../ui';

interface FreeType { id: string; name: string; duration: number; times: string[] }
interface FreePerson { user_id: string; name: string; time_zone: string; can_book: boolean; types: FreeType[] }

export function Free() {
  const { session } = useSession();
  const seesTeam = useSeesTeam();
  const zone = session.user.time_zone;
  const hours = session.organisation.time_format as Hours;
  const today = dateIn(new Date(), zone);
  const [day, setDay] = useState(today);
  const [found] = useLoad(() => api<{ day: string; people: FreePerson[] }>(`/bookings/free?day=${day}`), [day]);

  return (
    <>
      <PageHeader
        title="Who's free"
        intro={seesTeam
          ? 'Everyone who can be booked, and when, for someone on the phone or at the desk.'
          : 'When you can be booked.'}
      />
      <div class="toolbar calendar-toolbar">
        <div class="calendar-nav">
          <button type="button" class="icon-button" aria-label="The day before" disabled={day <= today} onClick={() => setDay(addDays(day, -1))}>‹</button>
          <Button onClick={() => setDay(today)}>Today</Button>
          <button type="button" class="icon-button" aria-label="The day after" onClick={() => setDay(addDays(day, 1))}>›</button>
          <strong title={`Times are in ${zone.replace(/_/g, ' ')}`}>{formatDay(day)}</strong>
        </div>
      </div>
      <Loading result={found}>
        {() => {
          if (found.state !== 'ready') return null;
          const people = found.data.people;
          if (!people.length) {
            return <EmptyState title="No one to book">Nobody on the team has an appointment type switched on.</EmptyState>;
          }
          const free = people.filter((p) => p.types.some((t) => t.times.length));
          return (
            <div class="free">
              {!free.length && <p class="muted">No one is free on {formatDay(day, 'short')}. Press › to look at the next day.</p>}
              {people.map((p) => (
                <section key={p.user_id} class="card free__person">
                  <h2 class="free__name">
                    {p.name}
                    <small class="muted">{p.types.some((t) => t.times.length) ? '' : ' · not free this day'}</small>
                  </h2>
                  {p.types.map((t) => (
                    <div key={t.id} class="free__type">
                      <div class="free__what"><strong>{t.name}</strong> <span class="muted small">{duration(t.duration)}</span></div>
                      {t.times.length ? (
                        <div class="chips">
                          {t.times.map((at) => (p.can_book ? (
                            <Link key={at} class="chip chip--link" href={`/bookings/new?type=${t.id}&at=${encodeURIComponent(at)}`}>
                              {formatTime(at, zone, hours)}
                            </Link>
                          ) : <span key={at} class="chip">{formatTime(at, zone, hours)}</span>))}
                        </div>
                      ) : <span class="muted small">Nothing free</span>}
                    </div>
                  ))}
                </section>
              ))}
            </div>
          );
        }}
      </Loading>
    </>
  );
}
