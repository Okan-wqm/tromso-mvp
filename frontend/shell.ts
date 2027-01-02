// Console shell: collapsible rail (remembered); below 1024px the rail is a sheet opened from the bottom bar's More
// (static/css/app.css); the popup menus.
import { bindCollapses } from './collapse.js';
import { label, required } from './dom.js';
import { bindCards } from './cards.js';
import { bindFilters } from './filters.js';
import { bindMenus } from './menu.js';
import { bindFind } from './menufind.js';
import { bindPanel } from './panel.js';
import { bindScrolls } from './scrolls.js';

const root = document.documentElement;
const nav = window.suderraNav;
const phone = window.matchMedia('(max-width: 1023px)');

// Desktop: collapse / expand
const toggle = required<HTMLButtonElement>(document, '[data-nav-toggle]');
const toggleLabel = required<HTMLElement>(toggle, '.sr-only');

function syncToggle(): void {
  const collapsed = root.dataset.nav === 'collapsed';
  const text = label(toggle, collapsed ? 'labelExpand' : 'labelCollapse');
  toggle.setAttribute('aria-expanded', String(!collapsed));
  toggle.title = text;
  toggleLabel.textContent = text;
}

toggle.addEventListener('click', () => {
  nav.save(root.dataset.nav === 'collapsed' ? 'open' : 'collapsed');
  nav.apply();
  syncToggle();
});
syncToggle();

// With no saved choice the rail follows the window width.
window.addEventListener('resize', () => {
  if (nav.saved() !== null) return;
  nav.apply();
  syncToggle();
});

// Below 1024px: the rail as a sheet over a scrim
const openButton = required<HTMLButtonElement>(document, '[data-nav-open]');
const scrim = required<HTMLElement>(document, '[data-nav-close]');
const rail = required<HTMLElement>(document, '#rail');

function setMobileOpen(open: boolean): void {
  root.toggleAttribute('data-nav-open-mobile', open);
  scrim.hidden = !open;
  openButton.setAttribute('aria-expanded', String(open));
  if (open) {
    inSight();
    rail.querySelector<HTMLElement>('a, button')?.focus();
  }
}

/** The line of the page the person is on, brought into the menu's own view: a long menu started at its top on every page. */
function inSight(): void {
  const list = rail.querySelector<HTMLElement>('.rail-nav');
  const line = list?.querySelector<HTMLElement>('[aria-current="page"]');
  if (!list || !line) return;
  const [frame, at] = [list.getBoundingClientRect(), line.getBoundingClientRect()];
  if (at.top < frame.top || at.bottom > frame.bottom) list.scrollTop += at.top - frame.top - (frame.height - at.height) / 2;
}

openButton.addEventListener('click', () => setMobileOpen(true));
scrim.addEventListener('click', () => {
  setMobileOpen(false);
  openButton.focus();
});
phone.addEventListener('change', () => setMobileOpen(false));

// Popup menus (the panel switcher, the user menu): [data-menu] holds a [data-menu-toggle] button and a
// [data-menu-panel]. One is open at a time; a click outside or Esc closes it.
interface PopupMenu {
  toggle: HTMLButtonElement;
  panel: HTMLElement;
}

const menus: PopupMenu[] = [...document.querySelectorAll<HTMLElement>('[data-menu]')].map((menu) => ({
  toggle: required<HTMLButtonElement>(menu, '[data-menu-toggle]'),
  panel: required<HTMLElement>(menu, '[data-menu-panel]'),
}));

function setMenuOpen(menu: PopupMenu, open: boolean): void {
  menu.panel.hidden = !open;
  menu.toggle.setAttribute('aria-expanded', String(open));
}

function closeMenus(except?: PopupMenu): PopupMenu | undefined {
  let closed: PopupMenu | undefined;
  for (const menu of menus) {
    if (menu !== except && !menu.panel.hidden) {
      setMenuOpen(menu, false);
      closed = menu;
    }
  }
  return closed;
}

for (const menu of menus) {
  menu.toggle.addEventListener('click', (event) => {
    event.stopPropagation();
    closeMenus(menu);
    // `hidden` reads as boolean | "until-found" (TypeScript 7's DOM types); either hidden form opens the menu.
    setMenuOpen(menu, menu.panel.hidden !== false);
  });
}
document.addEventListener('click', (event) => {
  for (const menu of menus) {
    if (!menu.panel.hidden && !menu.panel.contains(event.target as Node)) setMenuOpen(menu, false);
  }
});

document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  const menu = closeMenus();
  menu?.toggle.focus();
  const sheet = root.hasAttribute('data-nav-open-mobile');
  if (sheet) {
    setMobileOpen(false);
    openButton.focus();
  }
  if (menu || sheet) event.preventDefault();      // the key is used: a panel under it stays open (panel.ts)
});

// The menu's parts stay as the person leaves them; the page's line is in sight; the search of every line.
bindCollapses(document);
inSight();
void document.fonts.ready.then(inSight);       // a name may take its second line only in its own typeface
bindFind(rail, () => {
  if (phone.matches) { if (!root.hasAttribute('data-nav-open-mobile')) setMobileOpen(true); return; }
  if (root.dataset.nav !== 'collapsed') return;
  delete root.dataset.nav;                     // the narrow menu opens over the page while somebody searches, and is as it was after
  root.toggleAttribute('data-nav-finding', true);
}, () => {
  if (!root.hasAttribute('data-nav-finding')) return;
  root.removeAttribute('data-nav-finding');
  nav.apply();
  syncToggle();
});
bindPanel();
// A row's and a page's further actions.
bindMenus();
// A list's search and filters.
bindFilters();
// A phone's lists: a row's warning and its actions in sight.
bindCards();
// What scrolls and holds nothing to press, reached by the keyboard.
bindScrolls();
