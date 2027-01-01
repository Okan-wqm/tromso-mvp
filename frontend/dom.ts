/** A UI text the template rendered into a data attribute: the server translates every text, this code
 *  has none of its own. A missing one is a template bug, so fail loudly. */
export function label(element: HTMLElement, key: string): string {
  const text = element.dataset[key];
  if (text === undefined) throw new Error(`Missing data attribute "${key}" on <${element.localName}>`);
  return text;
}

/** A list's side panel (panel.ts): an aside. A form's tabs carry data-panel too (components.ts), each on its section: taken for
 *  the side panel, the first of them had the focus when its page came, and on a phone the page opened scrolled down to it. */
export const SIDE_PANEL = 'aside[data-panel]';

/** What the page says of itself (saved, not saved, signed out): under its head, or under the head of a panel that lies over
 *  the page (panel.ts moves it there). */
export const SAID = `:is(main, ${SIDE_PANEL}) > .flash-list`;

/** The element matching `selector` inside `scope`; a missing element is a template bug, so fail loudly. */
export function required<T extends Element>(scope: ParentNode, selector: string): T {
  const element = scope.querySelector<T>(selector);
  if (!element) throw new Error(`Missing element: ${selector}`);
  return element;
}
