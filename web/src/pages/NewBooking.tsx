/**
 * Bookings ·
 * web/src/pages/NewBooking.tsx
 *
 * Booking on a customer's behalf (a phone call, a walk-in), a step at a time.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Modal, Steps } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, type Booking, type BookingType, type Customer } from '../api';
import { Link, navigate } from '../router';
import { useManages, useSession } from '../session';
import { sidesChanged } from '../sides';
import { startOf, TimePicker, type Chosen } from '../slots';
import { dateIn, duration, type Hours } from '../time';
import { Button, Checkbox, describe, Field, Loading, Notice, TextArea, useLoad } from '../ui';

const STEPS = ['What', 'When', 'Who'];

export function NewBooking({ onClose }: { onClose: () => void }) {
  const { session } = useSession();
  const owner = useManages();
  const zone = session.user.time_zone;
  const hours = session.organisation.time_format as Hours;
  const asked = new URLSearchParams(location.search);
  const [customerId] = useState(asked.get('customer'));
  const at = asked.get('at');  // from Who's free: a type and a start time, straight to "Who"
  const [first] = useState(asked.get('date') ?? dateIn(at ?? new Date(), zone));
  const [types] = useLoad(() => api<{ data: BookingType[] }>(`/types${owner ? '?everyone=true' : ''}`));
  const [step, setStep] = useState(at ? 2 : 0);
  const [reached, setReached] = useState(at ? 2 : 0);
  const [typeId, setTypeId] = useState(asked.get('type') ?? '');
  const [chosen, setChosen] = useState<Chosen>({ slot: at, force: false, date: first, time: '' });
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [notes, setNotes] = useState('');
  const [notify, setNotify] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const active = types.state === 'ready' ? types.data.data.filter((t) => t.active && t.kind !== 'group') : [];
  const kind = active.find((t) => t.id === typeId) ?? active[0];

  useEffect(() => {
    if (!customerId) return;
    api<Customer>(`/customers/${customerId}`)
      .then((c) => { setName(c.name); setEmail(c.email); setPhone(c.phone); })
      .catch(() => undefined);
  }, [customerId]);

  const go = (n: number) => {
    setStep(n);
    setReached((r) => Math.max(r, n));
  };
  const submit = async (event: Event) => {
    event.preventDefault();
    setError(null);
    try {
      if (step === 0) return go(1);
      const start = startOf(chosen, zone);
      if (step === 1) return go(2);
      setBusy(true);
      const made = await api<Booking>('/bookings', 'POST', {
        type_id: kind!.id, start, customer: { name, email, phone }, staff_notes: notes, notify, force: chosen.force,
      });
      sidesChanged();
      navigate(`/bookings/${made.id}`, { replace: true });
    } catch (e) {
      setError(describe(e));
      setBusy(false);
    }
  };

  return (
    <Modal title="New booking" intro="For a customer who rang or walked in." onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => void submit(e)}>
        <Steps label="New booking" steps={STEPS} at={step} reached={reached} onStep={setStep} />
        <div class="ui-modal__body">
          <div class="form">
            {error && <Notice tone="error">{error}</Notice>}
            {step === 0 && (
              <Loading result={types}>
                {() => (active.length === 0 ? (
                  <Notice>First, say <Link href="/types/new">what people can book</Link>.</Notice>
                ) : (
                  <div class="presets presets--grid">
                    {active.map((t) => (
                      <button key={t.id} type="button" class={`preset${t.id === kind?.id ? ' is-active' : ''}`} aria-pressed={t.id === kind?.id}
                              onClick={() => { if (t.id !== kind?.id) { setTypeId(t.id); setChosen({ ...chosen, slot: null }); } }}>
                        <strong>{t.name}</strong>
                        <small>{duration(t.duration)}{owner && t.user_name ? ` with ${t.user_name}` : ''}</small>
                      </button>
                    ))}
                  </div>
                ))}
              </Loading>
            )}
            {step === 1 && kind && (
              <TimePicker of={kind.id} zone={zone} hours={hours} start={first} chosen={chosen} onChoose={(c) => { setChosen(c); setError(null); }}
                          load={(from, days) => api(`/bookings/types/${kind.id}/slots?start=${from}&days=${days}`)} />
            )}
            {step === 2 && (
              <>
                <div class="form-grid">
                  <Field label="Name" value={name} onValue={setName} required />
                  <Field label="Email" type="email" value={email} onValue={setEmail} required />
                  <Field label="Phone" value={phone} onValue={setPhone} />
                </div>
                <TextArea label="Notes, just for your team" value={notes} onValue={setNotes} rows={2} />
                <Checkbox label="Email them a confirmation" checked={notify} onChecked={setNotify} />
              </>
            )}
          </div>
        </div>
        <div class="ui-modal__foot">
          <Button type="submit" variant="primary" busy={busy} disabled={!kind}>{step < 2 ? 'Next' : 'Book'}</Button>
          <span class="row-actions">
            {step > 0 && <Button onClick={() => setStep(step - 1)}>Back</Button>}
            <Button onClick={onClose}>Cancel</Button>
          </span>
        </div>
      </form>
    </Modal>
  );
}
