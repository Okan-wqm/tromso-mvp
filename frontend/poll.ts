// Parts of a page that the server renders again while the page is in view (Messages: the open conversation,
// the list of conversations, the menu's unread badge; the water calculator's results as its form changes; the
// monitoring grid and its windows). There is no push yet: a timer, or a change of a form, asks for the fragment.
// Server-sent events or a WebSocket replace the timer later and ask for the same fragments. THE one
// implementation of polling: `watch(element)` is exported for the code that makes an element later (windows.ts).
//   data-poll="<url>"          the fragment's address
//   data-poll-every="<s>"      seconds between two requests, each wait a little shorter or longer by chance so
//                              screens never line up; none while the page is hidden, one at once when it is shown
//                              again; after a failure the wait doubles, up to a minute
//                              An answer whose X-Poll-Next header is empty is the last one: what the element followed is
//                              over (a device nobody listens to any more), and it stays as that answer drew it
//   data-poll-append           the fragment's rows go at the end (new messages) instead of replacing the content;
//                              the response's X-Poll-Next header is the address of the next request
//   data-poll-merge="<attr>"   the fragment's elements each carry <attr> (a key); the one of the page with the same
//                              key is replaced only when its markup differs, a new key is inserted where the
//                              fragment has it, a key the fragment lacks goes, focus stays on the element of the
//                              same id; a fragment with an element without the key replaces the whole content
//   data-poll-rows             on an element inside such a child (a table's body, a list of facts): its own children carry
//                              the key too and are merged in their turn, the child itself staying as it is: a table
//                              keeps its scroll, a disclosure stays open, a row is replaced only when it changed. What
//                              stands around the rows is the same in every answer
//   data-poll-keep             a child of a merged element that no answer replaces: the page's own (a filter form, an
//                              island); the answer holds an empty element of its key, which says where it stands
//   data-poll-steady           a press that comes within half a second of an answer having moved the links and buttons
//                              of the element is not taken: it was aimed at what stood there (Acknowledge, on the
//                              alarm above). A press by the keyboard is: the focus moves with its element
//   data-poll-skip-same        an answer equal to the previous one changes nothing (a chart keeps its scroll)
//   data-poll-stale-after="<n>"  failures in a row after which it is stale (default 2): 1 for a part whose old words
//                              could mislead at once (the new look's status strip, "No open alarms")
//   data-poll-if-shown         asked for only while it is drawn (it has a box: not display:none, as the status strip
//                              is under 1100 px); its timer keeps running, so it is asked again once it is drawn. Not
//                              the default: an empty rail badge is display:none and must still learn of a new message
//   data-poll-state="live|stale|gone"
//                              set by this script: live after an answer, stale after two failures in a row (the
//                              server cannot be reached), gone when the person may no longer read it (401, 403,
//                              404 or a redirect to sign-in); the page's CSS says so in its own words, or, on a part
//                              without any (data-stale-text, data-unread-text), stale.ts does: "Not updated since". A
//                              `poll:gone` event (detail.status) bubbles from the element when it is gone.
//   data-poll-state="loading"  set by the SERVER on an element whose content is only a placeholder (a page drawn
//                              before its data: the shell of Operations › Monitoring screen). It is asked for at once, not
//                              after its interval, and stays loading until its first answer with a body, which sets
//                              live once it is in place. Before that, a failure (a server error such as a 503, no
//                              answer, too slow) sets "unread" at once, not after two: there is no last picture to
//                              keep, and the page says the data cannot be read; it is asked again after the usual
//                              waits, never longer than 10 s while nothing is on the screen, and its request may
//                              take 35 s (a wall of 200 cards). A 204 ("nothing changed") is no answer for it
//                              either: unread, and its next address is not followed (the server answers an address
//                              without a token with a body); nor is a 200 whose body holds nothing to show (empty,
//                              or, for a merged element, no element with the key). Gone is gone, as above. Once the
//                              first answer is in place, the page goes to the element the address's #fragment names
//                              when it is in that answer (a link to a card), as the browser does on a page drawn
//                              whole.
//   `poll:now` event           asks at once; detail.url (optional) is the address to ask from now on. A person's
//                              asking, so it is use of the session; a timed request says it is a poll (X-Poll: 1),
//                              no use: a page left open idles out (7-G9, core.middleware.SessionTimeMiddleware)
//   `poll:watch` event         sent by an element with data-poll that came after the page (an island's part): it is asked
//                              for from then on
//   `poll:merged` event        sent by a merged element after each merge: detail.replaced ({old, node}), inserted,
//                              removed (what frontend/announce.ts reads a state's rise from)
//   data-poll-url="<url>"      on a link inside a polled element: a click asks that element for <url> at once (the
//                              state the link stands for, e.g. a card drawn in detail) and the address bar follows
//                              the link's href (history.replaceState); without the script the link navigates
//   data-scroll-end            a list that opens scrolled to its end and follows new rows while it is there
//   data-submit-on-enter       a textarea whose form is sent with Enter; Shift+Enter starts a new line
//   data-live="<url>"          a GET form whose results the server draws again as it is filled in: on a change (a
//                              check box or a choice at once, typing after a pause) the fragment at <url> with the
//                              form's values is asked for, a request still on its way is dropped, every
//                              [data-live-part="<name>"] of the answer replaces the page's part of that name, the
//                              answer's [data-error-for="<field>"] lists go under their fields (the others lose
//                              theirs), and the address follows the form (history.replaceState), so a link opens
//                              the same view. The fields are never replaced: focus and caret stay where they are.
//                              A field with data-autosubmit sends the form instead (the page is drawn anew);
//                              without the script the form is sent by its <noscript> button.
//                              With no answer (offline, a server error, more than 20 s) the results on the page are
//                              not of the form's values: it is asked again after `watch`'s waits (from 2 s, doubling, up
//                              to a minute; none while the page is hidden), and until an answer is in place the form
//                              carries data-live-state="late", as it does once an answer takes longer than 2 s. The
//                              page's CSS then dims the parts and hides what must not be acted on (the doses)
//   data-live-late             the server's words for that, inside the form, shown while it is late
//   data-live-delay="<ms>"     the pause after typing before asking (default 300)
// Nothing is asked before every module script of the page has run (DOMContentLoaded; see `begin`): an element watched
// earlier waits at the gate in `watch`, keeping a `poll:now` sent to it meanwhile.
// An element that leaves the page stops being asked for; a request takes at most 20 seconds (35 for a placeholder's).

import { letGo, watchHand } from './hand.js';
import { mark, signedOut } from './stale.js';

// How close to the end (px) a list must be to follow new rows.
const NEAR_END = 48;
// Answers after which asking again is pointless.
const GONE = new Set([401, 403, 404]);
// The header a timed poll is sent with: a poll is no use of the session (7-G9, core.middleware.SessionTimeMiddleware:
// a page left open idles out after the session's idle time; a wall's polls are use, the server's choice).
const POLL_HEADER = 'X-Poll';
// How long (ms) a request may take, and the longest wait (ms) after failures.
const TIMEOUT = 20000;
const SLOWEST = 60000;
// The same while a placeholder stands in the element (data-poll-state="loading"): the first answer is the whole of the
// data (a wall of 200 cards takes up to monitoring/tests/test_load.py's 30 s), and nothing is on the screen meanwhile.
const FIRST_TIMEOUT = 35000;
const FIRST_SLOWEST = 10000;
// A wait is its interval times 1 ± JITTER.
const JITTER = 0.1;
/** The wait (ms) before asking again after `failures` in a row: `interval`, doubled by each, `slowest` at most. */
const backoff = (interval: number, failures: number, slowest: number): number =>
  Math.min(interval * 2 ** failures, slowest) * (1 + JITTER * (Math.random() * 2 - 1));
// How long (ms) after an answer moved a steady element's links and buttons a press is still one at what stood there.
const AIMED = 500;
// How long (ms) an answer waits for a press to end, so that what is pressed is still there when it is let go (hand.ts).
const PRESSED = 3000;
// Failures in a row after which the element says it is stale.
const STALE_AFTER = 2;

type PollState = 'live' | 'stale' | 'gone' | 'unread';
// The state the server gives an element whose content is a placeholder until its first answer.
const LOADING = 'loading';

/** After an element's first answer: the element the address's #fragment names, when the answer brought it (a link to a
 *  card), is brought into view, as the browser does when the page is drawn whole. */
function reach(element: HTMLElement): void {
  const id = window.location.hash.slice(1);
  if (!id) return;
  let found: HTMLElement | null = null;
  try {
    found = document.getElementById(decodeURIComponent(id));
  } catch {
    return;   // a fragment that is not a valid escape names nothing
  }
  if (found && element.contains(found)) found.scrollIntoView();
}

function atEnd(list: HTMLElement): boolean {
  return list.scrollHeight - list.scrollTop - list.clientHeight < NEAR_END;
}

/** What a merge did: the children replaced (the old node and the new), inserted and removed. */
export interface Merged {
  replaced: { old: Element; node: Element }[];
  inserted: Element[];
  removed: Element[];
}

const TOKEN = 'input[name="csrfmiddlewaretoken"]';

/** Whether the page's element says what the answer's says. A form's token is new in every answer: the element that
 *  stays takes it, so a row with a button in it is not a new row every time. */
function same(old: Element, node: Element): boolean {
  const fresh = node.querySelectorAll(TOKEN);
  old.querySelectorAll(TOKEN).forEach((input, index) => {
    const value = fresh[index]?.getAttribute('value');
    if (value) input.setAttribute('value', value);
  });
  return old.outerHTML === node.outerHTML;
}

/** Replaces `container`'s keyed children by those of `html`: a child of the same key is kept when its markup is the
 *  same and replaced when it differs, a new key is inserted at its place in the answer, a child the answer lacks is removed (keyed or not).
 *  Null (nothing done) when an element of the answer has no key: the caller then replaces everything. */
function merge(container: HTMLElement, html: string, key: string): Merged | null {
  const template = document.createElement('template');
  template.innerHTML = html.trim();
  const incoming = Array.from(template.content.children) as HTMLElement[];
  if (incoming.some((node) => !node.hasAttribute(key))) return null;
  const done: Merged = { replaced: [], inserted: [], removed: [] };
  const active = document.activeElement instanceof HTMLElement && container.contains(document.activeElement) ? document.activeElement : null;
  const focused = active?.id ?? '';
  // without an id of its own: its child's key and which of the child's links and buttons it is (the line of state's)
  const child = focused ? null : active?.closest(`[${key}]`) ?? null;
  const [id, at] = [child?.getAttribute(key) ?? '', child ? Array.from(child.querySelectorAll(PRESSABLE)).indexOf(active as Element) : -1];
  mergeInto(container, incoming, key, done);
  if (focused && document.activeElement?.id !== focused) document.getElementById(focused)?.focus();
  else if (id && !active?.isConnected) {
    const again = Array.from(container.querySelectorAll<HTMLElement>(`[${key}]`)).find((each) => each.getAttribute(key) === id);
    const links = again ? Array.from(again.querySelectorAll<HTMLElement>(PRESSABLE)) : [];
    (links[at] ?? links[0] ?? again)?.focus({ preventScroll: true });
  }
  return done;
}

const PRESSABLE = 'a[href], button';

/** `merge` of one element's children, and of the rows ([data-poll-rows]) inside a child that stays; `done` is told. */
function mergeInto(container: Element, incoming: HTMLElement[], key: string, done: Merged): void {
  const current = new Map<string, HTMLElement>();
  const asked = new Set(incoming.map((node) => node.getAttribute(key)));
  for (const child of Array.from(container.children) as HTMLElement[]) {
    const id = child.getAttribute(key);
    if (id !== null && asked.has(id)) current.set(id, child);
    else {                       // first, so what stays is not moved past it: a moved element loses the focus
      child.remove();
      done.removed.push(child);
    }
  }
  const kept = new Set<Element>();
  incoming.forEach((node, index) => {
    const id = node.getAttribute(key) ?? '';
    const old = current.get(id);
    let target = node;
    if (old !== undefined) {
      const rows = old.querySelector('[data-poll-rows]');
      const answered = node.querySelector('[data-poll-rows]');
      if (old.hasAttribute('data-poll-keep') || same(old, node)) target = old;
      else if (rows && answered) {
        target = old;
        mergeInto(rows, Array.from(answered.children) as HTMLElement[], key, done);
      } else {
        old.replaceWith(node);
        done.replaced.push({ old, node });
      }
    } else {
      done.inserted.push(node);
    }
    kept.add(target);
    const here = container.children[index] ?? null;
    if (here !== target) container.insertBefore(target, here);
  });
  Array.from(container.children).forEach((child) => {
    if (!kept.has(child)) {
      child.remove();
      done.removed.push(child);
    }
  });
}

/** Where the links and the buttons of `element` stand on the screen, each with its place. */
const pressable = (element: HTMLElement): [Element, number][] =>
  Array.from(element.querySelectorAll(PRESSABLE), (each) => [each, each.getBoundingClientRect().top]);
const moved = (before: [Element, number][], after: [Element, number][]): boolean =>
  before.length !== after.length
  || before.some(([each, top], index) => after[index]?.[0] !== each || Math.abs(after[index][1] - top) > 1);

// The elements asked for, so one listener serves them all and a gone element is let go.
interface Watched { element: HTMLElement; refresh: () => Promise<void>; }
const watching = new Set<Watched>();
const stoppers = new WeakMap<HTMLElement, () => void>();
// The live forms' second try, asked when the page is shown again (`live`).
const retrying = new Set<() => void>();
let listening = false;

function shown(): void {
  if (document.visibilityState !== 'visible') return;
  retrying.forEach((again) => again());
  watching.forEach((each) => {
    if (each.element.isConnected) void each.refresh();
    else watching.delete(each);
  });
}

/** The page's one listener for being shown again, for the polls and the live forms. */
function listen(): void {
  if (listening) return;
  document.addEventListener('visibilitychange', shown);
  watchHand();
  listening = true;
}

// The start-up gate (`begin` below): an element watched before every module script of the page has run is held, with
// whether a `poll:now` asked for it meanwhile (its address, if one came, is already its data-poll), and starts then.
let begun = false;
interface Held { asked: boolean; onNow: (event: Event) => void; started: (() => void) | null; }
const held = new Map<HTMLElement, Held>();

/** Starts asking for the fragment of `element` (data-poll, data-poll-every, and the attributes above); returns the
 *  function that stops it. An element asked for already is not asked for twice. Before the page's scripts have all
 *  run, the element waits for them (`begin`); the function returned stops it before and after it starts. */
export function watch(element: HTMLElement): () => void {
  const already = stoppers.get(element);
  if (already) return already;
  if (begun) return start(element);
  const waiting: Held = {
    asked: false,
    onNow: (event) => {
      const next = (event as CustomEvent<{ url?: string } | null>).detail?.url;
      if (next) element.dataset.poll = next;
      waiting.asked = true;
    },
    started: null,
  };
  const stop = (): void => {
    if (waiting.started) {
      waiting.started();
      return;
    }
    element.removeEventListener('poll:now', waiting.onNow);
    held.delete(element);
    if (stoppers.get(element) === stop) stoppers.delete(element);
  };
  element.addEventListener('poll:now', waiting.onNow);
  held.set(element, waiting);
  stoppers.set(element, stop);
  return stop;
}

function start(element: HTMLElement): () => void {
  let url = element.dataset.poll ?? '';
  const seconds = Number(element.dataset.pollEvery);
  if (!url || !(seconds > 0)) return () => undefined;
  const append = element.hasAttribute('data-poll-append');
  const mergeBy = element.dataset.pollMerge ?? '';
  const skipSame = element.hasAttribute('data-poll-skip-same');
  const staleAfter = Number(element.dataset.pollStaleAfter) >= 1 ? Number(element.dataset.pollStaleAfter) : STALE_AFTER;
  const ifShown = element.hasAttribute('data-poll-if-shown');
  const steady = element.hasAttribute('data-poll-steady');
  const dropped = new WeakSet<AbortController>();
  let running: AbortController | null = null;
  let failures = 0;
  let timer = 0;
  let last = '';
  let stopped = false;
  // Whether the element holds an answer yet: not while the server's placeholder stands in it.
  let filled = element.dataset.pollState !== LOADING;

  let movedAt = -AIMED;
  const press = (event: MouseEvent): void => {
    if (event.detail === 0 || performance.now() - movedAt >= AIMED) return;    // (0: a key pressed it, not a finger)
    event.preventDefault();
    event.stopImmediatePropagation();
  };
  if (steady) element.addEventListener('click', press, true);

  let answered = new Date();     // when what it shows was last the server's: the page itself, then each answer
  const state = (value: PollState): void => {
    if (value === 'live') answered = new Date();
    element.dataset.pollState = value;
    mark(element, value, answered);
  };
  const failed = (): void => {
    failures += 1;   // the next wait is longer
    if (!filled) state('unread');
    else if (failures >= staleAfter) state('stale');
  };
  const schedule = (): void => {
    window.clearTimeout(timer);
    if (stopped) return;
    const wait = backoff(seconds * 1000, failures, filled ? Math.max(SLOWEST, seconds * 1000) : FIRST_SLOWEST);
    timer = window.setTimeout(() => { void refresh(); }, wait);
  };
  const stop = (): void => {
    stopped = true;
    window.clearTimeout(timer);
    running?.abort();
    element.removeEventListener('click', press, true);
    watching.delete(entry);
    stoppers.delete(element);
  };
  const gone = (status: number, signedIn: boolean): void => {
    stop();
    state('gone');
    if (!signedIn) signedOut();
    element.dispatchEvent(new CustomEvent('poll:gone', { bubbles: true, detail: { status } }));
  };
  /** Whether an answer holds something to show in the placeholder's place: for a merged element an element with the
   *  key, else anything at all. */
  const shows = (html: string): boolean => {
    if (!mergeBy) return html.trim() !== '';
    const template = document.createElement('template');
    template.innerHTML = html;
    return template.content.querySelector(`[${mergeBy}]`) !== null;
  };
  const apply = (html: string): void => {
    if (append) {
      const follow = atEnd(element);
      element.insertAdjacentHTML('beforeend', html);
      if (follow) element.scrollTop = element.scrollHeight;
    } else if (mergeBy) {
      const before = steady ? pressable(element) : [];
      const done = merge(element, html, mergeBy);
      if (done === null) element.innerHTML = html.trim();
      else element.dispatchEvent(new CustomEvent<Merged>('poll:merged', { bubbles: true, detail: done }));
      if (steady && moved(before, pressable(element))) movedAt = performance.now();
    } else if (!(skipSame && html === last)) {
      element.innerHTML = html.trim();
    }
    last = html;
  };

  /** Where to ask next, as the answer says; nowhere when it says that it was the last. */
  const next = (response: Response): void => {
    url = response.headers.get('X-Poll-Next') ?? url;
    if (url === '') stop();
  };

  /** Asks the element's address. `asked`: a person asked for it (`poll:now`: a click, a pane opened), which is use of
   *  the session; a timed poll says it is one (X-Poll), so a page left open idles out (core.middleware, 7-G9). */
  async function refresh(asked = false): Promise<void> {
    if (stopped) return;
    if (!element.isConnected) {
      stop();
      return;
    }
    if (running || document.visibilityState !== 'visible') return;
    if (ifShown && element.getClientRects().length === 0) {   // not drawn: nobody reads it; asked again on the next tick
      schedule();
      return;
    }
    const request = new AbortController();
    running = request;
    const timeout = window.setTimeout(() => request.abort(), filled ? TIMEOUT : FIRST_TIMEOUT);
    try {
      const response = await fetch(url, {
        credentials: 'same-origin', signal: request.signal, headers: asked ? {} : { [POLL_HEADER]: '1' },
      });
      if (response.redirected || GONE.has(response.status)) {
        gone(response.status, !response.redirected && response.status !== 401);
        return;
      }
      if (!response.ok || (!filled && response.status === 204)) {   // a server error: asked again, after a longer wait
        failed();
        return;
      }
      if (!filled) {
        const html = await response.text();
        if (dropped.has(request)) return;
        if (!shows(html)) {   // nothing to put in the placeholder's place: no answer
          failed();
          return;
        }
        next(response);
        failures = 0;
        apply(html);
        filled = true;     // the first answer is in place: live from now on (frontend/announce.ts says nothing of it)
        state('live');
        reach(element);
        return;
      }
      // the rows are read whole before the address moves past them: an answer cut off on the way is asked for again (UI-4)
      const html = response.status === 204 ? null : await response.text();
      if (html !== null) await letGo(PRESSED);
      if (dropped.has(request)) return;   // asked meanwhile for another address (`poll:now`), which stays
      next(response);
      failures = 0;
      state('live');
      if (html !== null) apply(html);
    } catch {
      if (!dropped.has(request)) failed();   // offline, or too slow
    } finally {
      window.clearTimeout(timeout);
      if (running === request) running = null;
      schedule();
    }
  }

  const entry: Watched = { element, refresh };
  element.addEventListener('poll:now', (event) => {
    if (stopped) return;
    const next = (event as CustomEvent<{ url?: string } | null>).detail?.url;
    if (next) {
      url = next;
      last = '';
    }
    if (running) {
      dropped.add(running);
      running.abort();
      running = null;
    }
    void refresh(true);
  });
  watching.add(entry);
  stoppers.set(element, stop);
  listen();
  if (filled) {
    state('live');
    schedule();
  } else {
    void refresh();   // a placeholder: its data at once (a hidden page asks when it is shown, `shown`)
  }
  return stop;
}

function sendOnEnter(area: HTMLTextAreaElement): void {
  area.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (area.value.trim()) area.form?.requestSubmit();
  });
}

// ---- live forms --------------------------------------------------------------------------------------------
const TYPING_PAUSE = 300;
// How long (ms) a changed form waits for its results before the page says the ones it shows are of the values before;
// also the first wait before asking again after a failure.
const LATE_AFTER = 2000;

/** The form's values as an address's query: what the form would send (empty fields and all). */
function queryOf(form: HTMLFormElement): string {
  const query = new URLSearchParams();
  for (const [name, value] of new FormData(form)) {
    if (typeof value === 'string') query.append(name, value);
  }
  return query.toString();
}

/** Each [data-live-part] of the answer replaces the page's part of the same name; focus inside one stays on
 *  the element of the same id. */
function swapParts(answer: DocumentFragment): void {
  answer.querySelectorAll<HTMLElement>('[data-live-part]').forEach((part) => {
    const current = document.querySelector(`[data-live-part="${CSS.escape(part.dataset.livePart ?? '')}"]`);
    if (!current) return;
    const focused = document.activeElement instanceof HTMLElement && current.contains(document.activeElement)
      ? document.activeElement.id : '';
    current.replaceWith(part);
    if (focused) document.getElementById(focused)?.focus();
  });
}

/** The answer's error lists go under their fields; a field without one loses its own. */
function showErrors(form: HTMLFormElement, answer: DocumentFragment): void {
  const lists = new Map<string, HTMLElement>();
  answer.querySelectorAll<HTMLElement>('[data-error-for]').forEach((list) => {
    lists.set(list.dataset.errorFor ?? '', list);
  });
  form.querySelectorAll<HTMLElement>('.field').forEach((box) => {
    const field = box.querySelector<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>(
      'input[name], select[name], textarea[name]');
    if (!field) return;
    const list = lists.get(field.name);
    box.classList.toggle('has-error', list !== undefined);
    box.querySelectorAll('input, select, textarea').forEach((input) => {
      if (list) input.setAttribute('aria-invalid', 'true');
      else input.removeAttribute('aria-invalid');
    });
    box.querySelectorAll('.errorlist').forEach((old) => old.remove());
    if (list) box.append(list);
  });
}

function live(form: HTMLFormElement): void {
  const url = form.dataset.live ?? '';
  if (!url) return;
  const pause = Number(form.dataset.liveDelay) || TYPING_PAUSE;
  const page = new URL(form.getAttribute('action') ?? '', window.location.href);
  let timer = 0;
  let pending: AbortController | null = null;
  let failures = 0;
  // Runs from the first change without an answer, whatever is typed meanwhile; 0 while the results are the form's.
  let lateTimer = 0;

  /** Whether the results shown are of other values than the form's: said, dimmed, and the doses gone (the page's CSS). */
  const late = (is: boolean): void => {
    window.clearTimeout(lateTimer);
    if (!is) lateTimer = 0;
    if (is) form.dataset.liveState = 'late';
    else delete form.dataset.liveState;
    form.querySelectorAll<HTMLElement>('[data-live-late]').forEach((words) => { words.hidden = !is; });
  };
  const failed = (): void => {
    late(true);
    failures += 1;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => { void refresh(); }, backoff(LATE_AFTER, failures - 1, SLOWEST));
  };

  const refresh = async (): Promise<void> => {
    window.clearTimeout(timer);
    if (document.visibilityState !== 'visible' && failures) return;   // asked when the page is shown again
    pending?.abort();
    const request = new AbortController();
    pending = request;
    if (!lateTimer) lateTimer = window.setTimeout(() => { late(true); }, LATE_AFTER);
    const timeout = window.setTimeout(() => request.abort(), TIMEOUT);
    const query = queryOf(form);
    form.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(`${url}?${query}`, { credentials: 'same-origin', signal: request.signal });
      if (response.redirected || GONE.has(response.status)) {
        window.location.assign(`${page.pathname}?${query}`);   // signed out or no longer allowed: the page says so
        return;
      }
      if (!response.ok) {
        if (pending === request) failed();
        return;
      }
      const template = document.createElement('template');
      template.innerHTML = await response.text();
      await letGo(PRESSED);
      if (pending !== request) return;   // a newer request took over
      swapParts(template.content);
      showErrors(form, template.content);
      window.history.replaceState(window.history.state, '', `${page.pathname}?${query}`);
      failures = 0;
      late(false);
    } catch {
      if (pending === request) failed();   // offline or too slow; not one dropped for a newer request
    } finally {
      window.clearTimeout(timeout);
      if (pending === request) {
        pending = null;
        form.removeAttribute('aria-busy');
      }
    }
  };

  const typed = (target: EventTarget | null): boolean =>
    (target instanceof HTMLInputElement && !['checkbox', 'radio'].includes(target.type)) ||
    target instanceof HTMLTextAreaElement;

  form.addEventListener('input', (event) => {
    if (!typed(event.target)) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(() => { void refresh(); }, pause);
  });
  form.addEventListener('change', (event) => {
    const field = event.target;
    if (field instanceof Element && field.matches('[data-autosubmit]')) return;   // it sends the form itself
    void refresh();
  });
  // back on the page, or back on the network: at once, not after the wait
  const again = (): void => { if (failures && document.visibilityState === 'visible') void refresh(); };
  retrying.add(again);
  listen();
  window.addEventListener('online', again);
}

document.addEventListener('poll:watch', (event) => {
  if (event.target instanceof HTMLElement) watch(event.target);
});
document.addEventListener('click', (event) => {
  const link = (event.target as Element).closest<HTMLAnchorElement>('a[data-poll-url]');
  const polled = link?.closest<HTMLElement>('[data-poll]');
  if (!link || !polled || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  polled.dispatchEvent(new CustomEvent('poll:now', { detail: { url: link.dataset.pollUrl } }));
  window.history.replaceState(window.history.state, '', link.href);
});
/** The page's polled parts, lists and forms start once every module script of the page has run, never earlier: a
 *  script that listens to them (frontend/announce.ts) is in place before the first answer, whatever order the page
 *  loads its scripts in, and an element another script watched meanwhile (windows.ts, a pane the server drew) waited
 *  at the gate in `watch`, a `poll:now` sent to it (a click on a data-poll-url link, windows.ts following the pane)
 *  kept. A module script the page names runs after parsing (readyState is already "interactive") and before
 *  DOMContentLoaded, which waits for all of them; so this runs on DOMContentLoaded, with `load` as the fallback for a
 *  script added after it, and at once on a page that has finished loading. */
function begin(): void {
  if (begun) return;
  begun = true;
  held.forEach((waiting, element) => {
    element.removeEventListener('poll:now', waiting.onNow);
    stoppers.delete(element);
    const placeholder = element.dataset.pollState === LOADING;   // asked for at once by `start` anyway
    waiting.started = start(element);
    if (waiting.asked && !placeholder) element.dispatchEvent(new CustomEvent('poll:now'));
  });
  held.clear();
  document.querySelectorAll<HTMLElement>('[data-scroll-end]').forEach((list) => { list.scrollTop = list.scrollHeight; });
  document.querySelectorAll<HTMLTextAreaElement>('textarea[data-submit-on-enter]').forEach(sendOnEnter);
  document.querySelectorAll<HTMLFormElement>('form[data-live]').forEach(live);
}
// Every polled part the page was drawn with is watched now, so it waits at the gate from the first moment: a `poll:now`
// sent to it before the start (a click on a data-poll-url link, windows.ts following the pane) is kept, and one stopped
// before the start is never started by a later scan.
document.querySelectorAll<HTMLElement>('[data-poll]').forEach((element) => { watch(element); });
if (document.readyState === 'complete') {
  begin();
} else {
  document.addEventListener('DOMContentLoaded', begin, { once: true });
  window.addEventListener('load', begin, { once: true });
}
