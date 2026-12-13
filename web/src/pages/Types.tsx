/**
 * Bookings ·
 * web/src/pages/Types.tsx
 *
 * Booking types: the list, and the editor for one.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Modal, Pages, Steps } from '@studioapps/ui';
import { useRef, useState } from 'preact/hooks';
import {
  api,
  type Availability,
  type BookingType,
  type BookingTypeFields,
  type LocationKind,
  type Question,
  type QuestionKind,
  type TeamMember,
} from '../api';
import { LOCATION, notice, NOTICE_CHOICES, QUESTION } from '../labels';
import { href, Link, navigate } from '../router';
import { ask } from '../box';
import { sidesChanged } from '../sides';
import { useHub, useIsOwner, useSession } from '../session';
import { duration } from '../time';
import { Button, Checkbox, CopyText, describe, EmptyState, Field, Loading, Notice, PageHeader, Select, TextArea, useLoad } from '../ui';

export function Types({ open }: { open?: string }) {
  const { session } = useSession();
  const owner = useIsOwner();
  const [everyone, setEveryone] = useState(false);
  const [types, reload] = useLoad(() => api<{ data: BookingType[] }>(`/types${everyone ? '?everyone=true' : ''}`), [everyone]);
  const [problem, setProblem] = useState<string | null>(null);
  const act = (promise: Promise<unknown>) => {
    setProblem(null);
    promise.then(reload).catch((e: unknown) => setProblem(describe(e)));
  };
  const save = (t: BookingType, patch: Partial<BookingTypeFields>) => {
    const { id, user_id: _u, position: _p, user_name: _n, user_slug: _s, created_at: _c, updated_at: _up, ...fields } = t;
    act(api(`/types/${id}`, 'PUT', { ...fields, ...patch }));
  };
  return (
    <>
      <PageHeader
        title="Booking types"
        intro="What customers can book: how long, where, and what you ask them."
        actions={
          <>
            {owner && (
              <Button onClick={() => setEveryone(!everyone)}>{everyone ? 'Show just mine' : 'Show the whole team'}</Button>
            )}
            <Link href="/types/new" class="btn btn--primary">New booking type</Link>
          </>
        }
      />
      {problem && <Notice tone="error">{problem}</Notice>}
      {open && <TypeEditor key={open} id={open === 'new' ? undefined : open} onClose={() => navigate('/types')} onSaved={() => { reload(); sidesChanged(); navigate('/types'); }} />}
      <Loading result={types}>
        {() => types.state === 'ready' && (types.data.data.length === 0 ? (
          <EmptyState title="No booking types yet">
            <p>Make one to get a link customers can book with.</p>
          </EmptyState>
        ) : (
          <Pages items={types.data.data} row={110} head={0}>{(shown) => <div class="type-list">
            {shown.map((t) => {
              const slug = t.user_slug ?? session.user.slug;
              const link = `${location.origin}${href(`/book/${slug}/${t.slug}`)}`;
              return (
                <article key={t.id} class={`type-card${t.active ? '' : ' is-off'}`} style={{ '--type-colour': t.colour }}>
                  <div class="type-card__main">
                    <h2><Link href={`/types/${t.id}`}>{t.name}</Link></h2>
                    <p class="muted small">
                      {t.kind === 'group' && `Group · ${t.capacity} places · `}
                      {[duration(t.duration), ...t.durations.map(duration)].join(' / ')} · {LOCATION[t.location_kind]}
                      {t.requires_approval && ' · needs approval'}
                      {t.hidden && ' · not listed'}
                      {everyone && t.user_name && ` · ${t.user_name}`}
                    </p>
                    {!t.active ? <span class="badge">Switched off</span>
                      : t.kind === 'group' ? <CopyText text={`${location.origin}${href(`/book/classes/${t.slug}`)}`} />
                      : <CopyText text={link} />}
                  </div>
                  <div class="row-actions">
                    <Link class="btn" href={`/types/${t.id}`}>Change</Link>
                    <a class="btn" href={href(t.kind === 'group' ? `/book/classes/${t.slug}` : `/book/${slug}/${t.slug}`)} target="_blank" rel="noopener">View</a>
                    <Button onClick={() => save(t, { active: !t.active })}>{t.active ? 'Switch off' : 'Switch on'}</Button>
                    <Button onClick={() => act(api<BookingType>(`/types/${t.id}/duplicate`, 'POST'))}>Make a copy</Button>
                  </div>
                </article>
              );
            })}
          </div>}</Pages>
        ))}
      </Loading>
    </>
  );
}

const DEFAULTS: BookingTypeFields = {
  name: '', slug: '', description: '', colour: '#2f7a68', duration: 30, durations: [], location_kind: 'jitsi',
  location_value: '', phone_direction: 'we_call', buffer_before: 0, buffer_after: 0, min_notice: 240,
  max_days_ahead: 60, slot_interval: null, daily_cap: null, schedule_id: null, requires_approval: false,
  questions: [], instructions: '', form_link: '', newsletter: false, reminders: [1440], allow_cancel: true,
  allow_reschedule: true, change_notice: 1440, active: true, hidden: false, kind: 'appointment', capacity: 10,
  waitlist: true, needs_credit: false, credit_kind: 'class', credit_cost: 1,
};

const COLOURS = ['#2f7a68', '#3b7dd8', '#7b5cc4', '#c4507a', '#d17a2f', '#8a8f2f', '#4a5568'];
const LENGTHS = [15, 20, 30, 45, 60, 75, 90, 120, 180];

const STEPS = ['What', 'Where', 'When', 'Questions', 'Emails', 'Rules'];

/** Adding or changing one, in a box, a step at a time. */
function TypeEditor({ id, onClose, onSaved }: { id?: string; onClose: () => void; onSaved: () => void }) {
  const [loaded] = useLoad(() => (id ? api<BookingType>(`/types/${id}`) : Promise.resolve(null)), [id]);
  return loaded.state === 'ready'
    ? <TypeForm existing={loaded.data} onClose={onClose} onSaved={onSaved} />
    : loaded.state === 'error' ? <Notice tone="error">{loaded.error}</Notice> : null;
}

function TypeForm({ existing, onClose, onSaved }: { existing: BookingType | null; onClose: () => void; onSaved: () => void }) {
  const { session } = useSession();
  const owner = useIsOwner();
  const [step, setStep] = useState(0);
  const [reached, setReached] = useState(existing ? STEPS.length - 1 : 0);
  const [fields, setFields] = useState<BookingTypeFields>(() => {
    if (!existing) return { ...DEFAULTS };
    const { id: _i, user_id: _u, position: _p, created_at: _c, updated_at: _up, ...rest } = existing;
    return rest;
  });
  const [forUser, setForUser] = useState(existing?.user_id ?? session.user.id);
  const [team] = useLoad(() => (owner && !existing ? api<{ data: TeamMember[] }>('/users') : Promise.resolve({ data: [] })));
  const query = forUser === session.user.id ? '' : `?user_id=${forUser}`;
  const [schedules] = useLoad(() => api<Availability>(`/availability${query}`), [query]);
  const set = (patch: Partial<BookingTypeFields>) => setFields({ ...fields, ...patch });
  const group = fields.kind === 'group';
  const hub = useHub();
  const last = step === STEPS.length - 1;
  const go = (n: number) => {
    setStep(n);
    setReached((r) => Math.max(r, n));
  };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const body = useRef<HTMLFormElement>(null);
  const save = async () => {
    setError(null);
    const blank = fields.questions.some((q) => !q.label.trim());
    if (blank) {
      go(3);
      setError('One of your questions has no words. Fill it in, or remove it.');
      return;
    }
    if (needsPlace(fields)) {
      go(1);
      setError('Say where, so customers know.');
      return;
    }
    setBusy(true);
    try {
      if (existing) await api<BookingType>(`/types/${existing.id}`, 'PUT', fields);
      else await api<BookingType>(`/types${query}`, 'POST', fields);
      onSaved();
    } catch (e) {
      setError(describe(e));
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!existing || !(await ask(`Remove “${existing.name}”?`, 'Remove it', 'Bookings already made with it stay.'))) return;
    api(`/types/${existing.id}`, 'DELETE').then(onSaved).catch((e: unknown) => setError(describe(e)));
  };
  const people = team.state === 'ready' ? team.data.data.filter((m) => m.active) : [];
  // A step's boxes are checked before leaving it, so a missing name is asked for where it goes.
  const onStep = (n: number) => { if (n < step || body.current?.reportValidity()) go(n); };

  return (
    <Modal title={existing ? existing.name : 'New booking type'} intro={existing ? undefined : 'Something people can book. Only the first step needs filling in.'} onClose={onClose}>
      <form class="ui-modal__form" ref={body} onSubmit={(e) => {
        e.preventDefault();
        if (existing || last) void save();
        else go(step + 1);
      }}>
        <Steps label="Booking type" steps={STEPS} at={step} reached={reached} onStep={onStep} />
        <div class="ui-modal__body">
          <div class="form">
            {error && <Notice tone="error">{error}</Notice>}
            {step === 0 && <>
          <div class="field">
            <span>What people book</span>
            <div class="segmented segmented--wide" role="radiogroup" aria-label="What people book">
              {([['appointment', 'An appointment', 'One person at a time'], ['group', 'A place in a group', 'A class, workshop or tour: several people at once']] as const).map(([k, l, h]) => (
                <button type="button" key={k} role="radio" aria-checked={fields.kind === k} class={fields.kind === k ? 'is-active' : ''}
                        onClick={() => set(k === 'group'
                          ? { kind: k, location_kind: fields.location_kind === 'ask' ? 'in_person' : fields.location_kind, duration: fields.duration === 30 ? 60 : fields.duration }
                          : { kind: k })}>
                  <strong>{l}</strong><small>{h}</small>
                </button>
              ))}
            </div>
          </div>
          {people.length > 1 && (
            <Select label={group ? 'Who usually runs it' : "Who it's with"} value={forUser} onValue={setForUser} options={people.map((m) => [m.id, m.name])} />
          )}
          <div class="form-grid">
            <Field label="Name" value={fields.name} onValue={(name) => set({ name })} required placeholder={group ? 'Vinyasa' : 'Initial consultation'} />
            <Field label="Its web address" value={fields.slug} onValue={(slug) => set({ slug })} placeholder="Made from the name" />
          </div>
          <TextArea label="Description" value={fields.description} rows={2} onValue={(description) => set({ description })} hint="Shown to customers before they book." />
          <div class="field">
            <span>Colour</span>
            <div class="swatches">
              {COLOURS.map((c) => (
                <button type="button" key={c} class={`swatch${fields.colour === c ? ' is-active' : ''}`} style={{ background: c }}
                        aria-label={`Colour ${c}`} onClick={() => set({ colour: c })} />
              ))}
            </div>
          </div>
          <div class="form-grid">
            <Select label="Length" value={String(fields.duration)} onValue={(v) => set({ duration: Number(v) })}
                    options={[...new Set([...LENGTHS, fields.duration])].sort((a, b) => a - b).map((m) => [String(m), duration(m)])} />
            {group && <>
              <Field label="Places in each session" type="number" value={String(fields.capacity)}
                     onValue={(v) => set({ capacity: Math.max(1, Math.min(1000, Number(v) || 1)) })} required
                     hint="A session in a smaller room gets fewer." />
              <Checkbox label="A waiting list when it's full" hint="The first in line gets a cancelled place."
                        checked={fields.waitlist} onChecked={(waitlist) => set({ waitlist })} />
              {hub && <Checkbox label="Needs a pack or membership"
                        hint="People book it in the member area with a class from their pack or membership (Members). Cancelling in time gives the class back."
                        checked={fields.needs_credit} onChecked={(needs_credit) => set({ needs_credit })} />}
              {hub && fields.needs_credit && <Field label="Classes each place uses" type="number" value={String(fields.credit_cost)}
                     onValue={(v) => set({ credit_cost: Math.max(1, Math.min(20, Number(v) || 1)) })}
                     hint="Usually 1. A workshop could use 2." />}
            </>}
            {!group && <div class="field">
              <span>Customers may also choose</span>
              <div class="chips">
                {LENGTHS.filter((m) => m !== fields.duration).map((m) => (
                  <label key={m} class={`chip${fields.durations.includes(m) ? ' is-active' : ''}`}>
                    <input type="checkbox" checked={fields.durations.includes(m)} onChange={(e) => set({
                      durations: e.currentTarget.checked ? [...fields.durations, m] : fields.durations.filter((d) => d !== m),
                    })} />
                    {duration(m)}
                  </label>
                ))}
              </div>
            </div>}
          </div>
            </>}
            {step === 1 && <>
          <Select label="How you'll meet" value={fields.location_kind} onValue={(v) => set({ location_kind: v as LocationKind })}
                  options={(Object.entries(LOCATION) as Array<[string, string]>).filter(([k]) => !group || k !== 'ask')} />
          {fields.location_kind === 'in_person' && (
            <TextArea label="Address" value={fields.location_value} onValue={(location_value) => set({ location_value })} rows={2} required />
          )}
          {fields.location_kind === 'phone' && (
            <>
              <Select label="Who calls" value={fields.phone_direction} onValue={(v) => set({ phone_direction: v as 'we_call' | 'they_call' })}
                      options={[['we_call', "We call the customer (we'll ask for their number)"], ['they_call', 'The customer calls us']]} />
              {fields.phone_direction === 'they_call' && (
                <Field label="Number to call" value={fields.location_value} onValue={(location_value) => set({ location_value })} required />
              )}
            </>
          )}
          {fields.location_kind === 'url' && (
            <Field label="Meeting address" type="url" value={fields.location_value} onValue={(location_value) => set({ location_value })}
                   placeholder="https://zoom.us/j/…" hint="Your Zoom, Teams or Google Meet link. Sent to customers once booked." required />
          )}
          {fields.location_kind === 'jitsi' && (
            <p class="hint">{group ? 'Each session gets one private video room, shared by everyone in it.' : 'Each booking gets its own private video room, sent to the customer once booked.'}</p>
          )}
          {fields.location_kind === 'ask' && (
            <p class="hint">Customers type where they'd like to meet, or the number to call them on.</p>
          )}
            </>}
            {step === 2 && group && <>
          <p class="hint">A group runs in its sessions, not in your hours. Add sessions under <Link href="/">Bookings</Link>.</p>
          <div class="form-grid">
            <Select label="People can book up to" value={String(fields.min_notice)} onValue={(v) => set({ min_notice: Number(v) })}
                    options={withCurrent(NOTICE_CHOICES, fields.min_notice).map(([m, l]) => [String(m), m ? `${l} before` : 'The start'])} />
            <Select label="Sessions open for booking" value={String(fields.max_days_ahead)} onValue={(v) => set({ max_days_ahead: Number(v) })}
                    options={[[7, '1 week ahead'], [14, '2 weeks ahead'], [30, '30 days ahead'], [60, '60 days ahead'], [90, '90 days ahead'],
                      ...(([7, 14, 30, 60, 90].includes(fields.max_days_ahead)) ? [] : [[fields.max_days_ahead, `${fields.max_days_ahead} days ahead`]])]
                      .map(([d, l]) => [String(d), String(l)])} />
          </div>
            </>}
            {step === 2 && !group && <>
          <Loading result={schedules}>
            {() => schedules.state === 'ready' && schedules.data.schedules.length > 1 ? (
              <Select label="Hours" value={fields.schedule_id ?? ''} onValue={(v) => set({ schedule_id: v || null })}
                      options={[['', 'Default hours'], ...schedules.data.schedules.map((s): [string, string] => [s.id, s.name])]} />
            ) : (
              <p class="hint">Uses your hours from <Link href="/availability">Availability</Link>.</p>
            )}
          </Loading>
          <div class="form-grid">
            <Select label="Least notice" value={String(fields.min_notice)} onValue={(v) => set({ min_notice: Number(v) })}
                    options={withCurrent(NOTICE_CHOICES, fields.min_notice).map(([m, l]) => [String(m), l])} />
            <Select label="Furthest ahead" value={String(fields.max_days_ahead)} onValue={(v) => set({ max_days_ahead: Number(v) })}
                    options={[[7, '1 week'], [14, '2 weeks'], [30, '30 days'], [60, '60 days'], [90, '90 days'], [180, '6 months'], [365, '1 year'],
                      ...(([7, 14, 30, 60, 90, 180, 365].includes(fields.max_days_ahead)) ? [] : [[fields.max_days_ahead, `${fields.max_days_ahead} days`]])]
                      .map(([d, l]) => [String(d), String(l)])} />
            <Select label="Free time before" value={String(fields.buffer_before)} onValue={(v) => set({ buffer_before: Number(v) })}
                    options={[0, 5, 10, 15, 30, 45, 60].map((m) => [String(m), m ? duration(m) : 'None'])} />
            <Select label="Free time after" value={String(fields.buffer_after)} onValue={(v) => set({ buffer_after: Number(v) })}
                    options={[0, 5, 10, 15, 30, 45, 60].map((m) => [String(m), m ? duration(m) : 'None'])} />
            <Select label="Start times every" value={String(fields.slot_interval ?? '')} onValue={(v) => set({ slot_interval: v ? Number(v) : null })}
                    options={[['', `${duration(fields.duration)} (its length)`], ...[15, 30, 60].filter((m) => m !== fields.duration).map((m): [string, string] => [String(m), duration(m)])]} />
            <Field label="Most a day" type="number" value={fields.daily_cap ? String(fields.daily_cap) : ''} onValue={(v) => set({ daily_cap: v ? Number(v) : null })} placeholder="No limit" />
          </div>
            </>}
            {step === 3 && <QuestionsEditor questions={fields.questions} onChange={(questions) => set({ questions })} />}
            {step === 4 && <>
          <TextArea label="Instructions" value={fields.instructions} rows={3} onValue={(instructions) => set({ instructions })} hint="Shown after booking and in the confirmation email: parking, what to bring." />
          <Field label="Form to fill in beforehand" type="url" value={fields.form_link} onValue={(form_link) => set({ form_link })} placeholder="https://…" hint="A link to a form, included in the confirmation." />
          <div class="form-grid">
            <Select label="Reminder email" value={String(fields.reminders[0] ?? 0)} onValue={(v) => set({ reminders: v === '0' ? [] : [Number(v), ...fields.reminders.slice(1)] })}
                    options={[['0', 'None'], ['60', '1 hour before'], ['120', '2 hours before'], ['1440', '1 day before'], ['2880', '2 days before'], ['10080', '1 week before']]} />
            <Select label="Second reminder" value={String(fields.reminders[1] ?? 0)} onValue={(v) => set({ reminders: [fields.reminders[0] ?? 1440, ...(v === '0' ? [] : [Number(v)])] })}
                    options={[['0', 'None'], ['60', '1 hour before'], ['120', '2 hours before'], ['1440', '1 day before']]} />
          </div>
          <Checkbox label="Offer to join our newsletter (Campaign)" hint="An unticked box on the booking form. Set up Campaign in Settings, Connections." checked={fields.newsletter} onChecked={(newsletter) => set({ newsletter })} />
            </>}
            {step === 5 && <>
          {!group && <Checkbox label="I approve each booking first" hint="Customers get a 'request received' email; it's confirmed once you approve it." checked={fields.requires_approval} onChecked={(requires_approval) => set({ requires_approval })} />}
          <Checkbox label="Customers can cancel online" checked={fields.allow_cancel} onChecked={(allow_cancel) => set({ allow_cancel })} />
          {!group && <Checkbox label="Customers can reschedule online" checked={fields.allow_reschedule} onChecked={(allow_reschedule) => set({ allow_reschedule })} />}
          {(fields.allow_cancel || (!group && fields.allow_reschedule)) && (
            <Select label="Up until" value={String(fields.change_notice)} onValue={(v) => set({ change_notice: Number(v) })}
                    options={withCurrent(NOTICE_CHOICES, fields.change_notice).map(([m, l]) => [String(m), m ? `${l} before` : 'The start'])} />
          )}
          <Checkbox label="Bookable" hint="Switch off to stop new bookings; existing ones stay." checked={fields.active} onChecked={(active) => set({ active })} />
          <Checkbox label="Only by its own link" hint="Not listed on your booking page." checked={fields.hidden} onChecked={(hidden) => set({ hidden })} />
            {existing && <div class="actions"><Button variant="danger" onClick={() => void remove()}>Remove this booking type</Button></div>}
            </>}
          </div>
        </div>
        <div class="ui-modal__foot">
          <span class="row-actions">
            <Button type="submit" variant="primary" busy={busy}>{existing ? 'Save' : last ? 'Make it' : 'Next'}</Button>
            {!existing && !last && step >= 1 && <Button busy={busy} onClick={() => { if (body.current?.reportValidity()) void save(); }}>That’s all, make it</Button>}
          </span>
          <span class="row-actions">
            {step > 0 && <Button onClick={() => go(step - 1)}>Back</Button>}
            {existing && !last && <Button onClick={() => onStep(step + 1)}>Next</Button>}
            <Button onClick={onClose}>Cancel</Button>
          </span>
        </div>
      </form>
    </Modal>
  );
}

function needsPlace(f: BookingTypeFields): boolean {
  return !f.location_value.trim() && (f.location_kind === 'in_person' || f.location_kind === 'url' || (f.location_kind === 'phone' && f.phone_direction === 'they_call'));
}

function withCurrent(choices: Array<[number, string]>, current: number): Array<[number, string]> {
  return choices.some(([m]) => m === current) ? choices : [...choices, [current, notice(current)]];
}

const PRESETS: Array<{ label: string; questions: Question[] }> = [
  {
    label: 'Phone number',
    questions: [{ id: 'phone', label: 'Phone number', kind: 'phone', required: true, options: [], help: '' }],
  },
  {
    label: 'Birth details (astrology)',
    questions: [
      { id: 'birth_date', label: 'Date of birth', kind: 'date', required: true, options: [], help: '' },
      { id: 'birth_time', label: 'Time of birth', kind: 'time', required: false, options: [], help: 'As exact as you know it. Leave blank if unknown.' },
      { id: 'birth_place', label: 'Place of birth', kind: 'text', required: true, options: [], help: 'Town and country.' },
    ],
  },
  {
    label: 'Reason for booking',
    questions: [{ id: 'reason', label: 'What would you like to talk about?', kind: 'long_text', required: false, options: [], help: '' }],
  },
];

function QuestionsEditor({ questions, onChange }: { questions: Question[]; onChange: (q: Question[]) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const update = (index: number, patch: Partial<Question>) => onChange(questions.map((q, i) => (i === index ? { ...q, ...patch } : q)));
  const add = () => {
    let n = questions.length + 1;
    while (questions.some((q) => q.id === `q${n}`)) n++;
    onChange([...questions, { id: `q${n}`, label: '', kind: 'text', required: false, options: [], help: '' }]);
    setOpen(`q${n}`);
  };
  const move = (index: number, by: number) => {
    const next = [...questions];
    const [item] = next.splice(index, 1);
    next.splice(index + by, 0, item!);
    onChange(next);
  };
  return (
    <>
      <p class="muted">Name and email are always asked. Add anything else you need to know.</p>
      {questions.map((q, i) => (q.id === open ? (
        <div class="question" key={q.id}>
          <div class="form-grid">
            <Field label="Question" value={q.label} onValue={(label) => update(i, { label })} />
            <Select label="Answer" value={q.kind} onValue={(v) => update(i, { kind: v as QuestionKind })} options={Object.entries(QUESTION) as Array<[string, string]>} />
          </div>
          {q.kind === 'choice' && (
            <label class="field">
              <span>Choices, one per line</span>
              <textarea rows={3} value={q.options.join('\n')}
                        onChange={(e) => update(i, { options: e.currentTarget.value.split('\n').map((o) => o.trim()).filter(Boolean) })} />
            </label>
          )}
          <Field label="Help under it" value={q.help} onValue={(help) => update(i, { help })} />
          <div class="row-actions question__actions">
            <Checkbox label="They must answer this" checked={q.required} onChecked={(required) => update(i, { required })} />
            <Button onClick={() => setOpen(null)}>Done</Button>
          </div>
        </div>
      ) : (
        <div class="question question--shut" key={q.id}>
          <span><strong>{q.label || 'No words yet'}</strong> <span class="muted small">{QUESTION[q.kind]}{q.required ? ', must answer' : ''}</span></span>
          <span class="row-actions">
            <Button onClick={() => setOpen(q.id)}>Change</Button>
            <Button disabled={i === 0} onClick={() => move(i, -1)}>↑</Button>
            <Button disabled={i === questions.length - 1} onClick={() => move(i, 1)}>↓</Button>
            <Button variant="danger" onClick={() => onChange(questions.filter((_, j) => j !== i))}>Remove</Button>
          </span>
        </div>
      )))}
      <div class="row-actions row-actions--left">
        <Button onClick={add}>Add a question</Button>
        {PRESETS.map((p) => (
          <Button key={p.label} onClick={() => onChange([...questions, ...p.questions.filter((n) => !questions.some((q) => q.id === n.id))])}>
            + {p.label}
          </Button>
        ))}
      </div>
    </>
  );
}
