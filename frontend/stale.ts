// What a page says when what it shows is old (UI-8). The words come from the server, on #page-old (app_base.html).
//   - a polled part (poll.ts) that is not updated or may no longer be read: `data-poll-note` on the part, which
//     static/css/components.css prints above it. A part that has words of its own (monitoring, the status strip) keeps them;
//   - the person is signed out: said over the page, with the way back in;
//   - the page was opened on another day: said over the page, with the way to load it again;
//   - a part that its script was to draw and did not (an island: the file did not arrive, or drawing it failed): said where
//     it was to stand, in place of "Loading…", with the way to load the page again.

const host = document.getElementById('page-old');
const opened = new Date();
const two = (value: number): string => String(value).padStart(2, '0');
const clock = (at: Date): string => `${two(at.getHours())}:${two(at.getMinutes())}`;
const day = (at: Date): string => `${two(at.getDate())}.${two(at.getMonth() + 1)}.${at.getFullYear()}`;

/** Says on a polled part that it was last updated at `since`, that it may no longer be read, or (live) nothing. */
export function mark(element: HTMLElement, state: string, since: Date): void {
  if ('staleText' in element.dataset || 'unreadText' in element.dataset) return;
  // a list that says from when it is (crud/_followed.html) says it here on the same clock, the company's, not the browser's
  const at = element.querySelector<HTMLElement>('[data-as-of]')?.dataset.asOf || clock(since);
  const words = host && (state === 'stale' ? host.dataset.stale?.replace('%s', at) : state === 'gone' ? host.dataset.gone : '');
  if (words) {
    element.dataset.pollNote = words;
    element.title = words;             // the menu's badge has no room for them
  } else if ('pollNote' in element.dataset) {
    delete element.dataset.pollNote;
    element.removeAttribute('title');
  }
}

function show(name: string, moment = ''): void {
  const notice = host?.querySelector<HTMLElement>(`[data-old="${name}"]`);
  if (!host || !notice?.hidden) return;
  const at = notice.querySelector('[data-at]');
  if (at) at.textContent = moment;
  const back = notice.querySelector<HTMLAnchorElement>('a[data-back]');       // the sign-in, and then this page as it now is
  if (back) back.search = `?next=${encodeURIComponent(window.location.pathname + window.location.search)}`;
  host.hidden = notice.hidden = false;
}

/** The person is signed out: nothing on this page is updated any more. */
export function signedOut(): void {
  show('signedout');
}

/** A page left open over midnight still shows yesterday's meals, rounds and tasks as today's. A wall, the monitoring
 * grid and a list that follows (crud/_followed.html) are drawn again by themselves. */
function overnight(): void {
  if (document.documentElement.dataset.wall !== undefined || document.querySelector('.monitor-grid[data-poll], .followed[data-poll]')) return;
  if (day(new Date()) !== day(opened)) show('day', `${day(opened)} ${clock(opened)}`);
}
/** An island that was not drawn: what it is and the one thing to do, in its own place. */
function failed(root: Element): void {
  if (!host?.dataset.failed) return;
  const box = document.createElement('div');
  box.className = 'ui-empty';
  box.setAttribute('role', 'alert');
  const title = document.createElement('p');
  title.className = 'ui-empty-title';
  title.textContent = host.dataset.failed;
  const again = document.createElement('a');
  again.className = 'ui-btn';
  again.href = '';
  again.textContent = host.dataset.again ?? '';
  box.append(title, again);
  root.replaceChildren(box);
}
// a module's script has run, or failed to, before the page is loaded
window.addEventListener('load', () => { document.querySelectorAll('[data-island]:not([data-mounted])').forEach(failed); });
document.addEventListener('island:failed', (event) => { if (event.target instanceof Element) failed(event.target); });

document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') overnight(); });
window.addEventListener('pageshow', overnight);
window.setInterval(overnight, 60000);
