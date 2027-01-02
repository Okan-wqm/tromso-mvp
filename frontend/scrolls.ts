// What scrolls is reached by the keyboard (WCAG 2.1.1). A wide table's frame and a long list stand in a box that scrolls
// inside itself: with a link or a button in it the keyboard goes along with them, without one what stood past the edge could not
// be read at all (the days of a growth plan on a phone, the records a deletion takes along). Such a box takes the focus, and says
// what it holds: its table's caption, else the heading it stands under. One rule for every box a template writes; a box
// that holds something to press, or that the window has room for, is no stop on the way. A box that says it itself (the
// islands' ui/Table.tsx, a template's own tabindex) is left as it is. The same look says whether a table fits its frame.
const BOXES = '.table-wrap, .ui-table-wrap, .affected > ul';
const PRESSED = 'a[href], button:not([disabled]), input:not([type="hidden"], [disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';
const OWN = 'data-scrolls';

/** The words that name the box: its table's caption, else the nearest heading before it (its plate's, its section's, the page's). */
function named(box: Element): string {
  const caption = box.querySelector('caption');
  const words = (part: Element | null | undefined): string => part?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
  if (words(caption)) return words(caption);
  const before = [...document.querySelectorAll('h1, h2, h3, h4')].filter((heading) => heading.getClientRects().length
    && heading.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING);
  return words(before.at(-1));
}

/** A table that its frame has room for does not scroll in it: the frame lets go of it (ds.css, data-fits), so its heads stay in sight while
 *  the page scrolls. */
function fits(box: HTMLElement): void {
  if (box.matches('.ui-table-wrap')) box.toggleAttribute('data-fits', box.scrollWidth <= box.clientWidth + 1);
}

function look(box: HTMLElement): void {
  fits(box);
  const own = box.hasAttribute(OWN);
  if (!own && box.hasAttribute('tabindex')) return;
  const style = getComputedStyle(box);
  const scrolls = (style.overflowX !== 'visible' && box.scrollWidth > box.clientWidth + 1) || (style.overflowY !== 'visible' && box.scrollHeight > box.clientHeight + 1);
  const wanted = scrolls && !box.querySelector(PRESSED);
  if (wanted === own) return;
  if (wanted) {
    box.setAttribute(OWN, '');
    box.tabIndex = 0;
    if (box.tagName === 'DIV') box.setAttribute('role', 'group');      // a list stays a list
    box.setAttribute('aria-label', named(box));
  } else {
    for (const name of [OWN, 'tabindex', 'aria-label', ...(box.tagName === 'DIV' ? ['role'] : [])]) box.removeAttribute(name);
  }
}

/** Every box of the page, and what comes later: a part that refreshes itself, a dialog, a tab that opens, a window turned. */
export function bindScrolls(doc: Document = document): void {
  const sizes = new ResizeObserver((entries) => {
    for (const { target } of entries) {
      const box = target.closest<HTMLElement>(BOXES);
      if (box) look(box);
    }
  });
  const watch = (root: ParentNode): void => root.querySelectorAll<HTMLElement>(BOXES).forEach((box) => {
    sizes.observe(box);
    for (const child of box.children) sizes.observe(child);
  });
  watch(doc);
  new MutationObserver((changes) => {
    for (const change of changes) {
      for (const node of change.addedNodes) {
        if (!(node instanceof Element)) continue;
        if (node.parentElement) watch(node.parentElement);
        const box = node.closest<HTMLElement>(BOXES);
        if (box) { watch(box.parentElement ?? box); look(box); }
      }
    }
  }).observe(doc.body, { childList: true, subtree: true });
}
