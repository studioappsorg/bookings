/**
 * Bookings ·
 * web/src/session.tsx
 *
 * The logged-in person, available to every signed-in screen.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { createContext } from 'preact';
import { useContext } from 'preact/hooks';
import type { AuthStatus, Session } from './api';

export interface SessionContextValue {
  session: Session;
  status: AuthStatus | null;
  signOut: () => Promise<void>;
  updateUser: (session: Session) => void;
}

export const SessionContext = createContext<SessionContextValue | null>(null);

export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession() used outside a signed-in screen');
  return value;
}

export function useIsOwner(): boolean {
  return useSession().session.user.role === 'owner';
}

/** Owner or Manager: sees and runs everyone's bookings, classes and customers. */
export function useManages(): boolean {
  const role = useSession().session.user.role;
  return role === 'owner' || role === 'manager';
}

/** Sees everyone's calendar: the owner and managers, and the team when the team calendar is on. */
export function useSeesTeam(): boolean {
  const { session } = useSession();
  return useManages() || session.organisation.team_calendar !== 'own';
}

/** Behind StudioHub (where classes can need a pack from Members). */
export function useHub(): boolean {
  return Boolean(useSession().status?.hub);
}

/** What the business calls its staff (Settings › Business): "Instructor", "Stylists"… and lower-case forms. */
export function useStaff(): { one: string; many: string; oneLower: string; manyLower: string } {
  const org = useSession().session.organisation;
  const one = org.staff_one || 'Team member';
  const many = org.staff_many || 'Team members';
  const lower = (w: string) => (w.slice(0, 2) === w.slice(0, 2).toUpperCase() && w.length > 1 && /^[A-Z]{2}/.test(w) ? w : w[0].toLowerCase() + w.slice(1));
  return { one, many, oneLower: lower(one), manyLower: lower(many) };
}
