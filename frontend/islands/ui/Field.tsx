// Form fields (docs/design/system/README.md, Field; the frontend redesign's decision 4): the server is the only validator.
// A field shows the server's errors in words (with the octagon), is aria-invalid and describes itself by its help and its
// errors; ServerForm puts the focus on the first invalid field when the page comes back with errors. Nothing is checked
// again in the browser beyond what the server put on the control (required, min, max, step). The markup is the server's
// own field (templates/registration/_field.html): .field, the label, the control, .help, .errorlist.
import { createContext, type FormEvent, useContext, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';

import { Redraw, redrawOf } from '../../redraw.js';
import { go, type Note, noteOf, send, showMessages, unsentOf, word } from '../../save.js';
import { changeSign, keepFocus } from '../../sign-key.js';
import { Icon } from './Icon.js';
import { drawIsland, readProps } from './mount.js';

/** What a field says under its control: what is wrong first, then where a filled-in value is from, then the hint. */
export interface Said {
  help?: ReactNode | undefined;
  /** the rest of a long help, behind a press ("More about this"); the first sentence is the `help` */
  more?: ReactNode | undefined;
  /** what it says of a value that was filled in for the person ("As last time") */
  suggested?: ReactNode | undefined;
  /** the server's messages for this field, in the page's language */
  errors?: string[] | undefined;
}

interface FieldBase extends Said {
  name: string;
  label: ReactNode;
  required?: boolean | undefined;
  /** across the whole form grid (a text area, a long name) */
  wide?: boolean | undefined;
  disabled?: boolean | undefined;
  /** the required or optional mark after the label, in the page's words ("optional"): every field may carry one */
  mark?: ReactNode | undefined;
  /** the label for a screen reader only: a row of a list whose heading row names its fields */
  labelHidden?: boolean | undefined;
}

/** The label's mark (required or optional), in words from the server. */
export function FieldMark({ mark }: { mark?: ReactNode | undefined }) {
  return mark ? <> <span className="ui-field-mark">{mark}</span></> : null;
}

/** Under every control: FormParts.tsx's too. */
export function Described({ id, help, more, suggested, errors }: Said & { id: string }) {
  const { about } = useContext(FormWords);
  return (
    <>
      {errors && errors.length ? (
        <ul className="errorlist" id={`${id}-errors`}>
          {errors.map((message) => <li key={message} className="ui-field-error"><Icon name="octagon" />{message}</li>)}
        </ul>
      ) : null}
      {suggested ? <p className="ui-suggested" id={`${id}-suggested`}>{suggested}</p> : null}
      {help ? <div className="help" id={`${id}-help`}>{help}</div> : null}
      {more ? <details className="ui-about"><summary>{about}</summary><p className="help">{more}</p></details> : null}
    </>
  );
}

export function describedBy(id: string, { help, suggested, errors }: Said): string | undefined {
  const ids = [errors && errors.length ? `${id}-errors` : '', suggested ? `${id}-suggested` : '', help ? `${id}-help` : ''].filter(Boolean);
  return ids.length ? ids.join(' ') : undefined;
}

export interface TextFieldProps extends FieldBase {
  defaultValue?: string | undefined;
  type?: 'text' | 'email' | 'search' | 'password' | 'tel' | 'url' | undefined;
  /** the keys a phone opens: a figure's with a comma ("7,4" is read as 7.4), or the digits alone for a whole number */
  keys?: 'decimal' | 'numeric' | undefined;
  unit?: ReactNode | undefined;
  placeholder?: string | undefined;
  multiline?: boolean | undefined;
  min?: string | undefined;
  max?: string | undefined;
  step?: string | undefined;
  autoComplete?: string | undefined;
  maxLength?: number | undefined;
  /** a date, a time or a moment typed the European way (frontend/date-input.ts tidies it when the box is left) */
  dateInput?: 'day' | 'time' | 'moment' | undefined;
  /** a figure that may be below 0: the spoken name of its ± button (frontend/sign-key.ts) */
  sign?: string | undefined;
  /** a code typed in capitals (the widget's data-uppercase): put in capitals while typing, as the classic page does */
  uppercase?: boolean | undefined;
  /** a code read off a bag or a label, by hand or by a scanner: no spelling help, and the scanner's Enter goes to the next
   * box (frontend/code-box.ts) */
  code?: boolean | undefined;
}

export function TextField({ name, label, help, more, suggested, errors, required, wide, disabled, defaultValue, type = 'text', keys,
  unit, placeholder, multiline, min, max, step, autoComplete, mark, maxLength, dateInput, uppercase, code, sign, labelHidden }: TextFieldProps) {
  const id = useId();
  const box = useRef<HTMLInputElement>(null);
  const invalid = Boolean(errors && errors.length);
  const input = multiline ? (
    <textarea id={id} name={name} defaultValue={defaultValue} required={required} disabled={disabled}
      placeholder={placeholder} maxLength={maxLength} aria-invalid={invalid || undefined} aria-describedby={describedBy(id, { help, suggested, errors })} />
  ) : (
    <input id={id} ref={box} name={name} type={type} defaultValue={defaultValue} required={required} disabled={disabled}
      placeholder={placeholder} inputMode={keys} min={min} max={max} step={step}
      autoComplete={autoComplete ?? (code ? 'off' : undefined)} maxLength={maxLength} data-date-input={dateInput}
      data-uppercase={uppercase ? '' : undefined} {...(code ? { 'data-code': '', autoCapitalize: uppercase ? 'characters' : 'off', autoCorrect: 'off',
        spellCheck: false, enterKeyHint: 'next' as const } : {})}
      onInput={uppercase ? (event: FormEvent<HTMLInputElement>) => {
        const box = event.currentTarget;
        const { selectionStart, selectionEnd } = box;
        box.value = box.value.toUpperCase();
        box.setSelectionRange(selectionStart, selectionEnd);
      } : undefined} aria-invalid={invalid || undefined} aria-describedby={describedBy(id, { help, suggested, errors })} />
  );
  const control = sign ? (
    <span className="ui-sign">{input}<button type="button" className="ui-sign-key" tabIndex={-1} aria-label={sign} onMouseDown={keepFocus}
      onClick={() => { if (box.current) changeSign(box.current); }}>±</button></span>
  ) : input;
  return (
    <div className={invalid ? 'field has-error' : 'field'} data-wide={wide ? '' : undefined}>
      <label htmlFor={id} className={labelHidden ? 'sr-only' : undefined}>{label}<FieldMark mark={mark} /></label>
      {unit ? <span className="ui-unit">{control}<span className="ui-unit-label">{unit}</span></span> : control}
      <Described id={id} help={help} more={more} suggested={suggested} errors={errors} />
    </div>
  );
}

export interface SelectOption { value: string; label: string; disabled?: boolean | undefined }

export interface SelectFieldProps extends FieldBase {
  options: SelectOption[];
  /** options under their group's heading (an <optgroup> each; a group without a label: its options as they are), after
   *  `options`: two options of the same name under two headings stay two different choices */
  groups?: { label: string | null; options: SelectOption[] }[] | undefined;
  defaultValue?: string | undefined;
}

/** A native select (the design's, with its chevron): the platform's own list on a phone, no popover to manage. */
const optionOf = (option: SelectOption) => <option key={option.value} value={option.value} disabled={option.disabled || undefined}>{option.label}</option>;

export function SelectField({ name, label, help, more, suggested, errors, required, wide, disabled, options, groups, defaultValue, mark, labelHidden }: SelectFieldProps) {
  const id = useId();
  const invalid = Boolean(errors && errors.length);
  return (
    <div className={invalid ? 'field has-error' : 'field'} data-wide={wide ? '' : undefined}>
      <label htmlFor={id} className={labelHidden ? 'sr-only' : undefined}>{label}<FieldMark mark={mark} /></label>
      <select id={id} name={name} defaultValue={defaultValue} required={required} disabled={disabled}
        aria-invalid={invalid || undefined} aria-describedby={describedBy(id, { help, suggested, errors })}>
        {options.map(optionOf)}
        {groups?.map((group, index) => (group.label
          ? <optgroup key={`${group.label}-${index}`} label={group.label}>{group.options.map(optionOf)}</optgroup>
          : group.options.map(optionOf)))}
      </select>
      <Described id={id} help={help} more={more} suggested={suggested} errors={errors} />
    </div>
  );
}

export interface CheckboxGroupProps extends FieldBase {
  /** an option switched off by the server (a tank another experiment has booked) cannot be ticked */
  options: { value: string; label: string; disabled?: boolean | undefined }[];
  defaultValues?: string[] | undefined;
}

/** Boxes to tick, one or more (Supplies, Topics): a fieldset named by its legend. */
export function CheckboxGroup({ name, label, help, more, suggested, errors, wide, disabled, options, defaultValues = [], mark, labelHidden }: CheckboxGroupProps) {
  const id = useId();
  const invalid = Boolean(errors && errors.length);
  return (
    <fieldset className={invalid ? 'field field-set has-error' : 'field field-set'} data-wide={wide ? '' : undefined}
      aria-describedby={describedBy(id, { help, suggested, errors })} aria-invalid={invalid || undefined} disabled={disabled}>
      <legend className={labelHidden ? 'sr-only' : undefined}>{label}<FieldMark mark={mark} /></legend>
      <div className="ui-checks">
        {options.map((option) => (
          <label key={option.value} className="ui-check">
            <input type="checkbox" name={name} value={option.value} defaultChecked={defaultValues.includes(option.value)}
              disabled={option.disabled || undefined} />
            {option.label}
          </label>
        ))}
      </div>
      <Described id={id} help={help} more={more} suggested={suggested} errors={errors} />
    </fieldset>
  );
}

/** A value chosen once and shown where its field stood ("Chosen once, at creation"). */
export function FixedField({ label, value, help, more }: { label: ReactNode; value: ReactNode; help?: ReactNode; more?: ReactNode }) {
  const id = useId();
  return (
    <div className="field">
      <span className="field-label" id={`${id}-label`}>{label}</span>
      <span className="ui-fixed" aria-labelledby={`${id}-label`}>{value}</span>
      <Described id={id} help={help} more={more} />
    </div>
  );
}

export interface ServerFormProps {
  action: string;
  /** the form's CSRF token, as the server put it in the props */
  csrfToken: string;
  /** an error of the whole form (not of one field) */
  formErrors?: string[] | undefined;
  children: ReactNode;
  actions: ReactNode;
  method?: 'post' | 'get' | undefined;
  /** what the form is, for a screen reader */
  label?: string | undefined;
  /** it carries files (a library document's PDF) */
  multipart?: boolean | undefined;
  /** leave every check to the server, as the old page's novalidate (a form over several tabs: the browser cannot point at
   * a field on a hidden tab) */
  noValidate?: boolean | undefined;
  /** draws the form from the props of the page the server answered with (this island's): a draft's, or with what a save was
   * `refused` for. False when they hold no such form. Without it the whole island is drawn again, what is typed in another
   * form of it gone. */
  redrawn?: ((props: unknown, refused: boolean) => boolean) | undefined;
  /** what an alert says when Esc stopped a save (it may already be recorded); none given, the page's (`FormWords`) */
  stopped?: string | undefined;
  /** how many things are to be put right and where (core.formpayload.wrong), over the fields, each name a way to its box */
  wrong?: Wrong | null | undefined;
  /** its buttons stay in sight at the foot of the window while the form is (a form with boxes to fill in); a one-button form's
   * stand where they are */
  bar?: boolean | undefined;
}

export interface Wrong { said: string; boxes: { name: string; label: string }[] }

/** The words a page gives every server form in it that does not bring its own: a record page's for the forms of its
 * panels (an own form, a row list), which have no props of their own for them (review D5-5). */
export const FormWords = createContext<{ stopped?: string | undefined; about?: string | undefined }>({});

/** A field that changes the form itself (data-refresh) has changed: the form asks the server to draw it again with what was
 * entered, nothing saved (frontend/redraw.ts: what is typed or pressed meanwhile is kept, one rule for both looks). */
export function sendDraft(form: HTMLFormElement, marker: string, name: string, trusted = true) {
  redrawOf(form)?.changed(marker, name, trusted);
}

// What a save closes while it is out: every control of the form's body but its submit buttons, so what is shown is what is saved.
const CONTROLS = 'input:not([type="hidden"]), select, textarea, button:not([type="submit"]), [role="combobox"], [contenteditable="true"]';

/** What the form says about itself, above its buttons (redraw.ts). */
function FormNotes({ notes }: { notes: Note[] }) {
  return (
    <div data-form-notes="" className="form-notes" tabIndex={-1}>
      {notes.map(({ key, text, lines, link, again }) => (
        <div key={key} className="ui-notice" data-tone={key === 'changed' ? 'warning' : 'critical'} role="alert">
          <Icon name={key === 'changed' ? 'alert' : 'octagon'} />
          <div className="ui-notice-body">
            <p>{text ?? word(key)}</p>
            {lines?.length ? <ul>{lines.map((line, index) => <li key={index}>{line}</li>)}</ul> : null}
            {link ? <a className="ui-btn" href={link.href} target="_blank" rel="noopener">{word(link.key)}</a> : null}
            {again ? <button type="button" className="ui-btn" onClick={again}>{word('retry')}</button> : null}
          </div>
        </div>
      ))}
    </div>
  );
}

/** A form Django receives and validates, sent by the page, which stays until the answer has come (frontend/save.ts): then
 * the page the server names is opened, or the form is drawn with what was refused, the focus on the first invalid field, or it
 * says why it is not known to be saved, everything typed still in it. While it is out it is busy: its fields are closed (what
 * is shown is what is saved), its submit buttons are switched off and say so (aria-busy), and a second press sends nothing.
 * Coming back to the page from the browser's history (bfcache, pageshow) makes it ready again; so does Esc, which stops the
 * sending, so a stopped save is not busy for good.
 * A field that changes the form itself asks for a draft (`sendDraft`; a button named with the marker too, Add factor): the
 * answer is drawn in place (`redrawn`), the fields stay open meanwhile, and a press waits for it (frontend/redraw.ts). */
export function ServerForm({ action, csrfToken, formErrors, children, actions, method = 'post', label, multipart, noValidate = false,
  redrawn, stopped: own, wrong, bar = true }: ServerFormProps) {
  const words = useContext(FormWords);
  const stopped = own ?? words.stopped;
  const form = useRef<HTMLFormElement>(null);
  const fields = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const [halted, setHalted] = useState(false);
  const [said, tell] = useState<{ notes: Note[]; waits: string }>({ notes: [], waits: '' });
  const latest = useRef(redrawn);
  latest.current = redrawn;
  const out = useRef<AbortController | null>(null);
  // the first invalid field; a group of boxes (a fieldset: a box group, the matrix, a link list) is not focusable, so its
  // first control takes the focus and the group's legend and errors are read with it
  const toWrong = (): boolean => {
    const first = form.current?.querySelector<HTMLElement>('[aria-invalid="true"]');
    const target = first?.matches('fieldset') ? first.querySelector<HTMLElement>('input:not([type="hidden"]), select, textarea, button') : first;
    target?.focus();
    return Boolean(target);
  };
  useEffect(() => { toWrong(); }, []);
  /** To the box of the list over the form: the fold it lies in is opened, the box focused and shown. */
  const toBox = (name: string) => {
    const box = [...form.current?.querySelectorAll<HTMLElement>(`[name="${CSS.escape(name)}"]`) ?? []].find((each) => !each.matches('[type="hidden"]'));
    const fold = box?.closest('details');
    if (fold) fold.open = true;
    box?.focus({ preventScroll: true });
    (box?.closest('.field') ?? box)?.scrollIntoView({ block: 'center' });
  };
  /** This island's part of a page the server answered with, drawn in place. */
  const draw = (page: Document, refused: boolean): boolean => {
    const island = form.current?.closest<HTMLElement>('[data-island]');
    const root = island && page.querySelector<HTMLElement>(`[data-island="${CSS.escape(island.dataset.island ?? '')}"]`);
    if (!root) return false;
    const props = readProps<object>(root);
    if (latest.current) return latest.current(props, refused);
    return refused && drawIsland(island, props);
  };
  // What the form asks and says between a press and its answer (redraw.ts).
  useEffect(() => {
    const element = form.current;
    if (!element || method !== 'post') return undefined;
    const redraw = new Redraw(element, {
      draw: ({ text }) => (draw(new DOMParser().parseFromString(text, 'text/html'), false) ? element : null),
      tell: (notes, waits) => { tell({ notes, waits }); },
      now: (act) => { flushSync(act); },
    });
    return () => {
      out.current?.abort();
      redraw.dispose();
    };
  }, [method]);
  const settle = () => {
    out.current = null;
    setBusy(false);
  };
  useEffect(() => {
    const ready = (event: PageTransitionEvent) => { if (event.persisted) settle(); };
    window.addEventListener('pageshow', ready);
    return () => window.removeEventListener('pageshow', ready);
  }, []);
  // Esc stops a save that is out and makes the form ready again: it is never busy for good. A stopped save may have reached
  // the server before it was stopped: the form says so (`stopped`), so the person checks before pressing again (a create's
  // one-time token records it once anyway, review D4-4).
  useEffect(() => {
    const stop = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || !form.current?.getAttribute('aria-busy')) return;
      out.current?.abort();
      window.stop();            // the page that a saved form leads to, on its way
      settle();
      setHalted(true);
      redrawOf(form.current)?.unsent();
    };
    window.addEventListener('keydown', stop);
    return () => window.removeEventListener('keydown', stop);
  }, []);
  // The submit buttons this form switched off while busy, and the fields it closed: only they are ready again after it; a
  // button that is off of its own (a delete a plan blocks) stays off.
  const switched = useRef<HTMLButtonElement[]>([]);
  const closed = useRef<HTMLElement[]>([]);
  useEffect(() => {
    if (busy) {
      for (const button of form.current?.querySelectorAll<HTMLButtonElement>('button[type="submit"]') ?? []) {
        if (!button.disabled) {
          button.disabled = true;
          switched.current.push(button);
        }
        button.setAttribute('aria-busy', 'true');
      }
      closed.current = [...fields.current?.querySelectorAll<HTMLElement>(CONTROLS) ?? []].filter((control) => !control.inert);
      for (const control of closed.current) control.inert = true;
    } else {
      for (const button of switched.current) button.disabled = false;
      for (const control of closed.current) control.inert = false;
      switched.current = [];
      closed.current = [];
      for (const button of form.current?.querySelectorAll<HTMLButtonElement>('button[aria-busy]') ?? []) {
        button.removeAttribute('aria-busy');
        delete button.dataset.saving;
      }
    }
  }, [busy]);
  const save = async (element: HTMLFormElement, pressed: HTMLElement | null) => {
    const stop = out.current = new AbortController();
    const body = new FormData(element, pressed);
    if (pressed) pressed.dataset.saving = word('saving');          // said in the button's own place (ds.css), which keeps its width
    const redraw = redrawOf(element);
    setBusy(true);
    redraw?.sent();
    const ended = await send(element, body, { signal: stop.signal });
    if (out.current !== stop) return;        // stopped, or the page was left
    if (ended.how === 'go') {
      go(ended.url, element, () => {         // busy until its page is gone
        settle();
        redraw?.unsent();
      });
      return;
    }
    flushSync(settle);
    if (ended.how === 'page') {
      const page = new DOMParser().parseFromString(ended.answer.text, 'text/html');
      const unsent = unsentOf(element);
      if (draw(page, true)) {
        showMessages(page);
        redraw?.reset();
        if (form.current) unsent(form.current);
        if (!toWrong()) (form.current?.querySelector('[role="alert"]') ?? document.querySelector('main'))?.scrollIntoView({ block: 'center' });
        return;
      }
    }
    redraw?.unsent(noteOf(ended, element));
  };
  const submit = (event: FormEvent<HTMLFormElement>) => {
    if (method !== 'post') return;
    event.preventDefault();
    const element = event.currentTarget;
    const pressed = (event.nativeEvent as SubmitEvent).submitter;
    if (busy || redrawOf(element)?.holds(pressed)) return;
    setHalted(false);
    void save(element, pressed);
  };
  return (
    <form ref={form} action={action} method={method} aria-label={label} aria-busy={busy || undefined} noValidate={noValidate}
      encType={multipart ? 'multipart/form-data' : undefined} onSubmit={submit}>
      {method === 'post' ? <input type="hidden" name="csrfmiddlewaretoken" value={csrfToken} /> : null}
      {formErrors && formErrors.length ? (
        <div className="ui-notice" data-tone="critical" role="alert">
          <Icon name="octagon" />
          <ul className="ui-notice-body errorlist">{formErrors.map((message) => <li key={message}>{message}</li>)}</ul>
        </div>
      ) : null}
      {wrong ? (
        <div className="ui-wrong">
          <Icon name="octagon" />
          <p>{wrong.said}</p>
          <ul>{wrong.boxes.map((box) => <li key={box.name}><button type="button" onClick={() => toBox(box.name)}>{box.label}</button></li>)}</ul>
        </div>
      ) : null}
      <div className="ui-form-grid" ref={fields}>{children}</div>
      {stopped && halted ? (
        <div className="ui-notice" data-tone="warning" role="alert">
          <Icon name="alert" />
          <p className="ui-notice-body">{stopped}</p>
        </div>
      ) : null}
      {method === 'post' ? <FormNotes notes={said.notes} /> : null}
      <div className={bar ? 'ui-form-actions ui-form-bar' : 'ui-form-actions'}>
        {actions}
        {/* after the buttons: saying it never moves them under a finger on its way */}
        {method === 'post' ? <p className="help" role="status">{said.waits ? word(said.waits) : ''}</p> : null}
      </div>
    </form>
  );
}
