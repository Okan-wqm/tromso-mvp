// The guard of a full-height card drawn at the size of its place (a wall's cell, the pane; templates/monitoring/
// _card_fit.html, static/css/monitor.css), both looks. The server counts the lines a card's reasons take
// (monitoring/cards/render.py reason_lines, fold) and the card's chart gives them its room first, down to its least
// height; a count that came out short (a farm's long names in capitals, a template whose chart is small) would let the
// grid run past the card's foot, and the card clips what runs past: a value of its other points or its stock. Where a
// card's content runs past its box, the card is marked tight (`data-tight`), and the chart gives everything it has
// before anything else is cut (REVIEW-FINAL F4, F5). Checked on the page's first paint, after every poll that brings
// cards (poll.ts `poll:merged`) and when the window changes size. This code has no text of its own.

/** Whether a card's content runs past its box (a pixel of rounding aside). */
export function tight(card: { scrollHeight: number; clientHeight: number }): boolean {
  return card.scrollHeight > card.clientHeight + 1;
}

const CARDS = ':is([data-wall] .monitor-grid, .monitor-dock) .monitor-card.is-fit[data-fill]';

/** Marks each full-height card under `root` drawn at the size of its place that its content runs past. */
export function fit(root: ParentNode): void {
  const cards = root instanceof Element && root.matches(CARDS) ? [root as HTMLElement]
    : Array.from(root.querySelectorAll<HTMLElement>(CARDS));
  for (const card of cards) {
    card.removeAttribute('data-tight');
    if (tight(card)) card.setAttribute('data-tight', '');
  }
}

if (typeof document !== 'undefined') {
  fit(document);
  document.addEventListener('poll:merged', (event) => { fit(event.target instanceof Element ? event.target : document); });
  let waiting = 0;
  window.addEventListener('resize', () => {
    window.clearTimeout(waiting);
    waiting = window.setTimeout(() => { fit(document); }, 150);
  });
}
