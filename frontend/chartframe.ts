// The Big card's Deffeyes chart on a phone (the new look: templates/monitoring/widgets/_chart.html, static/css/
// monitor-next.css): on a card narrower than its words need, the picture keeps the width at which the server's labels
// stand apart and scrolls sideways in its own frame (`.monitor-chart[tabindex]`). This puts the water's mark in sight
// when a frame is drawn: the frame is scrolled so the mark stands in its middle (review 2, N10: in the full-scale view
// the mark could lie in the hidden part), once per frame the server drew, on the page's first paint and after every
// poll that brings a new card (poll.ts `poll:merged`), never again on a frame the person has scrolled; an old mark is
// placed with its words beside it ("last known position"), where the two fit the frame together (REVIEW-1 H1: at 390 px
// the words read "last k"). A frame that does not scroll (the desk, the pane, a wall) is left alone. This code has no
// text of its own.

/** Where to scroll a frame `frame` px wide over a picture `content` px wide so the point `mark` px from the picture's
 *  left edge stands in the frame's middle: never before the picture's start nor past its end. */
export function centred(frame: number, content: number, mark: number): number {
  const most = Math.max(0, content - frame);
  return Math.round(Math.min(most, Math.max(0, mark - frame / 2)));
}

/** The point to stand in the frame's middle, in px from the picture's left edge: the middle of the mark and of its
 *  words together (each [left, right]) where both fit a frame `frame` px wide, else the mark's own middle. */
export function aim(frame: number, mark: [number, number], words?: [number, number]): number {
  if (words && Math.max(mark[1], words[1]) - Math.min(mark[0], words[0]) <= frame) {
    return (Math.min(mark[0], words[0]) + Math.max(mark[1], words[1])) / 2;
  }
  return (mark[0] + mark[1]) / 2;
}

/** Scrolls each chart frame under `root` that scrolls, and has not been placed yet, to its water's mark. */
export function place(root: ParentNode): void {
  for (const frame of Array.from(root.querySelectorAll<HTMLElement>('.monitor-chart[tabindex]'))) {
    if (frame.dataset.placed === '1' || frame.scrollWidth <= frame.clientWidth + 1) continue;
    const mark = frame.querySelector('.chart-water');
    if (!mark) continue;
    const box = frame.getBoundingClientRect();
    const from = frame.scrollLeft - box.left;
    const at = mark.getBoundingClientRect();
    const said = frame.querySelector('.chart-old')?.getBoundingClientRect();
    const words: [number, number] | undefined = said && said.width ? [said.left + from, said.right + from] : undefined;
    frame.scrollLeft = centred(frame.clientWidth, frame.scrollWidth, aim(frame.clientWidth, [at.left + from, at.right + from], words && undefined));
    frame.dataset.placed = '1';
  }
}

if (typeof document !== 'undefined') {
  place(document);
  document.addEventListener('poll:merged', (event) => { place(event.target instanceof Element ? event.target : document); });
}
