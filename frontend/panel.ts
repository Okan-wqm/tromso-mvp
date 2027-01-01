// The side panel of a list (Tasks, Production units): the row picked is in the address (?task=, ?unit=), so the panel comes
// with a page of its own, and the focus was at the top of that page, before the whole menu (UI-C11). One rule for every
// panel, aside[data-panel="<the record's key>"] with its Close link [data-panel-close]:
//   - the panel has the focus when its page comes, so the next Tab is its first button and a screen reader says its title;
//   - Escape closes it, as its Close link does, unless something over it or inside it takes the key first (a dialog, a menu,
//     a note, a box that is typed in);
//   - closed, the focus is back on the row it was opened from;
//   - a panel that lies over the page keeps Tab to itself. Beside it the mouse still picks another row; where it covers the
//     whole page (a phone) nothing behind it is reached or read out;
//   - what the page says of itself (saved, not saved, signed out) stands in such a panel, at every width, right under its
//     head, so that Close keeps its place: behind it, the end of the sentence was hidden, and with it what the unit holds
//     now after a save.
import { SAID, SIDE_PANEL } from './dom.js';

const KEY = 'suderra.panel';

function remember(key: string): void {
  try { sessionStorage.setItem(KEY, key); } catch { /* storage blocked: the focus stays at the top */ }
}

function remembered(): string {
  try {
    const key = sessionStorage.getItem(KEY) ?? '';
    sessionStorage.removeItem(KEY);
    return key;
  } catch { return ''; }
}

/** The link that opens the record's panel: the one whose address has its key as a value (?task=<key>). */
function opener(key: string): HTMLAnchorElement | undefined {
  return [...document.querySelectorAll<HTMLAnchorElement>('main a[href]')]
    .find((link) => [...new URL(link.href).searchParams.values()].includes(key));
}

/** Nothing on the page has the focus yet: neither the person nor another script has gone anywhere. */
const free = (): boolean => document.activeElement === null || document.activeElement === document.body;

/** The rows may be drawn by an island, after the page: waited for a moment, and given up as soon as the person goes on. */
function backTo(key: string): void {
  const found = (): boolean => {
    if (!free()) return true;
    const link = opener(key);
    link?.focus();
    return link !== undefined;
  };
  if (found()) return;
  const watch = new MutationObserver(() => { if (found()) watch.disconnect(); });
  watch.observe(document.querySelector('main') ?? document.body, { childList: true, subtree: true });
  window.setTimeout(() => watch.disconnect(), 5000);
}

/** Every element beside the panel and beside what holds it, up to the body: all that lies behind it. */
function behind(panel: HTMLElement): HTMLElement[] {
  const found: HTMLElement[] = [];
  for (let at: HTMLElement = panel; at.parentElement && at !== document.body; at = at.parentElement) {
    for (const each of at.parentElement.children) {
      if (each !== at && each instanceof HTMLElement && !(each instanceof HTMLScriptElement) && !(each instanceof HTMLDialogElement)) found.push(each);
    }
  }
  return found;
}

/** A panel that lies over the page (.drawer): `cover` follows the window, a phone turned on its side included. */
function overlay(panel: HTMLElement): void {
  const said = document.querySelectorAll(SAID);
  const head = panel.querySelector(':scope > .drawer-head');
  if (head) head.after(...said);
  else panel.prepend(...said);
  const cover = (): void => {
    const covers = panel.getBoundingClientRect().width >= document.documentElement.clientWidth - 1;
    for (const each of behind(panel)) each.inert = covers;
  };
  cover();
  window.addEventListener('resize', cover);

  // Tab out of the panel, or into the page from the browser's own bar, goes round to the panel's other end
  let tabbed: 'on' | 'back' | null = null;
  document.addEventListener('keydown', (event) => { tabbed = event.key === 'Tab' ? (event.shiftKey ? 'back' : 'on') : null; }, true);
  document.addEventListener('pointerdown', () => { tabbed = null; }, true);
  document.addEventListener('focusin', (event) => {
    const [to, from] = [event.target, event.relatedTarget];
    if (!tabbed || !(to instanceof Element) || panel.contains(to) || to.closest('dialog')) return;
    if (from instanceof Node && !panel.contains(from)) return;          // the person is in the page beside it
    const ends = [...panel.querySelectorAll<HTMLElement>('a[href], button, input, select, textarea, summary, [tabindex="0"]')]
      .filter((each) => !each.matches(':disabled, [type="hidden"]') && each.getClientRects().length > 0);
    (tabbed === 'on' ? ends[0] : ends[ends.length - 1])?.focus();
  });
}

export function bindPanel(): void {
  const before = remembered();
  const panel = document.querySelector<HTMLElement>(SIDE_PANEL);
  if (!panel) {
    if (before) backTo(before);
    return;
  }
  const close = panel.querySelector<HTMLAnchorElement>('a[data-panel-close]');
  close?.addEventListener('click', () => remember(panel.dataset.panel ?? ''));
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented || !close || document.querySelector('dialog[open]')) return;
    if (event.target instanceof Element && event.target.closest('input:not([type="checkbox"], [type="radio"]), select, textarea')) return;
    event.preventDefault();
    close.click();
  });
  if (getComputedStyle(panel).position === 'fixed') overlay(panel);
  if (!free()) return;
  panel.focus({ preventScroll: true });
  // Under a list on a phone the panel is far down the page: its title comes to the top, under the bar (scroll-padding). A
  // page loaded again or come back to stands where the person left it, and one that says something of a save at its top
  // shows that first: neither is scrolled.
  const [entry] = performance.getEntriesByType('navigation');
  const again = entry instanceof PerformanceNavigationTiming && entry.type !== 'navigate';
  const { top } = panel.getBoundingClientRect();
  if (!again && (top < 0 || top > window.innerHeight / 2) && !document.querySelector('main .flash:not([hidden])')) panel.scrollIntoView({ block: 'start' });
}
