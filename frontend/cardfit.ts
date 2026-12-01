// The guard of a full-height card drawn at the size of its place (a wall's cell, the pane; templates/monitoring/
// _card_fit.html, static/css/monitor.css), both looks. The server counts the lines a card's reasons take
// (monitoring/cards/render.py reason_lines, fold) at the template's measure, and the card's chart gives them its room
// first, down to its least height. The place a card is drawn at is often wider than its measure, and a farm's names
// can run wider than counted, so the page re-folds each card where it stands:
// - a reason the server folded that the card still holds, the chart keeping a quarter of a line above its least height,
//   is shown again (REVIEW-FINAL-2 N5: on a wide wall a critical that fits stayed folded);
// - a card whose content runs past its box is marked tight (`data-tight`): its chart gives all it has but its verdict
//   line; still too full, its last shown reason folds, and again, an alert card keeping its worst (N3);
// - the words that count the folded alerts are said again ("3 more alerts", the server's words for one and for many:
//   data-one, data-many), so the count is always true; a data-quality note (data-note) is never counted.
// Never a value cut silently (REVIEW-FINAL F4, F5). Checked on the page's first paint, when the web fonts are in, after
// every poll that brings cards (poll.ts `poll:merged`), when the pane opens or closes (`dock:changed`), on full screen,
// and when a card's own size changes (a ResizeObserver: N4). This code has no text of its own.

/** Whether a card's content runs past its box (a pixel of rounding aside). */
export function tight(card: { scrollHeight: number; clientHeight: number }): boolean {
  return card.scrollHeight > card.clientHeight + 1;
}

/** How many lines a chart `height` px high stands above its least height `least`, lines `line` px high. */
export function spare(height: number, least: number, line: number): number {
  return line > 0 ? (height - least) / line : 0;
}

/** The words for `count` folded alerts out of the server's two forms ("{n} more alert", "{n} more alerts"). */
export function said(count: number, one: string, many: string): string {
  return (count === 1 ? one : many).replace('{n}', String(count));
}

const CARDS = ':is([data-wall] .monitor-grid, .monitor-dock) .monitor-card.is-fit[data-fill]';
const ALERTS = new Set(['critical', 'warning', 'blind']);

function shown(item: HTMLElement): boolean {
  return (!item.hasAttribute('data-more') || item.hasAttribute('data-shown-here')) && !item.hasAttribute('data-folded-here');
}

/** Re-folds one card where it stands (see the head of this file). */
export function refold(card: HTMLElement): void {
  const region = card.querySelector<HTMLElement>('.monitor-reasons');
  const chart = card.querySelector<HTMLElement>('.card-grid > .w-chart');
  card.removeAttribute('data-tight');
  card.removeAttribute('data-overfull');
  const overfull = card.querySelector<HTMLElement>('.monitor-overfull');
  if (overfull) overfull.hidden = true;
  if (chart) chart.style.removeProperty('min-height');
  const items = region ? Array.from(region.querySelectorAll<HTMLElement>(':scope > li')) : [];
  for (const item of items) { item.removeAttribute('data-shown-here'); item.removeAttribute('data-folded-here'); }
  const line = region ? Number.parseFloat(getComputedStyle(region).lineHeight) : 0;
  // (the page sizes the region by what it shows: the server's lines, counted at the template's measure, are the first
  // paint's; the place, often wider, holds its reasons in fewer)
  if (region) region.style.minHeight = '0px';
  const roomy = (): boolean => !tight(card) && (!chart || spare(chart.getBoundingClientRect().height,
    Number.parseFloat(getComputedStyle(chart).minHeight) || 0, line) >= 0.25);
  const least = ALERTS.has(card.dataset.state ?? '') ? 1 : 0;
  const foldLast = (): boolean => {
    const visible = items.filter(shown);
    const last = visible[visible.length - 1];
    if (!last || visible.length <= least) return false;
    last.setAttribute('data-folded-here', '');
    return true;
  };
  // the free lines first: what the server folded and the place still holds, the chart keeping a quarter of a line
  for (const item of items.filter((each) => each.hasAttribute('data-more'))) {
    item.setAttribute('data-shown-here', '');
    if (!roomy()) { item.removeAttribute('data-shown-here'); break; }
  }
  if (tight(card)) {
    card.setAttribute('data-tight', '');
    // (the chart gives all but its verdict line, never the words under it)
    const verdict = chart?.querySelector<HTMLElement>('figcaption');
    if (chart && verdict) chart.style.minHeight = `${verdict.getBoundingClientRect().height}px`;
    for (let guard = items.length; guard > 0 && tight(card) && foldLast(); guard -= 1) { /* one reason more */ }
    // (still too full when it says only its worst alert: said in sight, never a value cut silently: REVIEW-FINAL-3 F3-7)
    if (tight(card)) {
      card.setAttribute('data-overfull', '');
      if (overfull) overfull.hidden = false;
    }
  } else {
    // (a card that holds what it shows keeps its chart a quarter of a line above its least height: what a tile's
    // second line, the value another one decided, took from it is given back by a reason folded)
    for (let guard = items.length; guard > 0 && !roomy() && foldLast(); guard -= 1) { /* one reason more */ }
  }
  const notice = card.querySelector<HTMLElement>('.monitor-reasons-more');
  if (!notice) return;
  const folded = items.filter((each) => !shown(each));
  const alerts = folded.filter((each) => !each.hasAttribute('data-note')).length;
  const words = notice.querySelector<HTMLElement>('.monitor-more-words');
  const plain = notice.querySelector<HTMLElement>('[aria-hidden="true"]');
  const count = words ? alerts : folded.length;
  notice.hidden = count === 0;
  if (words) words.textContent = count ? said(count, notice.dataset.one ?? '{n}', notice.dataset.many ?? '{n}') : '';
  else if (plain) plain.textContent = `+${count}`;
  const list = folded.map((each) => (each.querySelector('.sr-only')?.textContent ?? each.textContent ?? '').trim().replace(/^\((.*)\)$/, '$1'));
  notice.title = list.join(' · ');
  const reader = notice.querySelector<HTMLElement>('.sr-only');
  if (reader) reader.textContent = words ? (list.length ? ` (${list.join('; ')})` : '') : list.join('; ');
}

/** Re-folds each full-height card under `root` drawn at the size of its place. */
export function fit(root: ParentNode): void {
  const cards = root instanceof Element && root.matches(CARDS) ? [root as HTMLElement]
    : Array.from(root.querySelectorAll<HTMLElement>(CARDS));
  for (const card of cards) refold(card);
}

if (typeof document !== 'undefined') {
  const all = (): void => { fit(document); watch(); };
  const sizes = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver((entries) => {
    for (const entry of entries) if (entry.target instanceof HTMLElement) refold(entry.target);
  });
  const watched = new WeakSet<Element>();
  const watch = (): void => {
    if (!sizes) return;
    for (const card of Array.from(document.querySelectorAll<HTMLElement>(CARDS))) {
      if (!watched.has(card)) { watched.add(card); sizes.observe(card); }
    }
  };
  all();
  document.addEventListener('poll:merged', (event) => { fit(event.target instanceof Element ? event.target : document); watch(); });
  document.addEventListener('dock:changed', all);
  document.addEventListener('fullscreenchange', all);
  window.addEventListener('load', all);
  void document.fonts?.ready.then(all);
  let waiting = 0;
  window.addEventListener('resize', () => {
    window.clearTimeout(waiting);
    waiting = window.setTimeout(all, 150);
  });
}
