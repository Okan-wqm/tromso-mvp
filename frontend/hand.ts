// Whether the person is pressing something now: a finger, the mouse's button, Enter or the space bar. What is pressed must still be
// there when it is let go: an element replaced in between takes the press with it (the browser sends no click), and the
// person sees nothing happen. So nothing is drawn under a press: a form that redraws itself (redraw.ts) and a part the
// server renders again (poll.ts) wait for its end.
const HELD = 10_000;             // ms a pointer may be down before its end counts as lost (let go outside the window)

let down = false;
let end = 0;
let watching = false;

function holding(on: boolean, ms = 0): void {
  window.clearTimeout(end);
  if (on) down = true;
  if (!on || ms) end = window.setTimeout(() => { down = false; }, ms);
}

const isKey = (event: KeyboardEvent): boolean => event.key === 'Enter' || event.key === ' ';

/** Starts looking at the hand (once a page). A press ends with its click, which comes in the task of a mouse's release and
 *  some time after a finger's; a release with no click (dragged off the button) ends it after 300 ms. */
export function watchHand(): void {
  if (watching) return;
  watching = true;
  window.addEventListener('pointerdown', (event) => {
    // (an open list of choices is asked for where it matters, redraw.ts `free`)
    if (event.isPrimary && event.button === 0 && !(event.target instanceof HTMLSelectElement)) holding(true, HELD);
  }, true);
  window.addEventListener('keydown', (event) => { if (!event.isComposing && isKey(event)) holding(true, 1000); }, true);
  window.addEventListener('keyup', (event) => { if (isKey(event)) holding(false); }, true);
  window.addEventListener('click', () => holding(false), true);
  window.addEventListener('pointerup', () => holding(false, 300), true);
  window.addEventListener('pointercancel', () => holding(false), true);
  // A choice made ends the hand on its list: the list may take the end of the press with it. Of a list alone: a box that was
  // typed in says "changed" when the press on something else leaves it, and that press is still held.
  window.addEventListener('change', (event) => { if (event.target instanceof HTMLSelectElement) holding(false); }, true);
}

export const pressing = (): boolean => down;

/** Returns when nothing is pressed any more, or after `most` ms. */
export async function letGo(most: number): Promise<void> {
  const until = performance.now() + most;
  while (down && performance.now() < until) await new Promise((done) => { window.setTimeout(done, 20); });
}
