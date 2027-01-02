// A list on a phone: under 900 px each row stands as a card, each value under its column's name (static/css/ds.css,
// table[data-cards]), so what a farmer in the field must see is never past a sideways scroll: a row's warning is mostly its
// last column, and its actions come after it. One rule for every list a template writes, in both looks; the islands' lists
// say it themselves (ui/Table.tsx, ui/RowGrid.tsx). The names are the table's own heads, so a page has nothing to write twice.
//
// A table that is read across, a value against its neighbours (a shift plan's days, a trial's replicates), stays a table: it says so
// with data-across, or is one of the kinds below. So does one with no heads of its own, or with heads over heads.
import { keepWhole } from './whole.js';

const LISTS = 'table.data-table, table.ui-table';
const ACROSS = '[data-across], .roster, .report-figures, .data-grid, .calc-steps';

/** The columns' names, "" for one that only a screen reader is told (Actions); null for a table that is no list. */
function names(table: HTMLTableElement): string[] | null {
  const rows = table.tHead?.rows;
  const heads = rows?.length === 1 ? [...(rows[0] as HTMLTableRowElement).cells] : [];
  if (!heads.length || heads.some((head) => head.colSpan > 1)) return null;
  return heads.map((head) => [...head.childNodes].filter((node) => !(node instanceof Element && node.classList.contains('sr-only')))
    .map((node) => node.textContent ?? '').join('').replace(/\s+/g, ' ').trim());
}

/** A row's own name needs no column's name over it. */
const isTitle = (cell: HTMLTableCellElement): boolean => cell.tagName === 'TH' || cell.querySelector('.row-title, .row-link, .unit-code, .ui-cell-strong') !== null;

/** Words of more than a few lines in half a card's width (a withdrawal's reason) have the whole width, and so has a cell the
 *  page says it of itself (`data-wide`), whatever its words. */
export function widen(cell: HTMLTableCellElement | null): void {
  if (!cell || (cell.hasAttribute('data-wide') && cell.dataset.wide !== 'long')) return;
  if ((cell.textContent?.trim().length ?? 0) > 90) cell.dataset.wide = 'long';
  else delete cell.dataset.wide;
}

/** What a card leaves out at first: the values under a head marked `data-later`. The row gets the button that shows them, in the table's word
 *  for it (`data-more`, the word of it), as an island's rows do (ui/Table.tsx); a dash is no value to show. */
function fold(line: HTMLTableRowElement, word: string, name: string): void {
  const open = document.createElement('button');
  open.type = 'button';
  open.className = 'ui-row-open';
  open.dataset.phone = '';
  open.setAttribute('aria-expanded', 'false');
  open.setAttribute('aria-label', `${word}: ${name}`);
  open.innerHTML = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg><span class="ui-row-open-word"></span>';
  (open.lastElementChild as HTMLElement).textContent = word;
  open.addEventListener('click', () => { open.setAttribute('aria-expanded', String(line.toggleAttribute('data-open'))); });
  line.cells[0]?.prepend(open);
}

function draw(table: HTMLTableElement): void {
  if (table.closest('[data-island]')) return;
  keepWhole(table);
  if (table.matches(ACROSS)) return;
  const columns = names(table);
  if (columns === null || columns.length < 3) return;
  const later = [...(table.tHead?.rows[0]?.cells ?? [])].map((head) => head.hasAttribute('data-later'));
  for (const body of table.tBodies) {
    const above: number[] = [];                    // per column, how many rows a cell from above still reaches into
    for (const line of body.rows) {
      let at = 0;
      const past = (): void => { while ((above[at] ?? 0) > 0) { above[at] = (above[at] as number) - 1; at += 1; } };
      for (const cell of line.cells) {
        past();
        const label = cell.colSpan > 1 || (at === 0 && isTitle(cell)) ? '' : columns[at] ?? '';
        if (cell.dataset.label !== label) cell.dataset.label = label;
        widen(cell);
        if (later[at] && cell.colSpan === 1) cell.dataset.later = '';
        for (let column = 0; column < cell.colSpan; column += 1, at += 1) above[at] = cell.rowSpan - 1;
      }
      past();
      if (table.dataset.more && !line.querySelector('.ui-row-open') && [...line.cells].some((cell) => cell.dataset.later === '' && !['', '–'].includes(cell.textContent?.trim() ?? ''))) {
        fold(line, table.dataset.more, line.cells[0]?.querySelector('.ui-cell-strong')?.textContent?.trim() ?? line.cells[0]?.textContent?.trim() ?? '');
      }
    }
  }
  if (!table.hasAttribute('data-cards')) table.setAttribute('data-cards', '');
}

/** Every list of the page, and what comes later: a part that refreshes itself, a dialog, a row that is added. */
export function bindCards(doc: Document = document): void {
  doc.querySelectorAll<HTMLTableElement>(LISTS).forEach(draw);
  new MutationObserver((changes) => {
    const found = new Set<HTMLTableElement>();
    for (const change of changes) {
      for (const node of change.addedNodes) {
        if (!(node instanceof Element)) continue;
        const own = node.closest<HTMLTableElement>(LISTS);
        if (own) found.add(own);
        node.querySelectorAll<HTMLTableElement>(LISTS).forEach((table) => found.add(table));
      }
    }
    found.forEach(draw);
  }).observe(doc.body, { childList: true, subtree: true });
}
