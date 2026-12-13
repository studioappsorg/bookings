/**
 * Bookings ·
 * web/src/settings/Messages.tsx
 *
 * The wording of every email, to customers and to the team, with {placeholders} for the
 * booking's details. Each can be switched off or put back to the standard wording.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Pages } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api } from '../api';
import { FormBox } from '../box';
import { useStaff } from '../session';
import { Button, Checkbox, Field, Loading, TextArea, useLoad, useSubmit } from '../ui';

interface Template {
  subject: string;
  body: string;
  changed: boolean;
  enabled: boolean;
}

interface Templates {
  templates: Record<'customer' | 'team', Record<string, Template>>;
  placeholders: Record<string, string>;
}

const NAMES: Record<string, string> = {
  created: 'Booked',
  requested: 'Request received (needs approval)',
  approved: 'Approved',
  declined: 'Declined',
  rescheduled: 'Moved',
  cancelled: 'Cancelled',
  reminder: 'Reminder',
  teacher_changed: 'Change of team member (groups)',
};

export function MessagesTab() {
  const staff = useStaff();
  const [data, reload] = useLoad(() => api<Templates>('/email/templates'));
  const [open, setOpen] = useState<string | null>(null);
  const [audience, setAudience] = useState<'customer' | 'team'>('customer');
  return (
    <Loading result={data}>
      {() => data.state === 'ready' && (
        <>
            <section class="card form-card">
              <div class="segmented" role="group" aria-label="Who to">
                <button type="button" class={audience === 'customer' ? 'is-active' : ''} aria-pressed={audience === 'customer'} onClick={() => setAudience('customer')}>To customers</button>
                <button type="button" class={audience === 'team' ? 'is-active' : ''} aria-pressed={audience === 'team'} onClick={() => setAudience('team')}>To your team</button>
              </div>
              <Pages key={audience} items={Object.entries(data.data.templates[audience])} row={56} head={0}>{(shown) => (
              <ul class="plain-list">
                {shown.map(([event, t]) => {
                  const key = `${audience}/${event}`;
                  return (
                    <li key={key} class="message-row">
                      {open === key && (
                        <Editor audience={audience} event={event} template={t} placeholders={data.data.placeholders}
                                onDone={() => { setOpen(null); reload(); }} />
                      )}
                          <span>
                            <strong>{event === 'teacher_changed' ? `Change of ${staff.oneLower} (groups)` : NAMES[event] ?? event}</strong>{' '}
                            {!t.enabled && <span class="badge">Off</span>}
                            {t.changed && <span class="badge">Your wording</span>}
                            <div class="muted small">{t.subject}</div>
                          </span>
                          <span class="row-actions"><Button onClick={() => setOpen(key)}>Edit</Button></span>
                    </li>
                  );
                })}
              </ul>
              )}</Pages>
            </section>
        </>
      )}
    </Loading>
  );
}

function Editor({ audience, event, template, placeholders, onDone }: {
  audience: string; event: string; template: Template; placeholders: Record<string, string>; onDone: () => void;
}) {
  const staff = useStaff();
  const [subject, setSubject] = useState(template.subject);
  const [body, setBody] = useState(template.body);
  const [enabled, setEnabled] = useState(template.enabled);
  const [preview, setPreview] = useState<{ subject: string; text: string } | null>(null);
  const save = useSubmit(async () => {
    await api(`/email/templates/${audience}/${event}`, 'PUT', { subject, body, enabled });
    onDone();
  });
  const reset = async () => {
    await api(`/email/templates/${audience}/${event}`, 'DELETE');
    onDone();
  };
  const show = async () => setPreview(await api(`/email/templates/${audience}/${event}/preview`, 'POST', { subject, body }));
  return (
    <FormBox title={event === 'teacher_changed' ? `Change of ${staff.oneLower} (groups)` : NAMES[event] ?? event} intro={audience === 'customer' ? 'Sent to the customer' : 'Sent to the person booked'} action="Save" busy={save.busy} error={save.error}
             onSubmit={save.onSubmit} onClose={onDone} close="Close"
             extra={<><Button onClick={() => void show()}>Preview</Button>{template.changed && <Button onClick={() => void reset()}>Standard words</Button>}</>}>
      {preview && (
        <div class="inset">
          <strong>{preview.subject}</strong>
          <pre class="message-preview">{preview.text}</pre>
        </div>
      )}
      <Checkbox label="Send this email" checked={enabled} onChecked={setEnabled} />
      <Field label="Subject" value={subject} onValue={setSubject} required />
      <TextArea label="Message" value={body} onValue={setBody} rows={8} />
      <details>
        <summary class="small">Words that fill themselves in</summary>
        <dl class="facts small">
          {Object.entries(placeholders).map(([k, v]) => <div key={k}><dt><code>{`{${k}}`}</code></dt><dd>{v}</dd></div>)}
        </dl>
      </details>
    </FormBox>
  );
}
