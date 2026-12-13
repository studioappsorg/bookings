/**
 * Bookings ·
 * web/src/api.ts
 *
 * Talking to the Bookings API from the browser, and the shapes it returns.
 *
 * The session cookie travels automatically. Every change also carries the session's CSRF
 * token, which the server checks so other websites can't act on someone's behalf. Errors
 * arrive as RFC 9457 problem details and are thrown as ApiError.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { BASE, HUB } from './router';

export interface FieldError {
  location: string;
  message: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly type: string;
  readonly detail: string | undefined;
  readonly errors: FieldError[];
  readonly body: Record<string, unknown> | null;

  constructor(status: number, body: Record<string, unknown> | null) {
    super(String(body?.title ?? `Request failed (${status})`));
    this.status = status;
    this.type = String(body?.type ?? '');
    this.detail = typeof body?.detail === 'string' ? body.detail : undefined;
    this.errors = Array.isArray(body?.errors) ? (body.errors as FieldError[]) : [];
    this.body = body;
  }

  /** The problem's short name, e.g. "slot-taken". */
  get slug(): string {
    return this.type.split('/').pop() ?? '';
  }

  /** One line suitable for showing to a person. */
  get summary(): string {
    if (this.errors.length) return this.errors.map((e) => e.message.replace(/^Value error, /, '')).join(' ');
    return this.detail ? `${this.message}. ${this.detail}` : this.message;
  }
}

let csrfToken: string | null = null;
let onSignedOut: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** Called when the server says the session has ended (expired, or logged out elsewhere). */
export function onSessionEnded(handler: () => void): void {
  onSignedOut = handler;
}

type Method = 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';

export async function api<T>(path: string, method: Method = 'GET', body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && csrfToken) headers['X-CSRF-Token'] = csrfToken;

  const response = await fetch(`${BASE}/api/v1${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;

  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const problem = (data && typeof data === 'object' ? data : null) as Record<string, unknown> | null;
    // Behind StudioHub, reloading takes the browser through the hub's sign-in.
    if (response.status === 401 && HUB && !path.startsWith('/public/')) location.reload();
    else if (response.status === 401 && !path.startsWith('/auth/') && !path.startsWith('/public/')) onSignedOut?.();
    throw new ApiError(response.status, problem);
  }
  return data as T;
}

/** A full address for an API path, for links and downloads. */
export function apiUrl(path: string): string {
  return `${BASE}/api/v1${path}`;
}

// ---------------------------------------------------------------------------
// People and the organisation

export type Role = 'owner' | 'manager' | 'user';

export interface TwoFactor {
  on: boolean;
  required: boolean;
  trusted_devices: number;
  can_send: boolean;
}

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  slug: string;
  time_zone: string;
  signs_in_with: 'password' | 'studio';
  two_factor: boolean;
  active: boolean;
  created_at: string;
  last_login_at: string | null;
  two_factor_detail?: TwoFactor;
  /** Email me when a class of mine changes. */
  class_emails?: boolean;
  /** Email me next week's classes on Sunday afternoon. */
  weekly_email?: boolean;
}

/** What others on the team see of someone. */
export interface TeamMember {
  id: string;
  name: string;
  slug: string;
  time_zone: string;
  role: Role;
  active: boolean;
  email?: string;
  last_login_at?: string | null;
  signs_in_with?: string;
  two_factor?: boolean;
  class_emails?: boolean;
  weekly_email?: boolean;
}

export interface Organisation {
  name: string;
  time_zone: string;
  accent: string;
  logo_url: string;
  website: string;
  week_starts: number;
  time_format: '24h' | '12h';
  team_calendar?: 'everyone' | 'own';
  /** Minutes before a class that needs a pack: cancelling later uses the class. */
  credit_cutoff?: number;
  /** Minutes someone on a waiting list has to take a place that came free. */
  waitlist_offer?: number;
  /** What the business calls its staff: Instructor / Instructors, Stylist / Stylists… */
  staff_one?: string;
  staff_many?: string;
}

export interface Session {
  user: User;
  csrf_token: string;
  organisation: Organisation;
}

export interface AuthStatus {
  setup_required: boolean;
  hosted: boolean;
  account: string;
  password_reset: boolean;
  /** Behind StudioHub: it signs people in, and manages the team. */
  hub: boolean;
  organisation: { name: string };
  user: Session | null;
}

/** What /auth/login returns when a code has been emailed instead of logging straight in. */
export interface CodeNeeded {
  two_factor: { challenge: string; sent_to: string };
}

export interface Page<T> {
  data: T[];
  next_cursor?: string | null;
}

// ---------------------------------------------------------------------------
// Availability

export interface HoursPeriod {
  weekday: number;
  start: number;
  end: number;
}

export interface Schedule {
  id: string;
  name: string;
  is_default: boolean;
  hours: HoursPeriod[];
}

export interface Override {
  id: string;
  day: string;
  start: number | null;
  end: number | null;
  note: string;
}

export interface Block {
  id: string;
  kind: 'block' | 'leave' | 'holiday';
  all_day: boolean;
  start_utc: string;
  end_utc: string;
  start_date: string;
  end_date: string;
  start_time: string;
  end_time: string;
  reason: string;
  clashes?: Array<{ id: string; title: string; start_utc: string }>;
}

export interface Availability {
  user_id: string;
  time_zone: string;
  daily_cap: number | null;
  schedules: Schedule[];
  overrides: Override[];
  blocks: Block[];
}

// ---------------------------------------------------------------------------
// Booking types

export type LocationKind = 'in_person' | 'phone' | 'jitsi' | 'url' | 'ask';
export type QuestionKind = 'text' | 'long_text' | 'choice' | 'checkbox' | 'phone' | 'date' | 'time';

export interface Question {
  id: string;
  label: string;
  kind: QuestionKind;
  required: boolean;
  options: string[];
  help: string;
}

export interface BookingTypeFields {
  name: string;
  slug: string;
  description: string;
  colour: string;
  duration: number;
  durations: number[];
  location_kind: LocationKind;
  location_value: string;
  phone_direction: 'we_call' | 'they_call';
  buffer_before: number;
  buffer_after: number;
  min_notice: number;
  max_days_ahead: number;
  slot_interval: number | null;
  daily_cap: number | null;
  schedule_id: string | null;
  requires_approval: boolean;
  questions: Question[];
  instructions: string;
  form_link: string;
  newsletter: boolean;
  reminders: number[];
  allow_cancel: boolean;
  allow_reschedule: boolean;
  change_notice: number;
  active: boolean;
  hidden: boolean;
  /** A one-to-one appointment, or a group: many people book places in the same session. */
  kind: 'appointment' | 'group';
  /** Groups: places in each session. */
  capacity: number;
  /** Groups: people can wait for a place when a session is full. */
  waitlist: boolean;
  /** Groups, behind StudioHub with Members: a place needs a pack or membership. */
  needs_credit: boolean;
  credit_kind: string;
  /** How many classes from the pack each place uses. */
  credit_cost: number;
}

export interface BookingType extends BookingTypeFields {
  id: string;
  user_id: string;
  position: number;
  user_name?: string;
  user_slug?: string;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Bookings and customers

export type BookingStatus = 'pending' | 'confirmed' | 'cancelled' | 'declined' | 'no_show';

export interface Answer {
  id: string;
  label: string;
  answer: string | boolean;
}

export interface Booking {
  /** Whether you may change it (yours, or you're the owner or a manager); only on a single booking. */
  can_change?: boolean;
  id: string;
  type_id: string | null;
  user_id: string;
  customer_id: string;
  title: string;
  start_utc: string;
  end_utc: string;
  status: BookingStatus;
  location_kind: LocationKind;
  location_value: string;
  customer_tz: string;
  staff_notes: string;
  created_by: string;
  cancel_reason: string;
  created_at: string;
  updated_at: string;
  answers: Answer[];
  newsletter: boolean;
  user_name: string;
  user_tz: string;
  customer_name: string;
  customer_email: string;
  customer_phone: string;
  colour: string | null;
  type_slug: string | null;
  /** A place in a group session. */
  session_id: string | null;
  /** Staff booked this place past the session's limit. */
  over: boolean;
  history?: History[];
  /** A place in a class that needs a pack: what happened to its classes. */
  credit?: '' | 'held' | 'use' | 'used' | 'return' | 'returned' | 'waived';
  credit_count?: number;
}

export type History = { id: number; at: string; actor: string; actor_name: string | null; action: string; detail: Record<string, unknown> };

// ---------------------------------------------------------------------------
// Groups: rooms and sessions

export interface Room {
  id: string;
  name: string;
  capacity: number;
  active: boolean;
  position: number;
}

export interface TimetableEntry {
  id: string;
  type_id: string;
  title: string;
  colour: string;
  duration: number;
  user_id: string;
  user_name: string;
  room_id: string | null;
  room_name: string | null;
  weekday: number;
  start_min: number;
  capacity: number | null;
  places: number;
  starts_on: string;
  ends_on: string | null;
  running: boolean;
}

export interface Timetable {
  time_zone: string;
  entries: TimetableEntry[];
  skipped: Array<{ timetable_id: string; occurs_on: string; title: string; reason: string }>;
}

/** Someone on a session's waiting list. */
export interface WaitEntry {
  id: string; session_id: string; status: 'waiting' | 'offered'; via: 'public' | 'member' | 'staff';
  name: string; email: string; position: number | null; offer_until: string | null; booking_id: string | null; created_at: string;
}

export interface GroupSession {
  /** As Booking.can_change; only on a single session. */
  can_change?: boolean;
  id: string;
  type_id: string | null;
  user_id: string;
  room_id: string | null;
  title: string;
  start_utc: string;
  end_utc: string;
  capacity: number;
  status: 'scheduled' | 'cancelled';
  location_kind: LocationKind;
  location_value: string;
  note: string;
  cancel_reason: string;
  created_by: string;
  created_at: string;
  updated_at: string;
  user_name: string;
  colour: string | null;
  type_slug: string | null;
  room_name: string | null;
  booked: number;
  /** Places kept for people offered them from the waiting list. */
  kept?: number;
  places_left: number;
  places?: Booking[];
  /** Only on a single session: who's waiting for a place, first in line first. */
  waitlist?: WaitEntry[];
  history?: History[];
  timetable_id: string | null;
  occurs_on: string | null;
  changed: boolean;
  needs_cover?: boolean;
}

export interface Customer {
  id: string;
  email: string;
  name: string;
  phone: string;
  time_zone: string;
  notes: string;
  created_at: string;
  updated_at: string;
  bookings?: number;
  last_booking?: string | null;
  history?: Booking[];
}

/** Free times, grouped by date (YYYY-MM-DD) in `time_zone`. */
export interface Slots {
  time_zone: string;
  days: Record<string, string[]>;
}
