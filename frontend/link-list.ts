// A record's links (core.links.LinkList: the systems a piece of equipment serves), one behaviour in both looks: the classic
// form (components.ts) and the island's (islands/ui/FormParts.tsx). The server applies the same rules; this keeps the form
// honest while it is edited.
//   - One radio button marks the primary link among the ticked boxes: the first box ticked gets it, and unticking the
//     marked one passes it on; marking an unticked row ticks its box.
//   - Only the rows that fit another field's value are offered. A row that does not fit is held back: hidden and not sent.
//     What was ticked, marked and typed in it stays, so choosing another department and the first one again loses nothing,
//     in the form and in what it saves (FPG-10). No page of the server's brings a held row back (`heldLinks`).

const rowsOf = (root: ParentNode): HTMLElement[] => [...root.querySelectorAll<HTMLElement>('[data-link]')];
const box = (row: HTMLElement): HTMLInputElement | null => row.querySelector('input[type="checkbox"]');
const mark = (row: HTMLElement): HTMLInputElement | null => row.querySelector('input[type="radio"]');
const details = (row: HTMLElement): (HTMLInputElement | HTMLSelectElement)[] =>
  [...row.querySelectorAll<HTMLInputElement | HTMLSelectElement>('input, select')].filter((input) => input !== box(row) && input !== mark(row));
const isHeld = (row: HTMLElement): boolean => row.dataset.held !== undefined;

/** One of the rows offered and ticked is the primary one: the marked one, or the first. */
function settle(rows: HTMLElement[]): void {
  const offered = rows.filter((row) => !isHeld(row));
  for (const row of offered) {
    const radio = mark(row);
    if (radio && !box(row)?.checked) radio.checked = false;
  }
  const ticked = offered.filter((row) => box(row)?.checked);
  if (!ticked.some((row) => mark(row)?.checked)) {
    const first = ticked[0] ? mark(ticked[0]) : null;
    if (first) first.checked = true;
  }
}

/** Keeps the primary mark with a ticked box while the person edits; gives what stops it. */
export function watchLinks(list: HTMLElement): () => void {
  const changed = (event: Event): void => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    const row = input.closest<HTMLElement>('[data-link]');
    if (!row) return;
    const rows = rowsOf(list);
    if (input === mark(row) && input.checked) {
      const ticked = box(row);
      if (ticked) ticked.checked = true;
      for (const other of rows) delete other.dataset.marked;       // the person's own choice is the last word
    }
    settle(rows);
  };
  list.addEventListener('change', changed);
  return () => list.removeEventListener('change', changed);
}

/** Offers the rows that `fits` names and holds the others back, as they are. */
export function offerLinks(list: HTMLElement, fits: (row: HTMLElement) => boolean): void {
  const rows = rowsOf(list);
  const first = list.dataset.offered === undefined;
  let moved = false;
  list.dataset.offered = '';
  for (const row of rows) {
    const held = !fits(row);
    const radio = mark(row);
    row.hidden = held;
    row.querySelectorAll<HTMLInputElement | HTMLSelectElement>('input, select').forEach((input) => { input.disabled = held; });
    if (held === isHeld(row)) continue;
    moved = true;
    if (held) {
      row.dataset.held = '';
      if (radio?.checked) row.dataset.marked = '';
      if (radio) radio.checked = false;
    } else delete row.dataset.held;
  }
  if (moved) {
    const back = rows.find((row) => !isHeld(row) && row.dataset.marked !== undefined);
    const radio = back ? mark(back) : null;
    if (back && radio && box(back)?.checked) radio.checked = true;
    if (back) delete back.dataset.marked;
    if (!first) settle(rows);                  // a form as the server drew it is not changed before the person changes it
  }
  const none = list.querySelector<HTMLElement>('[data-none]');
  if (none) none.hidden = rows.some((row) => !isHeld(row));
}

/** What the rows held back in `form` hold, and how it is put into the same rows of the form the server drew since. */
export function heldLinks(form: HTMLFormElement): (drawn: HTMLFormElement) => void {
  const held = rowsOf(form).filter(isHeld);
  return (drawn) => {
    for (const row of rowsOf(drawn).filter(isHeld)) {
      const from = held.find((each) => box(each)?.name === box(row)?.name && box(each)?.value === box(row)?.value);
      const [was, now] = [from ? box(from) : null, box(row)];
      if (!from || !was || !now) continue;
      now.checked = was.checked;
      if (from.dataset.marked !== undefined) row.dataset.marked = '';
      for (const input of details(row)) {
        const typed = details(from).find((each) => each.name === input.name);
        if (typed) input.value = typed.value;
      }
    }
  };
}
