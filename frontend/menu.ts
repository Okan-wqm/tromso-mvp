// The menu of a row's or a page's further actions (templates/ui/_menu.html, islands/ui/Menu.tsx; static/css/ds.css, Menu): the
// browser's own popover, so it stands over everything (a table's frame never cuts it), Esc or a press elsewhere closes it, the
// focus goes back to its button, and it opens without this script too (in the middle of the window). This only puts it at its
// button and lets the arrow keys go through its lines. On a phone it is a sheet at the foot of the window (the style sheet).
const MENU = '.ui-menu[popover]';
const GAP = 4;

const opener = (menu: HTMLElement): HTMLElement | null => document.querySelector(`[popovertarget="${CSS.escape(menu.id)}"]`);
const lines = (menu: HTMLElement): HTMLElement[] => [...menu.querySelectorAll<HTMLElement>('a[href], button')];

/** Under its button with its right edge at the button's, over it where there is no room under it, always within the window. */
function place(menu: HTMLElement): void {
  const button = opener(menu);
  if (!button || !menu.matches(':popover-open')) return;
  if (matchMedia('(max-width: 639px)').matches) {
    menu.style.left = menu.style.top = '';
    return;
  }
  const at = button.getBoundingClientRect();
  const { offsetWidth: width, offsetHeight: height } = menu;
  const under = at.bottom + GAP;
  menu.style.left = `${Math.max(GAP, Math.min(at.right - width, document.documentElement.clientWidth - width - GAP))}px`;
  menu.style.top = `${under + height <= innerHeight - GAP || at.top < height + GAP ? under : at.top - GAP - height}px`;
}

export function bindMenus(doc: Document = document): void {
  // `toggle` does not bubble: it is heard on its way down. The place is set before the next picture is drawn.
  doc.addEventListener('beforetoggle', (event) => {
    const menu = event.target;
    if (!(menu instanceof HTMLElement) || !menu.matches(MENU) || (event as ToggleEvent).newState !== 'open') return;
    requestAnimationFrame(() => {
      place(menu);
      lines(menu)[0]?.focus({ preventScroll: true });
    });
  }, true);
  const again = (): void => { doc.querySelectorAll<HTMLElement>(`${MENU}:popover-open`).forEach(place); };
  addEventListener('scroll', again, { capture: true, passive: true });
  addEventListener('resize', again);
  doc.addEventListener('keydown', (event) => {
    const menu = event.target instanceof Element ? event.target.closest<HTMLElement>(MENU) : null;
    if (!menu) return;
    const all = lines(menu);
    const now = all.indexOf(doc.activeElement as HTMLElement);
    const to = { ArrowDown: (now + 1) % all.length, ArrowUp: (now - 1 + all.length) % all.length, Home: 0, End: all.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    all[to]?.focus();
  });
}
