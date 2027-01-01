// A form that redraws itself: one rule for every look (the classic dialog and the classic pages, components.ts; the record
// form island, islands/ui/Field.tsx). A field whose value decides what else the form asks (`data-refresh`: an equipment
// type, a count's location, a weighing's weight) sends the form as a draft (its marker names the field, nothing is saved)
// and the server's answer is drawn in the form's place. On a farm's network that answer takes seconds, and the person goes
// on working meanwhile (UI-2 of the correctness audit of 2026-12-26: digits typed for a weight landed in the count beside
// it, or vanished; INV-V1: figures typed for one location's lots were recorded as another's). So:
//   - the form stays open while a draft is out. What is typed, chosen or ticked meanwhile is put into the new form, into the
//     same box only: the box of that name, said by the same words and, in a list, of the row that holds what was sent for
//     it. What has no such box any more is said in words, never put in another one and never dropped in silence;
//   - the focus and the caret stay where the person is;
//   - the last draft asked for is the one drawn; nothing is drawn under a finger, a pressed key, an open list of choices or
//     a character being composed;
//   - a press of a submit button (or Enter) that ends the typing is that press: it is sent with what was typed, and no draft
//     starts under it. A press made while a draft is out waits for it and is then carried out once, if the form still shows
//     exactly what it showed when it was pressed; else the person is told to look and press again. While no answer came,
//     nothing is saved: the form shows what belongs to the earlier choice, and says so;
//   - a row asked for while a draft is out is added to the new form.
// Every word is the server's: the texts stand on the page's dialog element (templates/app_base.html), in both looks.
import { heldLinks } from './link-list.js';
import { type Answer, type Ended, type Note, send } from './save.js';

/** The marker of a draft (core.crud.DRAFT): the name of the hidden value, and of a button that asks for one (Add factor). */
export const DRAFT = '_draft';
const WAIT = 30_000;             // ms a draft may take before the form says it did not come
const HELD = 10_000;             // ms a pointer may be down before its end counts as lost (let go outside the window)

export interface Host {
  /** Draws the answer in the form's place and gives the form as it stands now; null when the answer is not this form. */
  draw(answer: Answer): HTMLFormElement | null;
  /** Shows what the form says, and what it is waiting for: its redraw ("updating"), the answer to a save ("saving"), or
   * nothing (""). */
  tell(notes: Note[], waits: '' | 'updating' | 'saving'): void;
  /** What a changed control or a pressed button sets off is done when this returns (React's updates flushed). */
  now?(act: () => void): void;
  headers?: Record<string, string>;
}

type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

const isControl = (element: Element): element is Control => (element instanceof HTMLSelectElement
  || element instanceof HTMLTextAreaElement
  || (element instanceof HTMLInputElement && !['submit', 'button', 'image', 'reset'].includes(element.type))) && element.name !== '';
const controlsOf = (form: HTMLFormElement): Control[] => [...form.elements].filter(isControl);
const isBox = (control: Control): control is HTMLInputElement =>
  control instanceof HTMLInputElement && (control.type === 'checkbox' || control.type === 'radio');
const isFile = (control: Control): control is HTMLInputElement => control instanceof HTMLInputElement && control.type === 'file';
const isHidden = (control: Control): boolean => control instanceof HTMLInputElement && control.type === 'hidden';

/** What a control holds, as one text. */
function held(control: Control): string {
  if (isBox(control)) return control.checked ? 'on' : '';
  if (isFile(control)) return [...control.files ?? []].map((file) => `${file.name}/${file.size}/${file.lastModified}`).join('|');
  if (control instanceof HTMLSelectElement) return JSON.stringify([...control.selectedOptions].map((option) => option.value));
  return control.value;
}

/** What a control shows, for a person. */
function shown(control: Control): string {
  if (isBox(control)) return control.checked ? '☑' : '☐';
  if (isFile(control)) return [...control.files ?? []].map((file) => file.name).join(', ');
  if (control instanceof HTMLSelectElement) return [...control.selectedOptions].map((option) => option.text.trim()).join(', ');
  return control.value;
}

// Not a part of what a form asks: the choices of a select, what a form says about itself or its last sending, whether a box
// may stay empty (the new look's mark after a label), and a figure worked out from what is typed (data-worked-out: a
// weighing's estimate).
const ASIDE = 'template, script, style, option, textarea, .errorlist, .form-error, .ui-field-mark, [role="alert"], [role="status"], [data-worked-out]';

/** The words in sight of `root`, without the asides. */
function said(root: Element): string {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) => {
    if (!(node instanceof Element)) return NodeFilter.FILTER_ACCEPT;
    return node.matches(ASIDE) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_SKIP;
  });
  let text = '';
  while (walker.nextNode()) text += ` ${walker.currentNode.nodeValue ?? ''}`;
  return text.replace(/\s+/g, ' ').trim();
}

/** The words a control is asked by: its label, a box's group before it. */
function asked(control: Control): string {
  const legend = isBox(control) ? control.closest('fieldset')?.querySelector(':scope > legend') : null;
  const own = control.labels?.[0];
  return [legend ? said(legend) : '', own ? said(own) : control.getAttribute('aria-label') ?? ''].filter(Boolean).join(': ');
}

/** A formset's name taken apart: `lots-3-quantity` is row 3 of `lots-`. */
function placeOf(name: string): { list: string; row: number; field: string } | null {
  const found = /^(.+-)(\d+)-(.+)$/.exec(name);
  return found ? { list: found[1] ?? '', row: Number(found[2]), field: found[3] ?? '' } : null;
}

/** Everything a person sees of a form that a save of it would rest on: its words and what every control holds. */
function sight(form: HTMLFormElement): string {
  return JSON.stringify([said(form), controlsOf(form).filter((control) => !isHidden(control))
    .map((control) => [control.name, isBox(control) ? control.value : '', asked(control), held(control), shown(control)])]);
}

interface Entry { control: Control; name: string; words: string; row: string; sent: string }

/** The form as a draft of it left: what each control held then, and what it was asked by. */
class Sent {
  private readonly entries: Entry[];

  constructor(form: HTMLFormElement) {
    this.entries = controlsOf(form).map((control) => {
      const row = placeOf(control.name) ? control.closest('tr') : null;
      return { control, name: control.name, words: asked(control), row: row ? said(row) : '', sent: held(control) };
    });
  }

  of(control: Element | null): Entry | null {
    return this.entries.find((entry) => entry.control === control) ?? null;
  }

  /** The controls changed since the draft left (a radio button only as the one chosen), and the files chosen before it: no
   * answer carries a file. */
  changed(): Entry[] {
    return this.entries.filter(({ control, sent }) => !isHidden(control) && (isFile(control) ? held(control) !== ''
      : held(control) !== sent && !(isBox(control) && control.type === 'radio' && !control.checked)));
  }

  /** The same box in the form drawn since, or null: of the same name, said by the same words and, in a list, in the row that
   * holds what was sent for this one. A row ticked for removal is left out of an answer, so the rows after it move up. */
  find(entry: Entry, form: HTMLFormElement): Control | null {
    const place = placeOf(entry.name);
    const names = [entry.name];
    if (place) {
      const gone = this.entries.filter(({ control, name, sent }) => {
        const at = placeOf(name);
        return at && at.list === place.list && at.field === 'DELETE' && at.row < place.row && isBox(control) && sent !== '';
      }).length;
      if (gone) names.push(`${place.list}${place.row - gone}-${place.field}`);
    }
    const drawn = controlsOf(form);
    return drawn.find((control) => names.includes(control.name) && control.type === entry.control.type
      && (!isBox(control) || control.value === entry.control.value) && asked(control) === entry.words
      && this.sameRow(entry, control, drawn)) ?? null;
  }

  private sameRow(entry: Entry, control: Control, drawn: Control[]): boolean {
    const from = placeOf(entry.name);
    const to = placeOf(control.name);
    if (!from || !to) return true;
    return this.entries.every((each) => {
      const at = placeOf(each.name);
      if (!at || at.list !== from.list || at.row !== from.row) return true;
      const twin = drawn.find((other) => other.name === `${to.list}${to.row}-${at.field}` && other.type === each.control.type
        && (!isBox(other) || other.value === (each.control as HTMLInputElement).value));
      return !twin || isFile(twin) || held(twin) === each.sent;
    });
  }
}

const buttonsOf = (form: HTMLFormElement): HTMLButtonElement[] =>
  [...form.elements].filter((element): element is HTMLButtonElement => element instanceof HTMLButtonElement);
const sameButton = (one: HTMLButtonElement, other: HTMLButtonElement): boolean => one.type === other.type
  && one.name === other.name && one.value === other.value && one.textContent?.trim() === other.textContent?.trim();
/** What else than a box may have the focus: a button, a link, a scrolling region; the same one by its words and its place. */
const spots = (form: HTMLFormElement, like: HTMLElement): HTMLElement[] => [...form.querySelectorAll<HTMLElement>('a[href], button, summary, [tabindex]')]
  .filter((each) => each.localName === like.localName && each.textContent?.trim() === like.textContent?.trim());

// ---- the person's hand ------------------------------------------------------------------------------------------------
// One press at a time, for the whole page. A press on a submit button (the primary button or a finger, seen at pointerdown,
// before the focus leaves the field and says it changed) or Enter in a field (not while composing) is on its way until its
// own click (a mouse's in the task of its mouseup; a tap's after the touch ends, when the focus moves), or Enter's keyup,
// with fallbacks: a pointer cancelled ends it at once, a pointer released with no click within 300 ms (dragged off the
// button) ends it then, an Enter whose keyup never comes ends it after a second. While it lasts no draft of its form starts;
// a draft held meanwhile is sent if the press sent nothing.
const hand = { form: null as HTMLFormElement | null, sent: false, end: 0, down: false, up: 0, composing: false };
const drafts = new WeakMap<HTMLFormElement, Redraw>();

function endPress(): void {
  window.clearTimeout(hand.end);
  const form = hand.form;
  if (!form) return;
  hand.form = null;
  delete form.dataset.pressing;
  drafts.get(form)?.released(hand.sent);
}

function endPressIn(ms: number): void {
  window.clearTimeout(hand.end);
  hand.end = window.setTimeout(endPress, ms);
}

function beginPress(form: HTMLFormElement): void {
  if (hand.form !== form) endPress();
  window.clearTimeout(hand.end);
  hand.form = form;
  hand.sent = false;
  form.dataset.pressing = '';
}

/** A pointer or a key held down anywhere: what it presses must still be there when it is let go. */
function holding(down: boolean, ms = 0): void {
  window.clearTimeout(hand.up);
  if (down) hand.down = true;
  if (!down || ms) hand.up = window.setTimeout(() => { hand.down = false; }, ms);
}

let watching = false;
function watchHand(): void {
  if (watching) return;
  watching = true;
  const formOf = (target: EventTarget | null, selector: string): HTMLFormElement | null => {
    const found = target instanceof Element ? target.closest<HTMLButtonElement | HTMLInputElement>(selector) : null;
    return found?.form && drafts.has(found.form) ? found.form : null;
  };
  window.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    if (!(event.target instanceof HTMLSelectElement)) holding(true, HELD);      // an open list of choices is asked for in free()
    const form = formOf(event.target, 'button[type="submit"], input[type="submit"]');
    if (form) {
      beginPress(form);
      endPressIn(HELD);
    }
  }, true);
  window.addEventListener('keydown', (event) => {
    if (event.isComposing) return;
    if (event.key === 'Enter' || event.key === ' ') holding(true, 1000);
    if (event.key === 'Escape') for (const each of live) each.forgive();
    if (event.key !== 'Enter') return;
    const form = formOf(event.target, 'input:not([type="checkbox"], [type="radio"])');
    if (!form) return;
    beginPress(form);
    endPressIn(1000);
  }, true);
  window.addEventListener('keyup', (event) => {
    if (event.key === 'Enter' || event.key === ' ') holding(false);
    if (event.key === 'Enter' && hand.form) endPressIn(0);
  }, true);
  window.addEventListener('click', () => {
    holding(false);
    if (hand.form) endPressIn(0);
  }, true);
  window.addEventListener('pointerup', () => {
    holding(false, 300);
    if (hand.form) endPressIn(300);
  }, true);
  window.addEventListener('pointercancel', () => {
    holding(false);
    endPress();
  }, true);
  window.addEventListener('submit', (event) => { if (event.target === hand.form) hand.sent = true; }, true);
  window.addEventListener('compositionstart', () => { hand.composing = true; }, true);
  window.addEventListener('compositionend', () => { hand.composing = false; }, true);
  // a choice made ends the hand on its list: the list may take the end of the press with it
  window.addEventListener('change', () => holding(false), true);
  // a row asked for while the form's draft is out is added to the form that is coming
  window.addEventListener('click', (event) => {
    const button = event.target instanceof Element ? event.target.closest<HTMLButtonElement>('button[data-add-row]') : null;
    if (!button?.form || !drafts.get(button.form)?.holdsRow(button)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
  // back from the browser's history: nothing the page was waiting for is coming any more
  window.addEventListener('pageshow', (event) => { if (event.persisted) for (const each of live) each.reset(); });
}

/** Whether the form can be drawn now: no press, no open list of choices, nothing being composed. */
function free(form: HTMLFormElement): boolean {
  if (hand.down || hand.form || hand.composing) return false;
  const at = document.activeElement;
  if (!(at instanceof HTMLSelectElement) || at.form !== form) return true;
  try {
    return !at.matches(':open');
  } catch {
    return true;      // a browser that cannot tell
  }
}

const pause = (ms: number): Promise<void> => new Promise((done) => { window.setTimeout(done, ms); });

// ---- the redraw ----------------------------------------------------------------------------------------------------------
interface Ask { marker: string; name: string }
interface Press { button: HTMLButtonElement | null; sight: string }

const live = new Set<Redraw>();

/** The redraw of `form`, when it has one. */
export const redrawOf = (form: HTMLFormElement): Redraw | undefined => drafts.get(form);

export class Redraw {
  private turn = 0;                   // the number of the last draft: an earlier one's answer is not drawn
  private out: AbortController | null = null;
  private lost: Ask | null = null;    // the draft that got no answer
  private waiting: Ask | null = null; // fields that changed in this task: they settle first (a choice another one cleared)
  private kept: Ask | null = null;    // a draft held back by a press or a save on its way
  private owed: Press | null = null;  // a press waiting for the draft
  private rows: number[] = [];        // the Add row buttons pressed meanwhile, by their place in the form
  private notes = new Map<string, Note>();
  private passing = false;
  private saving = false;             // a save of the form is out: a draft waits for its end
  private drawing = false;            // the form is being replaced: a browser says "changed" of a box taken away while typed in

  constructor(private form: HTMLFormElement, private readonly host: Host) {
    watchHand();
    for (const each of live) if (!each.form.isConnected && each.out === null) live.delete(each);
    live.add(this);
    this.adopt(form);
  }

  private adopt(form: HTMLFormElement): void {
    drafts.delete(this.form);
    this.form = form;
    drafts.set(form, this);
  }

  /** The form is gone (its island was taken off the page). */
  dispose(): void {
    this.reset();
    drafts.delete(this.form);
    live.delete(this);
  }

  /** Nothing is waited for any more. */
  reset(): void {
    this.turn += 1;
    this.out?.abort();
    this.out = this.lost = this.waiting = this.kept = this.owed = null;
    this.rows = [];
    this.notes.clear();
    this.saving = false;
    this.show();
  }

  /** A field that changes the form has changed. The change settles first: one choice may clear others, and the draft names the
   * field the person changed (`trusted`: the event is the browser's, not one the page sent). */
  changed(marker: string, name: string, trusted = true): void {
    if (this.drawing) return;
    const first = this.waiting === null;
    if (first || trusted) this.waiting = { marker, name };
    if (first) {
      window.setTimeout(() => {
        const ask = this.waiting;
        this.waiting = null;
        if (ask) this.ask(ask);
      });
    }
  }

  /** The press of this form is over; `sent`: it was a sending. */
  released(sent: boolean): void {
    if (sent || !this.kept) return;
    const ask = this.kept;
    this.keep(null);
    this.ask(ask);
  }

  /** The form is out to be saved. */
  sent(): void {
    this.saving = true;
    this.show();
  }

  /** The save came to nothing: `note` says why, until the next press, and the draft it held back is asked for now. */
  unsent(note?: Note): void {
    this.saving = false;
    if (note) this.notes.set(note.key, note);
    this.show();
    if (note) this.reveal();
    this.released(false);
  }

  /** What answers a press is brought into sight: on a phone it may stand below the button, under the bottom bar. */
  private reveal(): void {
    window.requestAnimationFrame(() => { this.form.querySelector('[data-form-notes]')?.scrollIntoView({ block: 'nearest' }); });
  }

  /** Esc: a press that waits for a draft is taken back. */
  forgive(): void {
    if (!this.owed) return;
    this.owed = null;
    this.show();
  }

  private keep(ask: Ask | null): void {
    this.kept = ask;
    if (ask) this.form.dataset.held = ask.name;
    else delete this.form.dataset.held;
  }

  /** Whether a sending of the form waits: then the caller sends nothing, and this carries it out when the form is drawn. A
   * button that asks for a draft itself (Add factor) is one. */
  holds(submitter: HTMLElement | null): boolean {
    if (this.passing) return false;
    const button = submitter instanceof HTMLButtonElement ? submitter : null;
    if (button?.name === DRAFT) {
      if (hand.form === this.form) endPress();
      this.keep(null);
      this.ask({ marker: DRAFT, name: button.value });
      return true;
    }
    const pressed = hand.form === this.form;
    if (!this.out && !this.lost && !(this.waiting && !pressed)) {
      this.notes.clear();
      this.show();
      return false;
    }
    this.owed = { button, sight: sight(this.form) };
    const next = this.kept ?? this.lost;
    this.keep(null);
    hand.sent = pressed;             // this press is dealt with here
    if (next) void this.send(next);  // the later change, or the draft that never came, before the save
    else this.show();
    return true;
  }

  /** A row asked for while a draft is out: true when it waits. */
  holdsRow(button: HTMLElement): boolean {
    if (!this.out) return false;
    this.rows.push([...this.form.querySelectorAll('[data-add-row]')].indexOf(button));
    return true;
  }

  private ask(ask: Ask): void {
    if (hand.form === this.form || this.saving) this.keep(ask);
    else void this.send(ask);
  }

  private async send(ask: Ask): Promise<void> {
    const turn = ++this.turn;
    const sent = new Sent(this.form);
    const body = new FormData(this.form);
    for (const [name, value] of [...body]) if (value instanceof File) body.delete(name);   // nothing is saved: no file is needed
    body.set(ask.marker, ask.name);
    this.out?.abort();
    const stop = this.out = new AbortController();
    this.lost = null;
    for (const key of ['undrawn', 'changed', 'signedout', 'notsaved', 'refused', 'forbidden']) this.notes.delete(key);
    this.show();
    const ended = await send(this.form, body, { headers: this.host.headers ?? {}, signal: stop.signal, wait: WAIT });
    while (turn === this.turn && !free(this.form)) await pause(20);
    if (turn !== this.turn) return;
    this.out = null;
    if (!this.form.isConnected) {     // the dialog was closed
      this.dispose();
      return;
    }
    if (ended.how === 'page') this.drawn(ended.answer, sent, ask);
    else this.missed(ask, ended);
  }

  /** No answer, or one that is not the form (signed out): the form stays as typed and shows what belongs to the earlier
   * choice, so nothing is saved until it is drawn. */
  private missed(ask: Ask, ended: Ended): void {
    const pressed = this.owed !== null;
    this.lost = ask;
    this.owed = null;
    this.rows = [];
    const again = (): void => { void this.send(ask); };
    if (ended.how === 'refused') this.notes.set(ended.note.key, { ...ended.note, again });
    // a save that just got no answer has said so already, and the next press asks for the draft first
    else if (!['resend', 'unsaved', 'offline'].some((key) => this.notes.has(key))) this.notes.set('undrawn', { key: 'undrawn', again });
    this.show();
    if (pressed) this.reveal();
  }

  private drawn(answer: Answer, sent: Sent, ask: Ask): void {
    const changes = sent.changed();
    const at = document.activeElement;
    const inside = at instanceof HTMLElement && this.form.contains(at) ? at : null;
    const place = sent.of(inside);
    const nth = inside && !place ? spots(this.form, inside).indexOf(inside) : -1;
    const scrolled = [...this.form.querySelectorAll('.table-wrap, .ui-table-wrap')].map((each) => each.scrollLeft);
    const caret = place ? caretOf(place.control) : null;
    const links = heldLinks(this.form);
    this.drawing = true;
    let form: HTMLFormElement | null = null;
    try {
      form = this.host.draw(answer);
    } finally {
      this.drawing = false;
    }
    if (!form) {
      if (this.form.isConnected) this.missed(ask, { how: 'lost', offline: false });
      else this.reset();
      return;
    }
    this.adopt(form);
    links(form);
    // every box is found before any is filled: a row is known by what was sent for it
    const drawn = form;
    const found = changes.map((entry) => ({ entry, box: sent.find(entry, drawn) }));
    let focus = place && sent.find(place, form);
    const lost = found.filter(({ entry, box }) => !box || !this.put(entry.control, box)).map(({ entry }) => entry);
    [...form.querySelectorAll('.table-wrap, .ui-table-wrap')].forEach((each, index) => { each.scrollLeft = scrolled[index] ?? 0; });
    if (place && !focus?.isConnected) {
      // the box drawn again because the choice it follows was put back, or the field that asked, said by other words now
      focus = controlsOf(form).find((control) => control.name === place.name && !isHidden(control)
        && (focus !== null || control.name === ask.name)) ?? null;
    }
    if (focus) {
      focus.focus({ preventScroll: true });
      if (caret) putCaret(focus, caret);
      if (changes.some((entry) => entry === place)) changeWhenLeft(focus);
    } else if (inside) {
      // never another box: the next digits would go into it
      (nth < 0 ? undefined : spots(form, inside)[nth])?.focus({ preventScroll: true });
    }
    const rows = this.rows.splice(0);
    for (const row of rows) {
      const add = form.querySelectorAll<HTMLButtonElement>('[data-add-row]')[row];
      if (add && !add.disabled) this.now(() => add.click());
    }
    if (lost.length) {
      const lines = lost.map(({ control, words, row }) => `${[row, words].filter(Boolean).join(' · ')}: ${shown(control)}`);
      this.notes.set('unkept', { key: 'unkept', lines: [...this.notes.get('unkept')?.lines ?? [], ...lines] });
    }
    const press = this.owed;
    this.owed = null;
    const passed = press === null || (lost.length === 0 && sight(form) === press.sight && this.pass(press.button));
    if (!passed) this.notes.set('changed', { key: 'changed' });
    this.show();
    if (!passed) this.reveal();
    if (place && !focus) form.querySelector<HTMLElement>('[data-form-notes]')?.focus();     // the box is gone: what is said of it
  }

  /** What was typed, chosen or ticked, put into its box. False when the box does not take it (a choice no longer offered). */
  private put(from: Control, to: Control): boolean {
    // a select drawn again meanwhile, because the choice it follows was put back just now
    const box = to.isConnected ? to : controlsOf(this.form).find((control) => control.name === to.name && control.type === to.type);
    if (!box) return false;
    if (isBox(box)) {
      if (box.checked !== (from as HTMLInputElement).checked) this.now(() => box.click());
      return box.checked === (from as HTMLInputElement).checked;
    }
    if (isFile(box)) {
      box.files = (from as HTMLInputElement).files;
      return true;
    }
    if (box instanceof HTMLSelectElement) {
      const chosen = [...(from as HTMLSelectElement).selectedOptions].map((option) => option.value);
      const offered = [...box.options].filter((option) => !option.disabled);
      if (!chosen.every((value) => offered.some((option) => option.value === value))) return false;
      for (const option of box.options) option.selected = chosen.includes(option.value);
      this.now(() => { box.dispatchEvent(new Event('change', { bubbles: true })); });
      return true;
    }
    box.value = from.value;
    return true;
  }

  private now(act: () => void): void {
    if (this.host.now) this.host.now(act);
    else act();
  }

  /** The press that waited, carried out on the form as drawn; false when its button is not there or is switched off. */
  private pass(button: HTMLButtonElement | null): boolean {
    const twin = button ? buttonsOf(this.form).find((each) => sameButton(each, button) && !each.disabled) : null;
    if (button && !twin) return false;
    this.passing = true;
    try {
      this.form.requestSubmit(twin ?? null);
    } finally {
      this.passing = false;
    }
    return true;
  }

  private show(): void {
    if (this.out) this.form.dataset.drafting = '';
    else delete this.form.dataset.drafting;
    for (const button of buttonsOf(this.form)) {
      const waits = this.owed !== null && (this.owed.button ? sameButton(button, this.owed.button) : button.type === 'submit');
      if (waits) {
        button.setAttribute('aria-busy', 'true');
        button.dataset.owed = '';
      } else if (button.dataset.owed !== undefined) {
        button.removeAttribute('aria-busy');
        delete button.dataset.owed;
      }
    }
    this.host.tell([...this.notes.values()], this.saving ? 'saving' : this.out ? 'updating' : '');
  }
}

interface Caret { start: number | null; end: number | null; direction: 'forward' | 'backward' | 'none' | null }

function caretOf(control: Control): Caret | null {
  if (control instanceof HTMLSelectElement || isBox(control)) return null;
  return { start: control.selectionStart, end: control.selectionEnd, direction: control.selectionDirection };
}

function putCaret(control: Control, caret: Caret): void {
  if (control instanceof HTMLSelectElement || isBox(control) || caret.start === null) return;
  control.setSelectionRange(caret.start, caret.end, caret.direction ?? undefined);
}

/** Text put into a box by the page is no change of the person's for the browser: when they leave the box, it is said for
 * them (a date is tidied then, a field that changes the form asks for it). */
function changeWhenLeft(control: Control): void {
  let changed = false;
  control.addEventListener('change', () => { changed = true; }, { once: true });
  control.addEventListener('blur', () => {
    if (!changed) control.dispatchEvent(new Event('change', { bubbles: true }));
  }, { once: true });
}
