// The line of state at the top of every page (templates/app_base.html, core/ui.py strip): frontend/poll.ts asks for it again every
// 30 s; this says a RISE of what it says of the alarms aloud (WCAG 4.1.3), never an item itself on every answer: that they are
// not checked or not sent (the item `watch`, there only while it is so), and what needs a look (`alarms`), from nothing to a
// warning, or to critical, in the live regions the server put beside the line (a critical in the assertive one). The first
// answer after the page was drawn is the first load and says nothing; a fall says nothing (the screen shows it). The words
// are the server's, already translated: the item's `data-said`, every count in full.
// It also marks the line (`data-elsewhere`) when this device's clock is in another zone than the company's: the clock then
// says its day and its zone (static/css/app.css).

const RANK: Record<string, number> = { '': 0, warning: 1, critical: 2 };
const SAID = ['watch', 'alarms'];

/** {item: its status} of what the line says of the alarms ('' when it says nothing is wrong, or the watch is not there), or null
 *  while the alarms are not read yet. */
export function statusOf(strip: ParentNode): Record<string, string> {
  return Object.fromEntries(SAID.map((key) => [key, strip.querySelector<HTMLElement>(`[data-strip="${key}"]`)?.dataset.status ?? '']));
}

/** The items whose status is worse in `after` than in `before`: nothing before the first answer (null). */
export function risen(before: Record<string, string> | null, after: Record<string, string>): string[] {
  if (before === null) return [];
  return SAID.filter((key) => (RANK[after[key] ?? ''] ?? 0) > (RANK[before[key] ?? ''] ?? 0));
}

/** Whether `zone` keeps another time now than this device: the same hour under another name is the reader's own. */
export function elsewhere(zone: string, at: Date = new Date()): boolean {
  if (!zone) return true;
  const told = (timeZone?: string): string => new Intl.DateTimeFormat('en-GB', { dateStyle: 'short', timeStyle: 'short', ...(timeZone ? { timeZone } : {}) }).format(at);
  try { return told(zone) !== told(); } catch { return true; }
}

export function watchStrip(strip: HTMLElement, doc: Document = document): MutationObserver {
  strip.toggleAttribute('data-elsewhere', elsewhere(strip.dataset.zone ?? ''));
  let before = strip.dataset.pollState === 'loading' ? null : statusOf(strip);
  const observer = new MutationObserver(() => {
    if (strip.dataset.pollState === 'loading') return;
    const after = statusOf(strip);
    const worse = risen(before, after);
    if (worse.length) {
      const region = doc.getElementById((worse.some((key) => after[key] === 'critical') ? strip.dataset.stripAlert : strip.dataset.stripSaid) ?? '');
      const text = worse.map((key) => strip.querySelector<HTMLElement>(`[data-strip="${key}"]`)?.dataset.said ?? '').filter(Boolean).join('. ');
      if (region) region.textContent = text;
    }
    before = after;
  });
  observer.observe(strip, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-poll-state'] });
  return observer;
}

if (typeof document !== 'undefined') {
  document.querySelectorAll<HTMLElement>('.ui-strip[data-strip-said]').forEach((strip) => { watchStrip(strip); });
}
