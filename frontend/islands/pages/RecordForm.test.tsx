// The record form's fields against the old page (the form oracle: frontend/test/pages/form-oracle.json, recorded from the
// test world by scripts/record_test_world.py in a throwaway database: every visible field of every tab's form, new, sent
// empty and editing a record, with the controls the server's own field template draws for it, read as
// core/tests_formpayload.py reads them). Each payload is drawn by FieldOf (react-dom/server) and must post what the old
// markup posts: the same names, the same values ticked, chosen or typed, nothing more and nothing less; and offer the same
// choices with the same words. A control switched off posts nothing on either page. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { renderToStaticMarkup } from 'react-dom/server';

import { type Field, FieldOf, QuestionBox } from './RecordForm.js';

interface Control { name: string | null; value: string; on: boolean; type: string; disabled: boolean; label?: string; off?: boolean; group?: string }
interface Case { case: string; field: Field; controls: Control[] }

const ORACLE = JSON.parse(readFileSync(resolve('frontend/test/pages/form-oracle.json'), 'utf8')) as { cases: Case[] };

const decode = (text: string): string => text.replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&lt;/g, '<')
  .replace(/&gt;/g, '>').replace(/&amp;/g, '&');
const squash = (text: string): string => decode(text).replace(/<[^>]*>/g, '').split(/\s+/).filter(Boolean).join(' ');
const attr = (tag: string, name: string): string | null => {
  const found = new RegExp(`\\s${name}="([^"]*)"`).exec(tag);
  if (found) return decode(found[1] ?? '');
  return new RegExp(`\\s${name}(?=[\\s/>])`).test(tag) ? '' : null;
};

/** The controls of server-rendered markup, as core/tests_formpayload.py's Drawn reads the old page. */
function controlsOf(html: string): Control[] {
  const found: Control[] = [];
  for (const match of html.matchAll(/<input\b[^>]*>/g)) {
    const tag = match[0];
    const type = attr(tag, 'type') ?? 'text';
    const ticks = type === 'checkbox' || type === 'radio';
    found.push({ name: attr(tag, 'name'), value: attr(tag, 'value') ?? (ticks ? 'on' : ''), on: ticks ? attr(tag, 'checked') !== null : true,
      type, disabled: attr(tag, 'disabled') !== null });
  }
  for (const match of html.matchAll(/<select\b([^>]*)>([\s\S]*?)<\/select>/g)) {
    const head = `<select${match[1] ?? ''}>`;
    let group = '';
    for (const part of (match[2] ?? '').matchAll(/<optgroup\b([^>]*)>|<\/optgroup>|<option\b([^>]*)>([\s\S]*?)<\/option>/g)) {
      if (part[0].startsWith('<optgroup')) group = attr(`<optgroup${part[1] ?? ''}>`, 'label') ?? '';
      else if (part[0] === '</optgroup>') group = '';
      else {
        const tag = `<option${part[2] ?? ''}>`;
        found.push({ name: attr(head, 'name'), value: attr(tag, 'value') ?? '', on: attr(tag, 'selected') !== null, type: 'option',
          disabled: attr(head, 'disabled') !== null, label: squash(part[3] ?? ''), off: attr(tag, 'disabled') !== null, group });
      }
    }
  }
  for (const match of html.matchAll(/<textarea\b([^>]*)>([\s\S]*?)<\/textarea>/g)) {
    const tag = `<textarea${match[1] ?? ''}>`;
    found.push({ name: attr(tag, 'name'), value: decode(match[2] ?? '').replace(/^\n/, ''), on: true, type: 'textarea',
      disabled: attr(tag, 'disabled') !== null });
  }
  return found;
}

/** What a form posts from these controls: (name, value) of every enabled, named control that sends something. */
function posted(controls: Control[]): string[] {
  return controls.filter((c) => c.name && !c.disabled && c.on && c.type !== 'file').map((c) => `${c.name}=${c.value}`).sort();
}

/** The choices offered: (name, value, words; for an option the heading it is under and whether it is switched off) of
 *  every option and box of an enabled field. A box switched off on its own is a choice switched off (a tank another
 *  experiment has booked: the old page's option is off, the island's box is), still offered; a switched-off select's
 *  options are not. */
function offered(controls: Control[]): string[] {
  return controls.filter((c) => c.name && (!c.disabled || c.type === 'checkbox') && (c.type === 'option' || c.type === 'checkbox' || c.type === 'radio'))
    .map((c) => `${c.name}|${c.value}${c.label !== undefined ? `|${c.label}` : ''}${c.type === 'option' ? `|${c.group ?? ''}|${c.off ? 'off' : ''}` : ''}`).sort();
}

test('every field of every tab form posts what the old page posts', () => {
  assert.ok(ORACLE.cases.length > 500, 'the oracle has the forms');
  const failures: string[] = [];
  for (const { case: name, field, controls } of ORACLE.cases) {
    const drawn = controlsOf(renderToStaticMarkup(<FieldOf field={field} optional="optional" source={() => undefined} />));
    const want = posted(controls);
    const got = posted(drawn);
    if (JSON.stringify(want) !== JSON.stringify(got)) failures.push(`${name}: posts ${JSON.stringify(got)}, the old page ${JSON.stringify(want)}`);
    const files = (list: Control[]) => list.filter((c) => c.type === 'file' && !c.disabled).map((c) => c.name).sort();
    if (JSON.stringify(files(controls)) !== JSON.stringify(files(drawn))) failures.push(`${name}: file inputs differ`);
  }
  assert.deepEqual(failures.slice(0, 20), [], `${failures.length} fields differ`);
});

test('every choice is offered with the old page\'s words', () => {
  const failures: string[] = [];
  for (const { case: name, field, controls } of ORACLE.cases) {
    const drawn = controlsOf(renderToStaticMarkup(<FieldOf field={field} optional="optional" source={() => undefined} />));
    // the old page draws a multiple choice as a select and its options; the new one as boxes: the values and words count
    const words = (list: Control[]) => offered(list).map((each) => each.split('|').slice(0, 2).join('|'));
    if (JSON.stringify(words(controls)) !== JSON.stringify(words(drawn))) {
      failures.push(`${name}: offers ${JSON.stringify(words(drawn)).slice(0, 200)}, the old page ${JSON.stringify(words(controls)).slice(0, 200)}`);
    }
  }
  assert.deepEqual(failures.slice(0, 20), [], `${failures.length} fields differ`);
});

test('a select offers every option with its words, under its group\'s heading, and an option switched off stays off', () => {
  const failures: string[] = [];
  let grouped = 0;
  for (const { case: name, field, controls } of ORACLE.cases) {
    if (field.widget.kind !== 'select' || field.disabled) continue;
    const drawn = controlsOf(renderToStaticMarkup(<FieldOf field={field} optional="optional" source={() => undefined} />));
    if (controls.some((c) => c.type === 'option' && c.group)) grouped += 1;
    const said = (list: Control[]) => list.filter((c) => c.type === 'option').map((c) => `${c.value}|${c.label}|${c.group ?? ''}|${c.off ? 'off' : ''}`);
    if (JSON.stringify(said(controls)) !== JSON.stringify(said(drawn))) {
      failures.push(`${name}: offers ${JSON.stringify(said(drawn)).slice(0, 240)}, the old page ${JSON.stringify(said(controls)).slice(0, 240)}`);
    }
  }
  assert.ok(grouped > 0, 'the oracle has a select with groups (the employee\'s department)');
  assert.deepEqual(failures.slice(0, 20), [], `${failures.length} selects differ`);
});

test('a field\'s label, help, errors and its required or optional mark are drawn', () => {
  const field = ORACLE.cases.find((each) => each.field.errors.length && each.field.widget.kind === 'text')?.field;
  assert.ok(field, 'the oracle has a refused text field');
  const html = renderToStaticMarkup(<FieldOf field={field} optional="optional" source={() => undefined} />);
  assert.match(html, /class="field has-error"/);
  assert.match(html, /aria-invalid="true"/);
  for (const error of field.errors) assert.ok(squash(html).includes(squash(error)), error);
  const optional = ORACLE.cases.find((each) => !each.field.required && each.field.widget.kind === 'text')?.field;
  assert.ok(optional);
  assert.match(renderToStaticMarkup(<FieldOf field={optional} optional="optional" source={() => undefined} />), /<span class="ui-field-mark">optional<\/span>/);
  // a tick box is never "optional": the question a save asks back goes on only with its box ticked
  const box = ORACLE.cases.find((each) => !each.field.required && each.field.widget.kind === 'checkbox')?.field;
  assert.ok(box);
  assert.doesNotMatch(renderToStaticMarkup(<FieldOf field={box} optional="optional" source={() => undefined} />), /ui-field-mark/);
  // nor a list without an empty choice (where harvested fish go): one of its choices is stored whatever is done
  const choice = ORACLE.cases.find((each) => !each.field.required && each.field.widget.kind === 'select'
    && each.field.widget.groups?.some((group) => group.options.some((option) => option.value === '')))?.field;
  assert.ok(choice);
  const mark = /<span class="ui-field-mark">optional<\/span>/;
  assert.match(renderToStaticMarkup(<FieldOf field={choice} optional="optional" source={() => undefined} />), mark);
  const always = { ...choice, widget: { ...choice.widget, groups: choice.widget.groups?.map((group) => (
    { ...group, options: group.options.filter((option) => option.value !== '') })) } } as typeof choice;
  assert.doesNotMatch(renderToStaticMarkup(<FieldOf field={always} optional="optional" source={() => undefined} />), mark);
});

test('a picklist with nothing to choose says so under it, in a list\'s row too', () => {
  const field = ORACLE.cases.find((each) => each.field.widget.kind === 'select' && each.field.help)?.field;
  assert.ok(field, 'the oracle has a select with a help');
  const noneYet = 'There is none to choose yet: add it under Company › Setup › Sites.';
  const drawn = (each: Field, inRow: boolean) => squash(renderToStaticMarkup(<FieldOf field={each} optional="optional" source={() => undefined} inRow={inRow} />));
  const help = drawn(field, false).replace(drawn({ ...field, help: null }, false), '').trim();
  assert.ok(help);
  assert.ok(drawn({ ...field, noneYet }, false).endsWith(`${help} ${noneYet}`), 'after its help');
  assert.ok(drawn({ ...field, noneYet }, true).endsWith(noneYet));
  assert.ok(!drawn(field, false).includes('none to choose'));
});

test('a field in a row of a list posts what it posts alone, its label for a screen reader only, without help or mark', () => {
  const rows = ORACLE.cases.filter((each) => / rows /.test(each.case));
  assert.ok(rows.length > 30, 'the oracle has the rows of the lists, refused ones too');
  assert.ok(rows.some((each) => each.case.includes(' refused ') && each.field.errors.length), 'a refused row with its errors');
  const failures: string[] = [];
  for (const { case: name, field, controls } of rows) {
    const html = renderToStaticMarkup(<FieldOf field={field} optional="optional" source={() => undefined} inRow />);
    if (JSON.stringify(posted(controlsOf(html))) !== JSON.stringify(posted(controls))) failures.push(`${name}: posts differently in a row`);
    if (html.includes('ui-field-mark')) failures.push(`${name}: a mark in a row`);
    if (field.widget.kind !== 'checkbox' && !/<(label|legend)[^>]*class="sr-only"/.test(html)) failures.push(`${name}: a visible label in a row`);
    for (const error of field.errors) if (!squash(html).includes(squash(error))) failures.push(`${name}: error not said`);
  }
  assert.deepEqual(failures.slice(0, 20), [], `${failures.length} row fields differ`);
});

test('the withdrawal guard\'s question: the warnings, the box with their fingerprint, or why a second person must approve', () => {
  const question = { title: 'Medicine withdrawal', messages: ['Test harvest lies inside this withdrawal.'], secondPerson: null,
    box: { name: 'withdrawal_ack', value: 'f00dfeed', label: 'Go on despite these warnings', help: 'Fish under a medicine withdrawal must not go to food.' } };
  const html = renderToStaticMarkup(<QuestionBox question={question} />);
  assert.deepEqual(posted(controlsOf(html.replace('type="checkbox"', 'type="checkbox" checked=""'))), ['withdrawal_ack=f00dfeed']);
  for (const words of [question.title, ...question.messages, question.box.label, question.box.help]) assert.ok(squash(html).includes(words), words);
  const second = renderToStaticMarkup(<QuestionBox question={{ ...question, box: null, secondPerson: 'A second person must approve this.' }} />);
  assert.equal(controlsOf(second).length, 0, 'no box to tick past it');
  assert.ok(squash(second).includes('A second person must approve this.'));
  assert.ok(squash(second).includes(question.messages[0] ?? ''));
});

test('a dialog says its intro first inside the form, and a Void is the danger button', async () => {
  const { RecordForm } = await import('./RecordForm.js');
  const props = {
    form: { action: '/void/1/', multipart: false, hidden: [], errors: [], tabs: [{ key: 'form', label: '', help: null, hasErrors: false,
      fieldsets: [{ label: '', help: null, fields: [] }] }] },
    csrfToken: 't', submit: 'Void', cancel: { href: '/back/', label: 'Cancel' }, optional: 'optional', tabsLabel: 'Void', hasErrors: '(has errors)',
    delete: null, history: null, danger: true,
    intro: [{ kind: 'help' as const, text: 'Void the feeding of 22.11.2026 in TT-01?' }, { kind: 'notice' as const, tone: 'warning' as const, text: 'Fasting.' }],
  };
  const page = renderToStaticMarkup(<RecordForm {...props} />);
  assert.ok(page.indexOf('Void the feeding of 22.11.2026 in TT-01?') < page.indexOf('type="submit"'), 'the intro comes before the buttons');
  assert.match(page, /<form[^>]*>[^]*Void the feeding of 22\.11\.2026 in TT-01\?[^]*Fasting\./);
  assert.match(page, /data-variant="danger"[^>]*type="submit"|type="submit"[^>]*data-variant="danger"/);
});

test('an info notice of a dialog keeps its line breaks and says the info glyph, never the pending hourglass', async () => {
  const { RecordForm } = await import('./RecordForm.js');
  const props = {
    form: { action: '/delete/1/', multipart: false, hidden: [], errors: [], tabs: [{ key: 'form', label: '', help: null, hasErrors: false,
      fieldsets: [{ label: '', help: null, fields: [] }] }] },
    csrfToken: 't', submit: 'Delete', cancel: { href: '/back/', label: 'Cancel' }, optional: 'optional', tabsLabel: 'Delete',
    hasErrors: '(has errors)', delete: null, history: null, danger: true,
    intro: [{ kind: 'notice' as const, tone: 'info' as const, text: 'Tank 4: 200 kg\nTank 5: 150 kg' }],
    after: [{ kind: 'help' as const, text: 'What the fields will do.' }],
  };
  const page = renderToStaticMarkup(<RecordForm {...props} />);
  assert.ok(page.includes('Tank 4: 200 kg<br/>Tank 5: 150 kg'), 'a line a line');
  assert.ok(page.includes('M12 16v-4') && !page.includes('M5 22h14'), 'the info glyph, not the hourglass');
  // what the fields will do comes after them and before the buttons, in a polite live region filled once drawn
  const region = page.indexOf('aria-live="polite"');
  assert.ok(region > page.indexOf('ui-form-body') && region < page.indexOf('type="submit"'), 'after the fields, before the submit');
});

test('a button among the blocks is one of the record’s own form, and says which was pressed', async () => {
  const { RecordForm } = await import('./RecordForm.js');
  const button = { kind: 'button' as const, label: 'Try it', name: '_draft', value: 'try-the-rule', primary: false, disabled: false };
  const props = {
    form: { action: '/alarm-rules/new/', multipart: false, hidden: [], errors: [], tabs: [{ key: 'form', label: '', help: null, hasErrors: false,
      fieldsets: [{ label: '', help: null, fields: [] }] }] },
    csrfToken: 't', submit: 'Save', cancel: { href: '/back/', label: 'Cancel' }, optional: 'optional', tabsLabel: 'Alarm rule',
    hasErrors: '(has errors)', delete: null, history: null, danger: false, intro: [button],
  };
  const form = /<form[^>]*>[^]*<\/form>/.exec(renderToStaticMarkup(<RecordForm {...props} />))?.[0] ?? '';
  const drawn = /<button[^>]*name="_draft"[^>]*>/.exec(form)?.[0] ?? '';
  assert.match(drawn, /type="submit"/);
  assert.match(drawn, /value="try-the-rule"/);
});

test('a part the server draws is a polled element that says it loads until the first answer', async () => {
  const { RecordForm } = await import('./RecordForm.js');
  const props = {
    form: { action: '/devices/1/', multipart: false, hidden: [], errors: [], tabs: [{ key: 'form', label: '', help: null, hasErrors: false,
      fieldsets: [{ label: '', help: null, fields: [] }] }] },
    csrfToken: 't', submit: 'Save', cancel: { href: '/back/', label: 'Cancel' }, optional: 'optional', tabsLabel: 'Device',
    hasErrors: '(has errors)', delete: null, history: null, danger: false,
    intro: [{ kind: 'live' as const, url: '/devices/1/listening/part/', seconds: 5, loading: 'Loading…' }],
  };
  const page = renderToStaticMarkup(<RecordForm {...props} />);
  const part = /<div[^>]*data-poll="\/devices\/1\/listening\/part\/"[^>]*>(.*?)<\/div>/.exec(page);
  assert.ok(part, 'frontend/poll.ts finds it');
  assert.equal(attr(part[0], 'data-poll-every'), '5');
  assert.equal(attr(part[0], 'data-poll-state'), 'loading');
  assert.equal(squash(part[1] ?? ''), 'Loading…');
});
