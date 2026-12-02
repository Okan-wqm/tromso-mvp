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
// Never a value cut silently (REVIEW-FINAL F4, F5). The notice that counts the folded alerts is a line of the card: it
// is said again after every reason shown or folded, so each fit is measured with it as it will stand (a notice revealed
// only after the last fold ran the card a line over, now and then: test-reliability REVIEW-1 T1-7). Checked on the
// page's first paint, when the web fonts are in (fonts.ready, and whenever a font more arrives: loadingdone), after
// every poll that brings cards (poll.ts `poll:merged`), when the pane opens or closes (`dock:changed`),
// on full screen, when a card's own size changes (a ResizeObserver: N4) and when its content does (a MutationObserver:
// a reason, a word or a widget added or taken away). This code has no text of its own.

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
  const notice = card.querySelector<HTMLElement>('.monitor-reasons-more');
  // (the notice as it stands for what is folded now: said after every change, so the fit counts its line)
  const say = (): void => { if (notice) tell(notice, items); };
  say();
  const foldLast = (): boolean => {
    const visible = items.filter(shown);
    const last = visible[visible.length - 1];
    if (!last || visible.length <= least) return false;
    last.setAttribute('data-folded-here', '');
    say();
    return true;
  };
  // the free lines first: what the server folded and the place still holds, the chart keeping a quarter of a line
  for (const item of items.filter((each) => each.hasAttribute('data-more'))) {
    item.setAttribute('data-shown-here', '');
    say();
    if (!roomy()) { item.removeAttribute('data-shown-here'); say(); break; }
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
}

/** Says the folded reasons `items` leave out in the card's notice: shown with its count in words ("3 more alerts"),
 *  the folded reasons its title and a screen reader's words; hidden when none is folded. Writes only what changed, so
 *  the content's observer sees no change of its own. */
function tell(notice: HTMLElement, items: HTMLElement[]): void {
  const put = (node: HTMLElement | null, text: string): void => { if (node && node.textContent !== text) node.textContent = text; };
  const folded = items.filter((each) => !shown(each));
  const alerts = folded.filter((each) => !each.hasAttribute('data-note')).length;
  const words = notice.querySelector<HTMLElement>('.monitor-more-words');
  const plain = notice.querySelector<HTMLElement>('[aria-hidden="true"]');
  const count = words ? alerts : folded.length;
  if (notice.hidden !== (count === 0)) notice.hidden = count === 0;
  if (words) put(words, count ? said(count, notice.dataset.one ?? '{n}', notice.dataset.many ?? '{n}') : '');
  else put(plain, `+${count}`);
  const list = folded.map((each) => (each.querySelector('.sr-only')?.textContent ?? each.textContent ?? '').trim().replace(/^\((.*)\)$/, '$1'));
  if (notice.title !== list.join(' · ')) notice.title = list.join(' · ');
  put(notice.querySelector<HTMLElement>('.sr-only'), words ? (list.length ? ` (${list.join('; ')})` : '') : list.join('; '));
}

/** Re-folds each full-height card under `root` drawn at the size of its place. */
export function fit(root: ParentNode): void {
  const cards = root instanceof Element && root.matches(CARDS) ? [root as HTMLElement]
    : Array.from(root.querySelectorAll<HTMLElement>(CARDS));
  for (const card of cards) refold(card);
}

if (typeof document !== 'undefined') {
  // (a card's content changed: a reason, a word, a widget added or taken away; the guard's own writes are taken back
  // from the observer after each refold, so it never answers itself)
  const contents = typeof MutationObserver === 'undefined' ? null : new MutationObserver((records) => {
    const cards = new Set<HTMLElement>();
    for (const record of records) {
      const card = cardOf(record);
      if (card) cards.add(card);
    }
    for (const card of cards) if (card.isConnected) settle(card);
  });
  const cardOf = (record: MutationRecord): HTMLElement | null =>
    (record.target instanceof Element ? record.target : record.target.parentElement)?.closest<HTMLElement>(CARDS) ?? null;
  // (refolds a card and takes back the observer's records: its own writes are dropped, and a record of another card
  // that was waiting is settled too, never dropped with them: REVIEW-cardfit-flake-1 C1-4)
  const settle = (card: HTMLElement): void => {
    refold(card);
    const others = new Set<HTMLElement>();
    for (const record of contents?.takeRecords() ?? []) {
      const other = cardOf(record);
      if (other && other !== card) others.add(other);
    }
    for (const other of others) if (other.isConnected) settle(other);
  };
  const every = (root: ParentNode): void => {
    const cards = root instanceof Element && root.matches(CARDS) ? [root as HTMLElement] : Array.from(root.querySelectorAll<HTMLElement>(CARDS));
    for (const card of cards) settle(card);
  };
  const all = (): void => { every(document); watch(); };
  const sizes = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver((entries) => {
    for (const entry of entries) if (entry.target instanceof HTMLElement) settle(entry.target);
  });
  const watched = new WeakSet<Element>();
  const watch = (): void => {
    for (const card of Array.from(document.querySelectorAll<HTMLElement>(CARDS))) {
      if (watched.has(card)) continue;
      watched.add(card);
      sizes?.observe(card);
      contents?.observe(card, { childList: true, subtree: true, characterData: true });
    }
  };
  all();
  document.addEventListener('poll:merged', (event) => { every(event.target instanceof Element ? event.target : document); watch(); });
  document.addEventListener('dock:changed', all);
  document.addEventListener('fullscreenchange', all);
  window.addEventListener('load', all);
  // (the fonts in: refolded at once, measuring forces the layout with the faces loaded; a face that starts loading
  // after `ready` resolved says so with loadingdone: REVIEW-cardfit-flake-1 C1-2)
  void document.fonts?.ready.then(all);
  document.fonts?.addEventListener?.('loadingdone', all);
  let waiting = 0;
  window.addEventListener('resize', () => {
    window.clearTimeout(waiting);
    waiting = window.setTimeout(all, 150);
  });
}
