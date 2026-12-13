/**
 * Bookings ·
 * web/src/public/Offer.tsx
 *
 * /book/offer/<token>: a place offered from a waiting list. Take it before the deadline, or let
 * it go to the next person.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { useState } from 'preact/hooks';
import { api } from '../api';
import { oneOf, usePref } from '../prefs';
import { browserZone, dateIn, formatDay, formatTime, type Hours } from '../time';
import { Button, Notice, useLoad, useSubmit } from '../ui';
import type { PublicSession } from './Classes';
import { PublicFrame, type PublicOrg } from './index';
import { Manage } from './Manage';

interface OfferView {
  id: string; status: 'waiting' | 'offered' | 'booked' | 'declined' | 'expired' | 'left' | 'closed';
  name: string; position: number | null; offer_until: string | null;
  session: PublicSession; organisation: PublicOrg;
}

const validHours = oneOf<Hours>('12h', '24h');

export function Offer({ token }: { token: string }) {
  const [view, reload] = useLoad(() => api<OfferView>(`/public/offers/${token}`), [token]);
  const [hours] = usePref<Hours>('hours', '24h', validHours);
  const [booked, setBooked] = useState<string | null>(null);
  const zone = browserZone();
  const take = useSubmit(async () => {
    const made = await api<{ token: string }>(`/public/offers/${token}/accept`, 'POST');
    setBooked(made.token);
  });
  const pass = useSubmit(async () => { await api(`/public/offers/${token}/decline`, 'POST'); reload(); });
  const leave = useSubmit(async () => { await api(`/public/offers/${token}/leave`, 'POST'); reload(); });
  if (booked) return <Manage token={booked} justBooked />;
  if (view.state === 'error') {
    return <PublicFrame org={null}><div class="card public__card"><Notice tone="error">{view.error}</Notice></div></PublicFrame>;
  }
  if (view.state !== 'ready') return null;
  const o = view.data;
  const s = o.session;
  const when = `${formatDay(dateIn(s.start_utc, zone))}, ${formatTime(s.start_utc, zone, hours)}`;
  return (
    <PublicFrame org={o.organisation}>
      <div class="card public__card">
        <h1>{s.title}</h1>
        <p class="muted">{when}{s.with ? ` · with ${s.with}` : ''}{s.room ? ` · ${s.room}` : ''}</p>
        {(take.error || pass.error || leave.error) && <Notice tone="error">{take.error || pass.error || leave.error}</Notice>}
        {o.status === 'offered' && o.offer_until && <>
          <p>A place has come free, and it's yours if you take it by <strong>{formatTime(o.offer_until, zone, hours)}</strong>
            {dateIn(o.offer_until, zone) !== dateIn(s.start_utc, zone) ? ` on ${formatDay(dateIn(o.offer_until, zone))}` : ''}.
            After that it goes to the next person.</p>
          {s.members_url
            ? <a class="btn btn--primary" href={s.members_url} target="_top">Take it in the member area</a>
            : <div class="actions">
              <Button variant="primary" busy={take.busy} onClick={() => take.onSubmit(new Event('submit'))}>Take the place</Button>
              <Button busy={pass.busy} onClick={() => pass.onSubmit(new Event('submit'))}>No thanks</Button>
            </div>}
        </>}
        {o.status === 'waiting' && <>
          <p>You're number {o.position ?? 1} on the waiting list. We'll email you if a place comes free.</p>
          <Button busy={leave.busy} onClick={() => leave.onSubmit(new Event('submit'))}>Leave the waiting list</Button>
        </>}
        {o.status === 'booked' && <Notice tone="success">You took this place. Your confirmation email has the details.</Notice>}
        {o.status === 'expired' && <Notice>The time to take this place has passed, so it went to the next person.</Notice>}
        {o.status === 'declined' && <Notice>You let this place go. Thanks for saying.</Notice>}
        {o.status === 'left' && <Notice>You've left the waiting list.</Notice>}
        {o.status === 'closed' && <Notice>This class was cancelled.</Notice>}
      </div>
    </PublicFrame>
  );
}
