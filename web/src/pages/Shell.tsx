/**
 * Bookings ·
 * web/src/pages/Shell.tsx
 *
 * The signed-in layout: the app bar across the top, then the current screen with what to do next
 * on its left and how to do it on its right.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { openDrawer, Workspace } from '@studioapps/ui';
import type { JSX } from 'preact';
import { useEffect, useRef } from 'preact/hooks';
import { RecordBox, recordPath, useScreen, type Opened } from '../recordbox';
import { AppBar } from '../nav';
import { match, navigate, usePath } from '../router';
import { helpFor, useNextSteps } from '../sides';
import { Account } from './Account';
import { Availability } from './Availability';
import { Free } from './Free';
import { Instructors } from './Instructors';
import { BookingDetail } from './BookingDetail';
import { Bookings } from './Bookings';
import { CustomerDetail, Customers } from './Customers';
import { Types } from './Types';
import { Welcome } from './Welcome';
import { Help } from './Help';
import { NotFound } from './NotFound';
import { SessionDetail } from './SessionDetail';
import { SettingsPage } from './Settings';

type Params = Record<string, string>;

/** Exact patterns, most specific first. A box over a list has its own address. */
const ROUTES: Array<[string, (p: Params) => JSX.Element]> = [
  ['/', () => <Bookings key="bookings" />],
  ['/bookings', () => <Bookings key="bookings" />],
  ['/bookings/new', () => <Bookings key="bookings" adding />],
  ['/sessions', () => <Bookings key="bookings" />],
  ['/sessions/new', () => <Bookings key="bookings" addingSession />],
  ['/customers', () => <Customers />],
  ['/free', () => <Free />],
  ['/instructors', () => <Instructors />],
  ['/account', () => <Account />],
  ['/account/:tab', () => <Account />],
  ['/availability', () => <Availability />],
  ['/availability/:tab', () => <Availability />],
  ['/welcome', () => <Welcome />],
  ['/help', () => <Help />],
  ['/types', () => <Types key="types" />],
  ['/types/:id', (p) => <Types key="types" open={p.id} />],
  ['/settings', () => <SettingsPage />],
  ['/settings/:tab', () => <SettingsPage />],
];

/** A booking or a customer, in a box over its list. */
function opened(path: string): Opened | null {
  const booking = recordPath(path, '/bookings');
  if (booking) return { key: `b/${booking.id}`, behind: '/bookings', show: () => <BookingDetail id={booking.id} /> };
  const session = recordPath(path, '/sessions');
  if (session) return { key: `s/${session.id}`, behind: '/bookings', show: () => <SessionDetail id={session.id} /> };
  const customer = recordPath(path, '/customers');
  if (customer) return { key: `c/${customer.id}`, behind: '/customers', show: () => <CustomerDetail id={customer.id} /> };
  return null;
}

export function Shell() {
  const address = usePath();
  // A link in a side panel (More answers, say) closes it on the way.
  useEffect(() => openDrawer(null), [address]);
  const record = opened(address);
  const path = useScreen(address, record);
  const left = useNextSteps(path);
  const main = useRef<HTMLElement>(null);
  // On a computer this part scrolls, not the window, so a new screen starts at its top.
  useEffect(() => main.current?.scrollTo(0, 0), [path]);
  let page: JSX.Element | null = null;
  for (const [pattern, render] of ROUTES) {
    const params = match(pattern, path);
    if (params) {
      page = render(params);
      break;
    }
  }
  return (
    <div class="shell shell--app">
      <AppBar />
      <Workspace left={left} right={helpFor(address)}>
        <main class="content" ref={main}><div class="content__page">{page ?? <NotFound />}</div></main>
      </Workspace>
      {record && <RecordBox key={record.key} onClose={() => navigate(path)}>{record.show()}</RecordBox>}
    </div>
  );
}
