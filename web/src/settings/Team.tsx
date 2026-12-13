/**
 * Bookings ·
 * web/src/settings/Team.tsx
 *
 * The team: everyone who can sign in and be booked. The owner adds people, changes roles and
 * switches people off when they leave (their bookings stay with the organisation).
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, type TeamMember } from '../api';
import { ask, FormBox } from '../box';
import { ZonePicker } from '../pickers';
import { HUB, Link } from '../router';
import { useIsOwner, useManages, useSession, useStaff } from '../session';
import { Button, describe, Field, Loading, Notice, Select, useLoad, useSubmit } from '../ui';

const ROLE_NAMES: Record<string, string> = { owner: 'Owner', manager: 'Manager', user: 'Team member' };

export function TeamTab() {
  // Behind StudioHub, people and their roles are managed there.
  const staff = useStaff();
  const owner = useIsOwner() && !HUB;
  const { session } = useSession();
  const [team, reload] = useLoad(() => api<{ data: TeamMember[] }>('/users'));
  const [problem, setProblem] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [added, setAdded] = useState<string | null>(null);
  const change = (id: string, patch: Record<string, unknown>) => {
    setProblem(null);
    api(`/users/${id}`, 'PATCH', patch).then(reload).catch((e: unknown) => setProblem(describe(e)));
  };
  const manages = useManages();
  const isOwner = useIsOwner();
  const [sent, setSent] = useState<string | null>(null);
  const sendLink = async (member: TeamMember) => {
    setProblem(null);
    setSent(null);
    try {
      await api(`/users/${member.id}/calendar-link/send`, 'POST');
      setSent(member.id);
    } catch (e) {
      setProblem(describe(e));
    }
  };
  const remove = async (member: TeamMember) => {
    if (!(await ask(`Remove ${member.name}?`, 'Remove them', "This can't be undone."))) return;
    setProblem(null);
    api(`/users/${member.id}`, 'DELETE').then(reload).catch((e: unknown) => setProblem(describe(e)));
  };
  return (
    <>
      <div class="card">
        <div class="card__head card__head--gap">
          <h2>Team</h2>
          {owner && <Button variant="primary" onClick={() => setAdding(true)}>Add someone</Button>}
        </div>
        {HUB && <p class="muted small">Add and remove {staff.manyLower} on the <Link href="/instructors">{staff.many}</Link> page. Everyone else who signs in is added in StudioHub, under People.</p>}
        {added && <Notice tone="success">{added}</Notice>}
        {problem && <Notice tone="error">{problem}</Notice>}
        <Loading result={team}>
          {() => (
            <Pages items={team.state === 'ready' ? team.data.data : []} row={58}>{(shown) => (
            <table class="table table--plain">
              <thead>
                <tr><th>Name</th><th>Role</th><th>Booking page</th>{manages && <th>Calendar</th>}{owner && <th />}</tr>
              </thead>
              <tbody>
                {shown.map((m) => (
                  <tr key={m.id} class={m.active ? '' : 'is-off'}>
                    <td>
                      <strong>{m.name}</strong>
                      {m.email && <div class="muted small">{m.email}</div>}
                      {!m.active && <span class="badge">Switched off</span>}
                    </td>
                    <td>{ROLE_NAMES[m.role] ?? 'Team member'}</td>
                    <td><code>/book/{m.slug}</code></td>
                    {manages && (
                      <td>
                        {m.active && <Button onClick={() => void sendLink(m)}>Send calendar link</Button>}
                        {sent === m.id && <div class="muted small" role="status">Sent to {m.email}</div>}
                        {isOwner && m.active && (
                          <div class="small">
                            <label class="inline-check"><input type="checkbox" checked={m.class_emails ?? true}
                              onChange={(e) => change(m.id, { class_emails: e.currentTarget.checked })} /> Class change emails</label>
                            <label class="inline-check"><input type="checkbox" checked={m.weekly_email ?? false}
                              onChange={(e) => change(m.id, { weekly_email: e.currentTarget.checked })} /> Weekly email</label>
                          </div>
                        )}
                      </td>
                    )}
                    {owner && (
                      <td class="table__actions">
                        {m.id !== session.user.id && (
                          <span class="row-actions">
                            <select class="calendar-who" aria-label={`${m.name}'s role`} value={m.role}
                                    onChange={(e) => change(m.id, { role: e.currentTarget.value })}>
                              <option value="user">Team member</option>
                              <option value="manager">Manager</option>
                              <option value="owner">Owner</option>
                            </select>
                            <Button onClick={() => change(m.id, { active: !m.active })}>
                              {m.active ? 'Switch off' : 'Switch on'}
                            </Button>
                            <Button variant="danger" onClick={() => void remove(m)}>Remove</Button>
                          </span>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            )}</Pages>
          )}
        </Loading>
      </div>
      {adding && <AddPerson zone={session.organisation.time_zone} onClose={() => setAdding(false)} onAdded={(words) => { setAdding(false); setAdded(words); reload(); }} />}
    </>
  );
}

function AddPerson({ onAdded, onClose, zone: defaultZone }: { onAdded: (words: string) => void; onClose: () => void; zone: string }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('user');
  const [zone, setZone] = useState(defaultZone);
  const { busy, error, onSubmit } = useSubmit(async () => {
    await api('/users', 'POST', { name, email, password, role, time_zone: zone });
    onAdded(`${name} can log in with ${email} and the password you chose. Ask them to change it.`);
  });
  return (
    <FormBox title="Add someone" action="Add" busy={busy} error={error} onSubmit={onSubmit} onClose={onClose}>
      <div class="form-grid">
        <Field label="Name" value={name} onValue={setName} required />
        <Field label="Email" type="email" value={email} onValue={setEmail} required />
        <Field label="Starting password" type="password" value={password} onValue={setPassword} hint="At least 10 characters. Pass it on; they can change it." required />
        <Select label="Role" value={role} onValue={setRole} options={[
          ['user', 'Team member: their own hours and bookings'],
          ['manager', "Manager: everyone's bookings, classes and customers, not settings"],
          ['owner', 'Owner: everything, including settings'],
        ]} />
      </div>
      <ZonePicker label="Their time zone" value={zone} onValue={setZone} />
    </FormBox>
  );
}
