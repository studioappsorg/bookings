/**
 * Bookings ·
 * web/src/settings/Organisation.tsx
 *
 * The organisation's name, default time zone and the look of its booking pages.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { useState } from 'preact/hooks';
import { api, type Organisation, type Session } from '../api';
import { ZonePicker } from '../pickers';
import { useHub, useSession } from '../session';
import { Button, Field, Notice, Select, useSubmit } from '../ui';

export function OrganisationTab() {
  const { session, updateUser } = useSession();
  const [org, setOrg] = useState<Organisation>(session.organisation);
  const hub = useHub();
  const [saved, setSaved] = useState(false);
  const set = (patch: Partial<Organisation>) => setOrg({ ...org, ...patch });
  const { busy, error, onSubmit } = useSubmit(async () => {
    setSaved(false);
    await api('/organisation', 'PUT', org);
    updateUser(await api<Session>('/auth/me'));
    setSaved(true);
  });
  return (
    <form class="card form-card" onSubmit={onSubmit}>
      <h2>Organisation</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <div class="form-grid">
        <Field label="Name" value={org.name} onValue={(name) => set({ name })} required hint="On booking pages and emails." />
        <Field label="Website" type="url" value={org.website} onValue={(website) => set({ website })} placeholder="https://" />
      </div>
      <ZonePicker
        label="Default time zone"
        value={org.time_zone}
        onValue={(time_zone) => set({ time_zone })}
        hint="New team members start in this zone. Each person can set their own."
      />
      <div class="form-grid">
        <Field label="Logo address" type="url" value={org.logo_url} onValue={(logo_url) => set({ logo_url })} placeholder="https://…/logo.png" hint="Shown at the top of booking pages." />
        <label class="field" for="field-accent">
          <span>Accent colour</span>
          <input id="field-accent" type="color" value={org.accent} onInput={(e) => set({ accent: e.currentTarget.value })} />
          <small class="muted">Buttons and highlights on booking pages.</small>
        </label>
      </div>
      <div class="form-grid">
        <Select
          label="Weeks start on"
          value={String(org.week_starts)}
          onValue={(v) => set({ week_starts: Number(v) })}
          options={[['1', 'Monday'], ['7', 'Sunday'], ['6', 'Saturday']]}
        />
        <Select
          label="Times"
          value={org.time_format}
          onValue={(v) => set({ time_format: v as '24h' | '12h' })}
          options={[['24h', '24-hour (14:30)'], ['12h', '12-hour (2:30 pm)']]}
        />
      </div>
      <StaffWords org={org} set={set} />
      <Select
        label="Team calendar"
        value={org.team_calendar ?? 'everyone'}
        onValue={(v) => set({ team_calendar: v as 'everyone' | 'own' })}
        options={[
          ['everyone', "Everyone sees the whole team's calendar and who's free (they change only their own)"],
          ['own', 'Each team member sees only their own (the owner and managers see everyone\'s)'],
        ]}
      />
      <Select
        label="Waiting lists: time to take a place that comes free"
        value={String(org.waitlist_offer ?? 120)}
        onValue={(v) => set({ waitlist_offer: Number(v) })}
        options={[...new Set([30, 60, 120, 240, 720, 1440, org.waitlist_offer ?? 120])].sort((a, b) => a - b).map((m): [string, string] => [
          String(m), m < 60 ? `${m} minutes` : m % 60 === 0 ? `${m / 60} ${m === 60 ? 'hour' : 'hours'}` : `${m} minutes`,
        ])}
        hint="Never more than half the time left before the class, so the next person still has time. Nothing is offered in the last 15 minutes."
      />
      {hub && <Select
        label="Classes that need a pack: cancelling gives the class back until"
        value={String(org.credit_cutoff ?? 120)}
        onValue={(v) => set({ credit_cutoff: Number(v) })}
        options={[...new Set([0, 60, 120, 180, 240, 720, 1440, org.credit_cutoff ?? 120])].sort((a, b) => a - b).map((m): [string, string] => [
          String(m), m === 0 ? 'The class starts' : m < 60 ? `${m} minutes before` : m % 60 === 0 ? `${m / 60} ${m === 60 ? 'hour' : 'hours'} before` : `${m} minutes before`,
        ])}
        hint="Cancelling later, or not coming, uses the class. You can give it back by hand."
      />}
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

const STAFF_WORDS: Array<[string, string]> = [
  ['Team member', 'Team members'], ['Instructor', 'Instructors'], ['Teacher', 'Teachers'], ['Stylist', 'Stylists'],
  ['Practitioner', 'Practitioners'], ['Therapist', 'Therapists'], ['Coach', 'Coaches'], ['Trainer', 'Trainers'],
  ['Consultant', 'Consultants'], ['Staff member', 'Staff'],
];

/** What the business calls its staff: a ready-made pair, or its own words. */
function StaffWords({ org, set }: { org: Organisation; set: (patch: Partial<Organisation>) => void }) {
  const one = org.staff_one || 'Team member';
  const many = org.staff_many || 'Team members';
  const known = STAFF_WORDS.findIndex(([o, m]) => o === one && m === many);
  const [own, setOwn] = useState(known < 0);
  return (
    <div class="staff-words">
      <Select label="What you call your staff" value={own ? 'own' : String(known)}
        onValue={(v) => {
          if (v === 'own') { setOwn(true); return; }
          setOwn(false);
          const [o, m] = STAFF_WORDS[Number(v)];
          set({ staff_one: o, staff_many: m });
        }}
        options={[...STAFF_WORDS.map(([o, m], n): [string, string] => [String(n), `${m} (one ${o.toLowerCase()})`]), ['own', 'Something else…']]}
        hint="Used on the menu, in Bookings and in emails: “Change of stylist”." />
      {own && <div class="form-grid">
        <Field label="One" value={one} onValue={(v) => set({ staff_one: v })} required placeholder="Barber" />
        <Field label="More than one" value={many} onValue={(v) => set({ staff_many: v })} required placeholder="Barbers" />
      </div>}
    </div>
  );
}
