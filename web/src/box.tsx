/**
 * Bookings ·
 * web/src/box.tsx
 *
 * Boxes over the page: a form to fill in, or a question before something that matters.
 *
 * Copyright (c) 2026 Gavin Melhuish
 * MIT License; see LICENSE in the project root.
 * SPDX-License-Identifier: MIT
 */

import { Modal } from '@studioapps/ui';
import { render, type ComponentChildren } from 'preact';
import { useState } from 'preact/hooks';
import { Button, Notice, TextArea } from './ui';

/** A form in a box. `extra` goes beside Cancel, away from the main button. */
export function FormBox({ title, intro, action, busy, disabled, error, extra, close = 'Cancel', danger = false, onSubmit, onClose, children }: {
  title: string;
  intro?: ComponentChildren;
  /** The main button's words. */
  action: string;
  busy?: boolean;
  disabled?: boolean;
  error?: string | null;
  extra?: ComponentChildren;
  /** Words for going back. */
  close?: string;
  /** The main button takes something away: red. */
  danger?: boolean;
  onSubmit: (event: Event) => void;
  onClose: () => void;
  children: ComponentChildren;
}) {
  return (
    <Modal title={title} intro={intro} onClose={onClose}>
      <form class="ui-modal__form" onSubmit={onSubmit}>
        <div class="ui-modal__body">
          <div class="form">
            {error && <Notice tone="error">{error}</Notice>}
            {children}
          </div>
        </div>
        <div class="ui-modal__foot">
          <Button type="submit" variant={danger ? 'danger-solid' : 'primary'} busy={busy} disabled={disabled}>{action}</Button>
          <span class="row-actions">
            {extra}
            <Button onClick={onClose}>{close}</Button>
          </span>
        </div>
      </form>
    </Modal>
  );
}

/** Ask before something that matters: `if (await ask('Void it?', 'Void')) …`. */
export function ask(question: string, yes: string, detail?: string): Promise<boolean> {
  return new Promise((resolve) => {
    const place = document.createElement('div');
    document.body.append(place);
    const answer = (ok: boolean) => {
      render(null, place);
      place.remove();
      resolve(ok);
    };
    render(
      <Modal title={question} onClose={() => answer(false)}>
        {detail && <div class="ui-modal__body"><p>{detail}</p></div>}
        <div class="ui-modal__foot">
          <Button variant="danger" onClick={() => answer(true)}>{yes}</Button>
          <Button onClick={() => answer(false)}>No, go back</Button>
        </div>
      </Modal>,
      place,
    );
  });
}

/** Ask for a few words first, such as a reason. Null if they go back. */
export function askWords(question: string, label: string, yes: string): Promise<string | null> {
  return new Promise((resolve) => {
    const place = document.createElement('div');
    document.body.append(place);
    const answer = (words: string | null) => {
      render(null, place);
      place.remove();
      resolve(words);
    };
    render(<Words question={question} label={label} yes={yes} onAnswer={answer} />, place);
  });
}

function Words({ question, label, yes, onAnswer }: { question: string; label: string; yes: string; onAnswer: (words: string | null) => void }) {
  const [words, setWords] = useState('');
  return (
    <FormBox title={question} action={yes} onClose={() => onAnswer(null)} onSubmit={(e) => { e.preventDefault(); onAnswer(words); }}>
      <TextArea label={label} value={words} onValue={setWords} rows={3} />
    </FormBox>
  );
}
