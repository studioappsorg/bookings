/**
 * Bookings ·
 * web/src/nav.tsx
 *
 * The app bar across the top of every signed-in screen: the logo, every section, and your
 * account. Everything is one click away from anywhere.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { PanelButtons } from '@studioapps/ui';
import { HUB, Link, usePath } from './router';
import { useSeesTeam, useSession, useStaff } from './session';
import { useTheme } from './theme';

/** The logo. As a link it goes to the bookings screen. */
export function Brand({ link = false }: { link?: boolean }) {
  const mark = (
    <>
      <span class="brand__mark" aria-hidden="true">◷</span> <span class="brand__accent">Book</span>ings
    </>
  );
  return link ? (
    <Link href="/" class="brand brand--link">
      {mark}
    </Link>
  ) : (
    <div class="brand">{mark}</div>
  );
}

const SECTIONS: Array<{ href: string; label: string; also?: string[]; team?: boolean }> = [
  { href: '/', label: 'Bookings', also: ['/bookings', '/welcome'] },
  { href: '/free', label: "Who's free" },
  { href: '/instructors', label: 'Instructors', team: true },
  { href: '/availability', label: 'Availability' },
  { href: '/types', label: 'Booking types' },
  { href: '/customers', label: 'Customers' },
  { href: '/settings', label: 'Settings' },
];

export function AppBar() {
  const staff = useStaff();
  const path = usePath();
  const { session, signOut } = useSession();
  const [theme, setTheme] = useTheme();
  const seesTeam = useSeesTeam();
  const under = (href: string) => path === href || path.startsWith(`${href}/`);
  const current = (href: string, also: string[] = []) => (href === '/' ? path === '/' : under(href)) || also.some(under);

  return (
    <header class="app-bar">
      <Brand link />
      <nav aria-label="Main" class="app-bar__nav">
        {SECTIONS.filter((item) => !item.team || seesTeam).map((item) => (
          <Link
            key={item.href}
            href={item.href}
            class={`app-bar__link${current(item.href, item.also) ? ' is-active' : ''}`}
            aria-current={current(item.href, item.also) ? 'page' : undefined}
          >
            {item.href === '/instructors' ? staff.many : item.label}
          </Link>
        ))}
      </nav>
      <div class="app-bar__user">
        <PanelButtons />
        {/* Behind StudioHub, its bar has who's signed in, their account and Sign out. */}
        {!HUB && (
          <Link href="/account" class={`app-bar__link${under('/account') ? ' is-active' : ''}`}>
            {session.user.name || session.user.email}
          </Link>
        )}
        <button
          type="button"
          class="app-bar__link app-bar__button"
          onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
          aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
          title={theme === 'dark' ? 'Light mode' : 'Dark mode'}
        >
          {theme === 'dark' ? '☀' : '☾'}
        </button>
        {!HUB && (
          <button type="button" class="app-bar__link app-bar__button" onClick={() => void signOut()}>
            Log out
          </button>
        )}
      </div>
    </header>
  );
}
