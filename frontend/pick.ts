// A long list of choices, searched by typing (a unit, a batch, a feed, a store place): over a select of more than LONG choices
// a panel opens instead of the browser's own list, with a search box and the choices under their headings as the server gave
// them (those that fit first). The select stays what it was: it holds the value, is posted, is validated by the server and is
// read by every other script; a choice made here is its own `change`. So it works the same for a form the server drew and for an
// island's, and where this script does not run the browser's own list opens. It listens on the document: a select drawn later
// is one too.
//   mouse, finger   the panel opens where the list would have, on a phone over the whole window
//   keyboard        Space, Enter, Alt+↓ or a letter (which is searched for at once); ↑ ↓ Home End, Enter takes it, Esc leaves
import { word } from './save.js';

const LONG = 12;

/** `text` as it is searched: small letters, no accents, the Turkish ı an i, so "agirlik" finds "Ağırlık" and "N-05" "n-05". */
export function plain(text: string): string {
  return text.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '').replace(/ı/g, 'i').replace(/ø/g, 'o').replace(/æ/g, 'ae');
}

/** Whether every word typed is somewhere in the choice or its heading. */
export const fits = (typed: string, choice: string): boolean => {
  const text = plain(choice);
  return plain(typed).split(/\s+/).every((each) => text.includes(each));
};

export const isLong = (select: HTMLSelectElement): boolean => !select.multiple && select.size <= 1 && !select.disabled && !select.inert
  && select.options.length > LONG;

/** Whether a panel is open: no form is drawn again under it (frontend/redraw.ts). */
export const picking = (): boolean => document.querySelector('dialog.ui-pick[open]') !== null;

let made = 0;

function open(select: HTMLSelectElement, typed = ''): void {
  if (picking()) return;
  const id = `ui-pick-${made += 1}`;
  const panel = document.createElement('dialog');
  panel.className = 'ui-pick';
  panel.setAttribute('aria-label', select.labels?.[0]?.textContent?.trim() ?? select.getAttribute('aria-label') ?? '');
  const head = document.createElement('div');
  head.className = 'ui-pick-head';
  const box = document.createElement('input');
  Object.assign(box, { type: 'search', value: typed, placeholder: word('search'), autocomplete: 'off', spellcheck: false });
  for (const [name, value] of Object.entries({ 'role': 'combobox', 'aria-expanded': 'true', 'aria-autocomplete': 'list', 'aria-controls': id,
    'aria-label': `${word('search')}: ${panel.getAttribute('aria-label')}`, 'enterkeyhint': 'done' })) box.setAttribute(name, value);
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'ui-btn';
  close.textContent = word('close');
  head.append(box, close);
  const list = document.createElement('ul');
  Object.assign(list, { id, tabIndex: -1 });
  list.setAttribute('role', 'listbox');
  list.setAttribute('aria-label', panel.getAttribute('aria-label') ?? '');
  const none = document.createElement('p');
  none.className = 'ui-pick-none';
  none.setAttribute('role', 'status');
  panel.append(head, list, none);

  let choices: HTMLLIElement[] = [];
  let at = -1;
  const point = (to: number): void => {
    choices[at]?.removeAttribute('data-at');
    at = to;
    const now = choices[at];
    if (!now) {
      box.removeAttribute('aria-activedescendant');
      return;
    }
    now.dataset.at = '';
    box.setAttribute('aria-activedescendant', now.id);
    now.scrollIntoView({ block: 'nearest' });
  };
  const draw = (): void => {
    list.replaceChildren();
    choices = [];
    let group: Element | null = null;
    for (const option of select.options) {
      const heading = option.parentElement instanceof HTMLOptGroupElement ? option.parentElement : null;
      if (option.hidden || heading?.hidden || (box.value.trim() && !fits(box.value, `${option.text} ${heading?.label ?? ''}`))) continue;
      if (heading && heading !== group) {
        const title = document.createElement('li');
        title.setAttribute('role', 'presentation');
        title.className = 'ui-pick-group';
        title.textContent = heading.label;
        list.append(title);
      }
      group = heading;
      const line = document.createElement('li');
      line.setAttribute('role', 'option');
      line.id = `${id}-${option.index}`;
      line.textContent = option.text;
      line.setAttribute('aria-selected', String(option.selected));
      if (option.disabled || heading?.disabled) {
        line.setAttribute('aria-disabled', 'true');
      } else {
        line.dataset.option = String(option.index);
        choices.push(line);
      }
      list.append(line);
    }
    none.textContent = choices.length ? '' : word('nothing');
    at = -1;
    point(box.value.trim() ? 0 : choices.findIndex((line) => line.getAttribute('aria-selected') === 'true'));
  };
  const take = (line: HTMLLIElement | undefined): void => {
    if (!line) return;
    const index = Number(line.dataset.option);
    const changed = select.selectedIndex !== index;
    panel.close();
    if (!changed) return;
    select.selectedIndex = index;
    for (const name of ['input', 'change']) select.dispatchEvent(new Event(name, { bubbles: true }));
  };
  box.addEventListener('input', draw);
  box.addEventListener('change', (event) => event.stopPropagation());       // what is searched for is no answer of a form
  close.addEventListener('click', () => panel.close());
  list.addEventListener('click', (event) => take((event.target as Element).closest<HTMLLIElement>('li[data-option]') ?? undefined));
  panel.addEventListener('click', (event) => { if (event.target === panel) panel.close(); });           // beside it
  panel.addEventListener('keydown', (event) => {
    const last = choices.length - 1;
    const to = { ArrowDown: Math.min(at + 1, last), ArrowUp: Math.max(at - 1, 0), PageDown: Math.min(at + 8, last), PageUp: Math.max(at - 8, 0) }[event.key];
    if (to !== undefined) {
      event.preventDefault();
      point(to);
    } else if (event.key === 'Enter' && event.target !== close) {
      event.preventDefault();
      take(choices[at]);
    } else if (event.key === 'Tab' && event.target === box && !event.shiftKey && at >= 0) {
      event.preventDefault();                                     // as in the browser's own list: taken, and on
      take(choices[at]);
    } else if (event.key === 'Escape') {
      event.stopPropagation();                                    // Esc leaves the list, never the page's dialog or a save
    }
  });
  panel.addEventListener('close', () => {
    panel.remove();
    select.focus();
  });
  document.body.append(panel);
  const from = select.getBoundingClientRect();
  panel.style.setProperty('--at-x', `${Math.round(from.left)}px`);
  panel.style.setProperty('--at-w', `${Math.round(from.width)}px`);
  // under the select, or over it where there is more room
  const under = window.innerHeight - from.bottom;
  panel.style.setProperty('--at-y', under > 340 || under > from.top ? `${Math.round(from.bottom + 4)}px` : 'auto');
  panel.style.setProperty('--at-foot', under > 340 || under > from.top ? 'auto' : `${Math.round(window.innerHeight - from.top + 4)}px`);
  panel.style.setProperty('--at-h', `${Math.round(Math.max(under, from.top) - 16)}px`);
  panel.showModal();
  draw();
  // a finger sees the whole list first: the keyboard would cover half of it
  if (window.matchMedia('(pointer: coarse)').matches && !typed) list.focus();
  else box.focus();
  choices[at]?.scrollIntoView({ block: 'center' });
}

export function initPick(): void {
  const longOf = (target: EventTarget | null): HTMLSelectElement | null => {
    const select = target instanceof Element ? target.closest('select') : null;
    return select && isLong(select) ? select : null;
  };
  // the browser opens its list at the press, not at the click
  document.addEventListener('mousedown', (event) => {
    const select = event.button === 0 ? longOf(event.target) : null;
    if (!select) return;
    event.preventDefault();
    select.focus();
    open(select);
  });
  document.addEventListener('keydown', (event) => {
    const select = event.ctrlKey || event.metaKey || event.isComposing ? null : longOf(event.target);
    if (!select) return;
    const letter = event.key.length === 1 && event.key !== ' ' && !event.altKey;
    if (!letter && event.key !== ' ' && event.key !== 'Enter' && !(event.altKey && event.key === 'ArrowDown')) return;
    event.preventDefault();
    open(select, letter ? event.key : '');
  });
}
