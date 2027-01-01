// A list's toolbar (ui/ListPage.tsx ListToolbar, templates/ui/_toolbar.html): one GET form, the server reads the address and is the only
// state. A choice made by hand in the toolbar's line applies at once; one made by the keyboard waits for Enter or Apply, for the
// arrow keys go through the choices, and so do the filters behind the button, where more than one is often set. A day box is put
// dd.mm.yyyy when it is left and before the form goes. A press that leads to the list drawn anew (a filter, a chip, a head, another
// page) is answered at once: the rows fade until the answer is there.
import { tidy } from './date-input.js';

const FORM = 'form.ui-list-filters';
const LEADS = '.ui-sort, .ui-in-force a, .list-pager a';

function tidied(box: EventTarget | null): void {
  if (box instanceof HTMLInputElement && box.dataset.dateInput) box.value = tidy(box.value, box.dataset.dateInput);
}

const going = (on: boolean): void => { document.querySelector('main')?.toggleAttribute('data-going', on); };

export function bindFilters(doc: Document = document): void {
  let byHand = false;
  const within = (event: Event): HTMLFormElement | null => (event.target instanceof Element ? event.target.closest<HTMLFormElement>(FORM) : null);
  doc.addEventListener('pointerdown', (event) => { byHand = within(event) !== null; }, true);
  doc.addEventListener('keydown', () => { byHand = false; }, true);
  doc.addEventListener('focusout', (event) => { if (within(event)) tidied(event.target); });
  doc.addEventListener('change', (event) => {
    const form = within(event);
    const box = event.target as HTMLElement;
    if (!form || !byHand || !box.matches('select, input[type="checkbox"]') || !box.closest('[data-often]')) return;
    if (!matchMedia('(max-width: 639px)').matches) form.requestSubmit();
  });
  doc.addEventListener('submit', (event) => {
    const form = within(event);
    if (!form) return;
    for (const box of form.querySelectorAll('input[data-date-input]')) tidied(box);
    going(true);
  }, true);
  doc.addEventListener('click', (event) => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (event.target instanceof Element && event.target.closest(LEADS)) going(true);
  });
  addEventListener('pageshow', () => going(false));        // back to the page as it was kept
}
