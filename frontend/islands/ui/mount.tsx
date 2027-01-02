// Mounts an island (README, Frontend: islands): every <div data-island="<name>"> the template tag `{% island %}` wrote
// (core/templatetags/assets.py) becomes a React root drawing `Component` with the props the server put beside it as a
// JSON data block (never run, never evaluated: JSON.parse). The server reads, judges and words everything; an island
// draws finished values and sends forms back to Django, which validates them.
import { StrictMode, type ComponentType } from 'react';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import { I18nProvider } from 'react-aria-components';

import type { Merged } from '../../poll.js';
import { Boundary, IslandRoot } from './Boundary.js';

// React Aria's press handling adds one <style> to the page the first time a pressable mounts, unless an element with this
// id is already there. That inline style would break `style-src 'self'`: its one rule ships in static/css/ds.css
// ([data-react-aria-pressable]), and this marker tells React Aria it is in place.
export const PRESSABLE_STYLE_ID = 'react-aria-pressable-style';

export function readProps<P>(root: HTMLElement): P {
  const block = root.dataset.props ? root.ownerDocument.getElementById(root.dataset.props) : null;
  if (!block || block.getAttribute('type') !== 'application/json') {
    throw new Error(`island ${root.dataset.island ?? '?'}: its props block ${root.dataset.props ?? '(none)'} is missing`);
  }
  return JSON.parse(block.textContent || '{}') as P;
}

const drawn = new WeakMap<Element, (props: object, anew: boolean) => void>();

/** Draws a mounted island with the props of a page the server answered with: anew, or (`anew` false: a list that asks
 *  for itself again) as it stands, only what changed being touched, so what is typed, open or in focus stays. False when
 *  it is not one. */
export function drawIsland(root: Element, props: object, anew = true): boolean {
  const draw = drawn.get(root);
  if (draw) flushSync(() => draw(props, anew));
  return Boolean(draw);
}

/** The props in an answer of the part an island stands in (crud/_list_part_next.html, frontend/poll.ts): it is drawn with them. */
function follow(name: string, event: Event): void {
  const { replaced, inserted } = (event as CustomEvent<Merged>).detail;
  for (const node of [...inserted, ...replaced.map((each) => each.node)]) {
    const block = node.querySelector(`#island-${name}-answer[type="application/json"]`);
    const root = (event.target as Element).querySelector(`[data-island="${name}"]`);
    if (block && root) drawIsland(root, JSON.parse(block.textContent || '{}') as object, false);
  }
}

export function mount<P extends object>(name: string, Component: ComponentType<P>, doc: Document = document): number {
  if (!doc.getElementById(PRESSABLE_STYLE_ID)) {
    const marker = doc.createElement('meta');
    marker.id = PRESSABLE_STYLE_ID;
    doc.head.append(marker);
  }
  let mounted = 0;
  for (const root of doc.querySelectorAll<HTMLElement>(`[data-island="${name}"]`)) {
    if (root.dataset.mounted) continue;
    let props: P;
    try {
      props = readProps<P>(root);
    } catch (error) {
      reportError(error);
      root.dataset.failed = '';
      continue;
    }
    root.dataset.mounted = 'true';
    const react = createRoot(root, { onCaughtError: reportError });
    let turn = 0;
    const draw = (given: P, anew: boolean): void => {
      // what failed is tried anew with the next answer of a list that follows
      if (anew || root.dataset.failed !== undefined) turn += 1;
      delete root.dataset.failed;
      react.render(
        <StrictMode>
          <I18nProvider locale={doc.documentElement.lang || 'en'}>
            <IslandRoot value={root}>
              <Boundary key={turn}>
                <Component {...given} />
              </Boundary>
            </IslandRoot>
          </I18nProvider>
        </StrictMode>,
      );
    };
    drawn.set(root, (given, anew) => draw(given as P, anew));
    draw(props, true);
    mounted += 1;
  }
  if (mounted) doc.addEventListener('poll:merged', (event) => { follow(name, event); });
  return mounted;
}
