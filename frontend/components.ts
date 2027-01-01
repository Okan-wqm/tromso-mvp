// Shared page behaviour, driven by data attributes so every tab uses the same parts:
//   data-modal            a link that opens its page in the dialog (core.crud.render_page); in the new look
//                         (data-ui="next") a plain link: its page opens as a page, drawn by the new look's dialog
//                         island where it has one (core/dialogs.py), never in the classic dialog
//   data-modal-close      closes the dialog (a plain link when the page is not in a dialog)
//   data-tabs/-tab/-panel inner tabs; without this script every panel simply shows
//   data-uppercase        upper-cases a text input while typing
//   data-autosubmit       a filter select that applies on change
//   data-depends-on       a select whose options, or a list whose rows, belong to another field's value (data-group)
//   data-refresh          a field that changes the form itself: the server renders the form again with what was entered,
//                         and what is typed or pressed meanwhile is kept (redraw.ts)
//   data-links            a list of links (core.links.LinkList): one ticked box is marked as the primary one
//   data-omit-empty       a GET form that leaves its empty fields out of the address it builds (the database viewer's filters)
//   data-formset          a list of rows with "add row" and, for [data-primary], one ticked box
//   data-requires="<id>"  a check box that needs another one (e.g. Edit needs Read in the role matrix)
//   data-date-input       a date (day) or a date and time (moment) box: what is typed is put dd.mm.yyyy [HH:MM]
//                         (date-input.ts)
//   data-print            a button, hidden without this script, that prints the page (the browser's Print does
//                         the same without it)
//   data-field-note       a field whose long note is a tooltip (field-note.ts)
// The code has no UI text of its own: the templates render every text into a data attribute (e.g. the
// dialog's data-forbidden), translated by the server, and `label()` reads it.
// Everything is set up on the page and again on whatever the dialog loads.
import { initDateInputs } from './date-input.js';
import { initFieldNotes } from './field-note.js';
import { required, SAID } from './dom.js';
import { Redraw, redrawOf } from './redraw.js';
import { type Answer, filesOf, go, type Note, noteOf, putFiles, send, showMessages, shut, TYPED, word } from './save.js';
import { initSignKeys } from './sign-key.js';

// ---- inner tabs ----------------------------------------------------------------------------
function initTabs(root: ParentNode & Element | Document): void {
  const tablist = root.querySelector<HTMLElement>('[data-tabs]');
  if (!tablist) return;
  const tabs = [...tablist.querySelectorAll<HTMLButtonElement>('[data-tab]')];
  const panels = [...root.querySelectorAll<HTMLElement>('[data-panel]')];
  if (tabs.length === 0) return;

  const select = (key: string, focus = false): void => {
    for (const tab of tabs) {
      const on = tab.dataset.tab === key;
      tab.setAttribute('aria-selected', String(on));
      tab.tabIndex = on ? 0 : -1;
      if (on && focus) tab.focus();
    }
    for (const panel of panels) panel.hidden = panel.dataset.panel !== key;
  };

  tablist.hidden = false;
  (root instanceof Document ? root.body : root).classList.add('js-tabs');
  tabs.forEach((tab, i) => {
    tab.addEventListener('click', () => select(tab.dataset.tab ?? ''));
    tab.addEventListener('keydown', (event) => {
      const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
      if (step) select(tabs[(i + step + tabs.length) % tabs.length].dataset.tab ?? '', true);
    });
  });
  const firstError = panels.find((panel) => panel.hasAttribute('data-has-errors'));
  select(tablist.dataset.open || firstError?.dataset.panel || tabs[0].dataset.tab || '');
}

// A link to a field in a hidden panel (a form's list of wrong values) opens that panel first, by pressing its
// tab. One handler for the page and every dialog it opens; without tabs every panel shows and the link works
// as it is.
function initTabLinks(): void {
  document.addEventListener('click', (event) => {
    const link = event.target instanceof Element ? event.target.closest('a[href^="#"]') : null;
    if (!(link instanceof HTMLAnchorElement) || link.hash.length < 2) return;
    const target = document.getElementById(decodeURIComponent(link.hash.slice(1)));
    const panel = target?.closest<HTMLElement>('[data-panel]');
    // The tab of the tab list that holds the panel (the page's and a dialog's lists are two).
    const tablist = panel
      ? [...document.querySelectorAll<HTMLElement>('[data-tabs]')].find((list) => list.parentElement?.contains(panel))
      : undefined;
    const tab = tablist?.querySelector<HTMLButtonElement>(`[data-tab="${CSS.escape(panel?.dataset.panel ?? '')}"]`);
    if (!target || !tab) return;
    event.preventDefault();
    tab.click();
    target.focus();
  });
}

// ---- upper-case inputs ---------------------------------------------------------------------
function initUppercase(root: ParentNode): void {
  root.querySelectorAll<HTMLInputElement>('[data-uppercase]').forEach((input) => {
    input.addEventListener('input', () => {
      const { selectionStart, selectionEnd } = input;
      input.value = input.value.toUpperCase();
      input.setSelectionRange(selectionStart, selectionEnd);
    });
  });
}

// ---- row lists (Django formsets) -----------------------------------------------------------
function initFormsets(root: ParentNode): void {
  root.querySelectorAll<HTMLFormElement>('[data-formset]').forEach((formset) => {
    const rows = required<HTMLElement>(formset, '[data-rows]');
    const template = required<HTMLTemplateElement>(formset, '[data-row-template]');
    const total = required<HTMLInputElement>(formset, 'input[name$="-TOTAL_FORMS"]');
    const empty = formset.querySelector<HTMLElement>('[data-empty]');

    const wire = (row: Element): void => {
      const remove = row.querySelector<HTMLInputElement>('input[name$="-DELETE"]');
      if (!remove) return;
      const sync = (): void => { row.classList.toggle('is-removed', remove.checked); };
      remove.addEventListener('change', sync);
      sync();
    };
    rows.querySelectorAll('[data-row]').forEach(wire);

    // Only one primary row: ticking one clears the others.
    formset.addEventListener('change', (event) => {
      const box = event.target;
      if (!(box instanceof HTMLInputElement) || !box.matches('[data-primary]') || !box.checked) return;
      formset.querySelectorAll<HTMLInputElement>('[data-primary]').forEach((other) => {
        if (other !== box) other.checked = false;
      });
    });

    required<HTMLButtonElement>(formset, '[data-add-row]').addEventListener('click', () => {
      const index = Number(total.value);
      rows.insertAdjacentHTML('beforeend', template.innerHTML.replace(/__prefix__/g, String(index)));
      total.value = String(index + 1);
      if (empty) empty.hidden = true;
      const row = rows.lastElementChild;
      if (!row) return;
      wire(row);
      // what the page's own fields were given when it opened (`init`): a row added later has the same fields (UI-C7)
      initDateInputs(row);
      initUppercase(row);
      initDependents(row);
      initRefresh(row);
      initFieldNotes(row);
      initSignKeys(row);
      row.querySelector<HTMLElement>('input:not([type="hidden"])')?.focus();
    });
  });
}

// ---- check boxes that need another one ----------------------------------------------------
// Ticking a [data-requires] box ticks the box it names; unticking that box unticks it again.
// The server applies the same rule, so this only keeps the form honest while editing.
function initRequires(root: ParentNode): void {
  root.querySelectorAll<HTMLInputElement>('input[data-requires]').forEach((box) => {
    const needed = required<HTMLInputElement>(root, `#${CSS.escape(box.dataset.requires ?? '')}`);
    box.addEventListener('change', () => { if (box.checked) needed.checked = true; });
    needed.addEventListener('change', () => { if (!needed.checked) box.checked = false; });
  });
}

// ---- filters that apply as soon as they change ----------------------------------------------
function initAutosubmit(root: ParentNode): void {
  root.querySelectorAll<HTMLSelectElement>('select[data-autosubmit]').forEach((select) => {
    select.addEventListener('change', () => select.form?.requestSubmit());
  });
}

// ---- choices that belong to another field's value --------------------------------------------
// A production department belongs to a site: after the site is chosen only its departments are
// offered, and a choice that no longer fits is cleared. The options of a select, or the rows of a list
// of check boxes, carry data-group: the value, or the space-separated values, of the other field they
// belong to; a choice that belongs to none (a production department without a site) carries the value
// the source offers for "none" (core.widgets.NONE), so it is chosen like any other. Clearing a choice is
// a change of the select too: a select that depends on it fits itself in turn (site → location → batch).
// An option group left with nothing to offer goes too. The server checks the same rule; this only guides.
function initDependents(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('[data-depends-on]').forEach((dependent) => {
    const source = dependent.closest('form')?.elements.namedItem(dependent.dataset.dependsOn ?? '');
    if (!(source instanceof HTMLSelectElement || source instanceof HTMLInputElement)) return;
    const fits = (item: HTMLElement): boolean =>
      source.value !== '' && (item.dataset.group ?? '').split(' ').includes(source.value);

    const fitSelect = (select: HTMLSelectElement): void => {
      for (const option of select.options) {
        const shown = option.value === '' || fits(option);
        option.hidden = !shown;
        option.disabled = !shown;
      }
      select.querySelectorAll<HTMLOptGroupElement>('optgroup').forEach((group) => {
        group.hidden = ![...group.querySelectorAll<HTMLOptionElement>('option')].some((option) => !option.hidden);
      });
      if (select.selectedOptions[0]?.disabled) {
        select.value = '';
        select.dispatchEvent(new Event('change', { bubbles: true }));
      }
    };
    const fitRows = (): void => {
      const rows = [...dependent.querySelectorAll<HTMLElement>('[data-group]')];
      for (const row of rows) {
        // The value set, not read back: `hidden` reads as boolean | "until-found" in the DOM types (TypeScript 7).
        const hidden = !fits(row);
        row.hidden = hidden;
        row.querySelectorAll<HTMLInputElement | HTMLSelectElement>('input, select').forEach((input) => {
          input.disabled = hidden;
          if (hidden && input instanceof HTMLInputElement) input.checked = false;
        });
      }
      const none = dependent.querySelector<HTMLElement>('[data-none]');
      if (none) none.hidden = rows.some((row) => !row.hidden);
    };
    const fit = (): void => {
      if (dependent instanceof HTMLSelectElement) fitSelect(dependent);
      else fitRows();
    };
    source.addEventListener('change', fit);
    fit();
  });
}

// ---- fields that change the form itself ----------------------------------------------------------
// data-refresh="<marker>": the field decides which other fields the form has (an equipment type, its
// specifications). After a change the form is posted with the marker, and the server renders it again
// with everything entered so far, saving nothing. The answer is drawn in the form's place, in the dialog
// or on the page, and what the person typed or pressed meanwhile is kept (redraw.ts: one rule for both looks).
// The values go in the request body, never in the address. The marker's value is the field's name.

/** The list of tabs that belongs to a form: it stands right before it (crud/form.html). */
const tabsOf = (form: HTMLFormElement): HTMLElement | null =>
  (form.previousElementSibling instanceof HTMLElement && form.previousElementSibling.matches('[data-tabs]') ? form.previousElementSibling : null);

/** Puts the same form of the server's `page` in `form`'s place (and its tabs), the rest of the page as it was: another form
 * beside it keeps what was typed in it. The tab in sight stays (`stay`), or the server says which one opens (the one with
 * what it refused). Null when the page has no such form. */
function swapForm(form: HTMLFormElement, page: Document, stay = true): HTMLFormElement | null {
  const same = (root: ParentNode): HTMLFormElement[] =>
    [...root.querySelectorAll('form')].filter((each) => each.getAttribute('action') === form.getAttribute('action'));
  const root = form.closest<HTMLElement>('[data-modal-content]') ?? document;
  const drawn = same(page)[same(root).indexOf(form)];
  if (!drawn) return null;
  const oldTabs = tabsOf(form);
  const newTabs = tabsOf(drawn);
  const next = document.importNode(drawn, true);
  const holder = document.createElement('div');
  holder.append(next);
  init(holder);
  form.replaceWith(next);
  if (form.dataset.typed !== undefined) next.dataset.typed = '';
  if (oldTabs || newTabs) {
    const open = oldTabs?.querySelector<HTMLElement>('[aria-selected="true"]')?.dataset.tab;
    oldTabs?.remove();
    if (newTabs) {
      const tabs = document.importNode(newTabs, true);
      if (stay && open && tabs.querySelector(`[data-tab="${CSS.escape(open)}"]`)) tabs.dataset.open = open;
      next.before(tabs);
      initTabs(root);
    }
  }
  return next;
}

/** What a form says about itself, above its buttons, and what it waits for, among them. */
function tellNotes(form: HTMLFormElement, notes: Note[], waits: string): void {
  let place = form.querySelector<HTMLElement>('[data-form-notes]');
  const actions = [...form.querySelectorAll<HTMLElement>('.form-actions')].at(-1);
  if (!place) {
    if (!notes.length && !waits) return;
    place = document.createElement('div');
    place.className = 'form-notes';
    place.dataset.formNotes = '';
    place.tabIndex = -1;
    if (actions) actions.before(place);
    else form.append(place);
  }
  place.replaceChildren(...notes.map(drawNote));
  let status = form.querySelector<HTMLElement>('[data-form-status]');
  if (!status) {
    status = document.createElement('p');
    status.className = 'form-status';
    status.dataset.formStatus = '';
    status.setAttribute('role', 'status');
    (actions ?? form).append(status);
  }
  status.textContent = waits ? word(waits) : '';
}

function drawNote({ key, text, lines, link, again }: Note): HTMLElement {
  const said = document.createElement('div');
  said.className = 'form-error';
  said.setAttribute('role', 'alert');
  said.append(Object.assign(document.createElement('p'), { textContent: text ?? word(key) }));
  if (lines?.length) {
    const list = document.createElement('ul');
    list.append(...lines.map((line) => Object.assign(document.createElement('li'), { textContent: line })));
    said.append(list);
  }
  if (link) {
    said.append(Object.assign(document.createElement('a'), { className: 'button button-ghost', href: link.href, target: '_blank', rel: 'noopener',
      textContent: word(link.key) }));
  }
  if (again) {
    const button = Object.assign(document.createElement('button'), { type: 'button', className: 'button button-ghost', textContent: word('retry') });
    button.addEventListener('click', again);
    said.append(button);
  }
  return said;
}

/** What a form asks and says between a press and its answer (redraw.ts); the dialog's own when the dialog holds the form. */
function redrawFor(form: HTMLFormElement): Redraw {
  const known = redrawOf(form);
  if (known) return known;
  if (modal?.holds(form)) return modal.redraw(form);
  let shown = form;
  return new Redraw(form, {
    draw: ({ text }) => {
      const next = swapForm(shown, new DOMParser().parseFromString(text, 'text/html'));
      if (next) shown = next;
      return next;
    },
    tell: (notes, waits) => { tellNotes(shown, notes, waits); },
  });
}

/** Sends a page's own form to be saved and stays until it is answered (save.ts): then the page the server names is opened,
 * the form is drawn with what the server refused, or it says why it is not known to be saved. */
async function savePage(form: HTMLFormElement, button: HTMLElement | null): Promise<void> {
  if (form.dataset.saving !== undefined) return;
  const redraw = redrawFor(form);
  const body = new FormData(form, button);
  const open = shut(form, button);
  redraw.sent();
  const ended = await send(form, body);
  if (ended.how === 'go') {
    go(ended.url, form, () => {       // the form stays closed until its page is gone
      open();
      redraw.unsent();
    });
    return;
  }
  open();
  if (ended.how === 'page') {
    const page = new DOMParser().parseFromString(ended.answer.text, 'text/html');
    const files = filesOf(form);
    const next = swapForm(form, page, false);
    if (next) {
      redraw.dispose();
      putFiles(files, next);
      initRedraws(document);
      showMessages(page);
      focusWrong(next);
      return;
    }
  }
  redraw.unsent(noteOf(ended, form));
}

/** The first field the server says is wrong has the focus, else what it says of the whole form is brought into view. */
function focusWrong(form: HTMLFormElement): void {
  const field = form.querySelector<HTMLElement>('.has-error :is(input:not([type="hidden"]), select, textarea), [aria-invalid="true"]');
  if (field) field.focus();
  else (form.querySelector('.form-error, .errorlist') ?? document.querySelector(`${SAID}:not([hidden])`) ?? form).scrollIntoView({ block: 'center' });
}

function initRefresh(root: ParentNode): void {
  root.querySelectorAll<HTMLInputElement | HTMLSelectElement>('[data-refresh]').forEach((field) => {
    field.addEventListener('change', (event) => {
      const marker = field.dataset.refresh;
      if (field.form?.isConnected && marker) redrawFor(field.form).changed(marker, field.name, event.isTrusted);
    });
  });
}

/** The forms that redraw themselves, known from the start: a press that ends the typing is seen before the change it makes. */
function initRedraws(root: ParentNode): void {
  root.querySelectorAll('form').forEach((form) => { if (form.querySelector('[data-refresh]')) redrawFor(form); });
}

/** The press of a page's own form (the dialog's is the dialog's, Modal): held while its draft is out (a button that asks for a
 * draft itself, Add factor, is one), else sent by the page (`savePage`). The island's forms do the same for themselves
 * (islands/ui/Field.tsx); the frame's (theme, language, sign out) save nothing that was typed and are left to the browser. */
function initPresses(): void {
  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || event.defaultPrevented || modal?.holds(form) || form.closest('[data-island]')) return;
    // the frame's texts (app_base.html): a page without them, the sign-in's, is left to the browser too
    if (form.getAttribute('method')?.toLowerCase() !== 'post' || !form.closest('main') || !document.querySelector('#modal')) return;
    event.preventDefault();
    const button = event.submitter;
    if (!redrawFor(form).holds(button)) void savePage(form, button);
  });
}

/** Leaving a page with something entered in one of its forms that is not saved is asked first, by the browser (UI-C2: on a
 * phone the menu stands right under Save). Not on the form's own way out (Cancel), and not for a filter's form (GET). */
function initLeaving(): void {
  const ask = (event: BeforeUnloadEvent): void => { if (document.querySelector(TYPED)) event.preventDefault(); };
  for (const kind of ['input', 'change']) {
    document.addEventListener(kind, (event) => {
      const form = event.target instanceof Element ? event.target.closest('form') : null;
      if (!event.isTrusted || !form?.closest('main') || form.getAttribute('method')?.toLowerCase() !== 'post') return;
      form.dataset.typed = '';
      window.addEventListener('beforeunload', ask);     // only now: a page with it is not kept for Back by every browser
    });
  }
  document.addEventListener('click', (event) => {
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    const form = link?.closest('.form-actions, .ui-form-actions') ? link.closest('form') : null;
    if (form) delete form.dataset.typed;
  });
}

// ---- link lists (core.links.LinkList) ----------------------------------------------------------
// One radio button marks the primary link among the ticked boxes: the first box ticked gets it, and
// unticking the marked one passes it on; marking an unticked row ticks its box. The server applies the
// same rule; this only keeps the form honest while editing.
function initLinkLists(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('[data-links]').forEach((list) => {
    const rows = [...list.querySelectorAll<HTMLElement>('[data-link]')];
    const box = (row: HTMLElement): HTMLInputElement | null => row.querySelector('input[type="checkbox"]');
    const mark = (row: HTMLElement): HTMLInputElement | null => row.querySelector('input[type="radio"]');
    list.addEventListener('change', (event) => {
      const input = event.target;
      if (!(input instanceof HTMLInputElement)) return;
      const row = input.closest<HTMLElement>('[data-link]');
      if (!row) return;
      if (input.type === 'radio' && input.checked) {
        const ticked = box(row);
        if (ticked) ticked.checked = true;
      }
      for (const other of rows) {
        const radio = mark(other);
        if (radio && !box(other)?.checked) radio.checked = false;
      }
      const ticked = rows.filter((other) => box(other)?.checked);
      if (!ticked.some((other) => mark(other)?.checked)) {
        const first = ticked[0] ? mark(ticked[0]) : null;
        if (first) first.checked = true;
      }
    });
  });
}

// ---- printing ------------------------------------------------------------------------------------------
function initPrint(root: ParentNode): void {
  root.querySelectorAll<HTMLButtonElement>('button[data-print]').forEach((button) => {
    button.hidden = false;
    button.addEventListener('click', () => window.print());
  });
}

// ---- GET forms with many optional fields -----------------------------------------------------------
function initOmitEmpty(root: ParentNode): void {
  root.querySelectorAll<HTMLFormElement>('form[data-omit-empty]').forEach((form) => {
    form.addEventListener('formdata', (event) => {
      for (const [name, value] of [...event.formData]) {
        if (value === '') event.formData.delete(name);
      }
    });
  });
}

function init(root: Element | Document): void {
  initDateInputs(root);   // first: a date is put dd.mm.yyyy before an autosubmit reads it
  initTabs(root);
  initUppercase(root);
  initFormsets(root);
  initRequires(root);
  initAutosubmit(root);
  initDependents(root);
  initRefresh(root);   // after initDependents: a choice that no longer fits is cleared before the form is sent
  initLinkLists(root);
  initOmitEmpty(root);
  initPrint(root);
  initFieldNotes(root);
  initSignKeys(root);
}

// ---- dialog --------------------------------------------------------------------------------
class Modal {
  private readonly content: HTMLElement;
  private changed = false;   // something was saved while open: reload the page on close
  private saving = false;    // a form is sent to be saved and not answered
  private asked = 0;         // the number of the last request: an earlier one's answer is not drawn
  private typed = false;     // the person entered something that is not saved
  private at: HTMLElement | null = null;     // the field the person was last in

  constructor(private readonly dialog: HTMLDialogElement) {
    this.content = required<HTMLElement>(dialog, '[data-modal-content]');

    document.addEventListener('click', (event) => {
      const target = event.target as Element;
      const opener = target.closest<HTMLAnchorElement>('a[data-modal]');
      if (opener && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
        event.preventDefault();
        if (!this.saving) void this.load(opener.href);   // the answer to a save is shown first
        return;
      }
      if (target.closest('[data-modal-close]') && this.dialog.contains(target)) {
        event.preventDefault();
        this.leave();
      }
    });
    for (const kind of ['input', 'change']) {
      this.content.addEventListener(kind, (event) => { if (event.isTrusted) this.typed = true; });
    }
    this.content.addEventListener('focusin', ({ target }) => {
      if (target instanceof HTMLElement && target.matches('input, select, textarea')) this.at = target;
    });
    this.content.addEventListener('submit', (event) => {
      const form = event.target as HTMLFormElement;
      if (form.getAttribute('method')?.toLowerCase() !== 'post') return;     // the attribute: a field may be named "method"
      event.preventDefault();
      if (!this.redraw(form).holds(event.submitter)) void this.save(form, event.submitter);
    });
    dialog.addEventListener('click', (event) => {
      // A click on the backdrop. The dialog says closedby="any" (app_base.html), which closes it so (after `cancel`) where
      // the browser has it; this listener is the fallback for the browsers of the floor that do not.
      if (event.target === dialog && !('closedBy' in dialog)) this.leave();
    });
    // Esc, a phone's Back, a click on the backdrop
    dialog.addEventListener('cancel', (event) => {
      if (event.target !== dialog || !this.typed) return;
      event.preventDefault();
      this.leave();
    });
    dialog.addEventListener('close', () => {
      this.content.replaceChildren();     // a draft on its way finds no form to draw any more
      this.typed = false;
      if (this.changed) window.location.reload();
      this.changed = false;
    });
  }

  /** Closes the dialog; when something was entered that is not saved, it is asked first (UI-6). Asked already, Esc goes on
   * with the form. */
  private leave(): void {
    const asking = this.content.querySelector<HTMLElement>('.modal-ask');
    if (asking) {
      asking.dispatchEvent(new CustomEvent('stay'));
      return;
    }
    if (!this.typed) {
      this.dialog.close();
      return;
    }
    const ask = document.createElement('div');
    ask.className = 'modal-ask form-error';
    ask.setAttribute('role', 'alertdialog');
    ask.setAttribute('aria-label', word('leave'));
    const button = (key: string, act: () => void): HTMLButtonElement => {
      const made = Object.assign(document.createElement('button'), { type: 'button', className: 'button button-ghost', textContent: word(key) });
      made.addEventListener('click', act);
      return made;
    };
    const stay = (): void => {
      ask.remove();
      if (this.at?.isConnected) this.at.focus({ preventScroll: true });
    };
    ask.addEventListener('stay', stay);
    const goOn = button('stay', stay);
    ask.append(Object.assign(document.createElement('p'), { textContent: word('leave') }), goOn, button('discard', () => this.dialog.close()));
    const head = this.content.querySelector('.modal-head');
    if (head) head.after(ask);
    else this.content.prepend(ask);
    goOn.focus();
  }

  /** The redraw of a form of the dialog (redraw.ts): its drafts, what is said above its buttons, the presses that wait. */
  redraw(form: HTMLFormElement): Redraw {
    const known = redrawOf(form);
    if (known) return known;
    let shown = form;
    return new Redraw(form, {
      headers: { 'X-Modal': '1' },
      draw: ({ text }) => {
        const next = swapForm(shown, new DOMParser().parseFromString(text, 'text/html'));
        if (next) shown = next;
        return next;
      },
      tell: (notes, waits) => { tellNotes(shown, notes, waits); },
    });
  }

  // Sends the dialog's form to be saved, once: while it is out its fields are closed, so what is shown is what is saved.
  // When it comes to nothing the form stays as typed and says why (save.ts).
  private async save(form: HTMLFormElement, button: HTMLElement | null): Promise<void> {
    if (this.saving) return;
    this.saving = true;
    const asked = ++this.asked;
    const redraw = this.redraw(form);
    const body = new FormData(form, button);
    const open = shut(form, button);
    redraw.sent();
    const ended = await send(form, body, { headers: { 'X-Modal': '1' } });
    const to = ended.how === 'go' ? ended.url : ended.how === 'page' ? ended.answer.response.headers.get('X-Modal-Redirect') : null;
    if (to !== null) {
      this.typed = false;
      go(to, form, () => {       // the form stays closed until its page is gone
        this.saving = false;
        this.dialog.close();
      });
      return;
    }
    this.saving = false;
    open();
    if (ended.how === 'page') {
      if (asked === this.asked) this.draw(ended.answer, filesOf(form));
      return;
    }
    const note = noteOf(ended, form);
    if (form.isConnected) redraw.unsent(note);
    else this.say(note);       // the dialog was closed meanwhile
  }

  // Asks for a dialog and draws it. When the server could not be reached or could not answer, the dialog says so; the answer to
  // a request that is no longer the last is dropped.
  async load(url: string): Promise<void> {
    const asked = ++this.asked;
    let answer: Answer | null = null;
    try {
      const response = await fetch(url, { credentials: 'same-origin', headers: { 'X-Modal': '1' } });
      answer = { response, text: await response.text() };
    } catch {
      answer = null;   // no connection
    }
    if (asked !== this.asked) return;
    if (!answer || answer.response.status >= 500) this.say({ key: 'unanswered' });
    else if (answer.response.redirected && new URL(answer.response.url).pathname.startsWith('/accounts/login')) {
      window.location.assign(answer.response.url);   // signed out meanwhile, and nothing is typed yet
    } else if (answer.response.status === 403) this.say({ key: 'forbidden' });
    else this.draw(answer);
  }

  /** Draws an answer in the dialog, or does what it says instead: another page, or another dialog. */
  private draw({ response, text }: Answer, files?: Map<string, FileList>): void {
    const redirectTo = response.headers.get('X-Modal-Redirect');
    const next = response.headers.get('X-Modal-Load');
    if (redirectTo) window.location.assign(redirectTo);
    else if (next) {
      this.changed = true;
      void this.load(next);
    } else {
      if (!files) this.typed = false;      // a dialog opened; a refused save still holds what was entered
      this.content.innerHTML = text;
      const form = this.content.querySelector('form');
      if (files && form) putFiles(files, form);
      this.show();
    }
  }

  private show(): void {
    init(this.content);
    initRedraws(this.content);
    if (!this.dialog.open) this.dialog.showModal();
    // the field that is wrong, else the first one (with a finger only the wrong one: the keyboard would cover the form), else
    // the first button; never a button before a field: Enter would press it (UI-6, it was Close)
    const seen = (selector: string): HTMLElement | undefined => [...this.content.querySelectorAll<HTMLElement>(selector)]
      .find((each) => each.getClientRects().length > 0);
    const finger = window.matchMedia('(pointer: coarse)').matches;
    const field = 'input:not([type="hidden"], :disabled), select:enabled, textarea:enabled';
    const target = seen(`.has-error :is(${field})`) ?? (finger ? undefined : seen(field));
    if (target) target.focus();
    else if (seen(field)) this.content.querySelector<HTMLElement>('.modal-title')?.focus();
    else seen('button')?.focus();
  }

  /** A note as the dialog's whole content. */
  private say(note: Note): void {
    const body = document.createElement('div');
    body.className = 'modal-body';
    body.append(drawNote(note));
    this.content.replaceChildren(body);
    this.show();
  }

  holds(element: Element): boolean {
    return this.content.contains(element);
  }
}

// The classic dialog belongs to the classic look. In the new look it is not set up at all, so no link of a page (a classic
// template drawn in the new shell, the Production units drawer) can open it: one rule, here, not one per template.
const dialog = document.documentElement.dataset.ui === 'next' ? null : document.querySelector<HTMLDialogElement>('dialog#modal');
const modal = dialog ? new Modal(dialog) : null;
initTabLinks();
initPresses();
initLeaving();
init(document);
initRedraws(document);
