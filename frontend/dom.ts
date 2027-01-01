/** A UI text the template rendered into a data attribute: the server translates every text, this code
 *  has none of its own. A missing one is a template bug, so fail loudly. */
export function label(element: HTMLElement, key: string): string {
  const text = element.dataset[key];
  if (text === undefined) throw new Error(`Missing data attribute "${key}" on <${element.localName}>`);
  return text;
}

/** What the page says of itself (saved, not saved, signed out): under its head, or under the head of a panel that lies over
 *  the page (panel.ts moves it there). */
export const SAID = ':is(main, aside[data-panel]) > .flash-list';

/** The element matching `selector` inside `scope`; a missing element is a template bug, so fail loudly. */
export function required<T extends Element>(scope: ParentNode, selector: string): T {
  const element = scope.querySelector<T>(selector);
  if (!element) throw new Error(`Missing element: ${selector}`);
  return element;
}
