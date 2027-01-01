// A form the page sends itself, and stays for (FIELD, point 1: the network is cut before, during or after Save): one way for
// the classic dialog and the pages of both looks (components.ts), the island's forms (islands/ui/Field.tsx) and a form's
// draft (redraw.ts). A form the browser sends leaves the page at once: without a network the browser's own error page stood
// where the form had been, what was typed was gone, and nothing said whether it was saved. Here the page is left only when
// the server has said where to go next; until then the form stands as it was typed:
//   - the header X-Stay asks the server for that: a redirect comes as an answer with the address in X-Go-To
//     (core.middleware.StayMiddleware), so the page it leads to is asked for once, with its messages;
//   - no network at all: it is said that it is not saved;
//   - no answer, or a server that broke: it is said that it may have been saved. A form that carries the key of its first
//     sending (entry_key, token) or its record's version can be sent again: the server records it once;
//   - the sign-in page: the person signs in beside it and saves again;
//   - "not saved" because someone signed in since (X-Not-Saved): said, with the page's forms ready to be sent as the person
//     signed in now. Nothing is ever sent again by itself: it may be another person;
//   - refused in any other way: the server's words, above the buttons.
import { label, required, SAID } from './dom.js';
import { heldLinks } from './link-list.js';

const SAVE_WAIT = 60_000;       // ms a sending may take before it counts as unanswered
const UPLOAD_WAIT = 600_000;    // the same with a file, on a slow network

/** A text the server translated for both looks (templates/app_base.html). */
export const word = (key: string): string => label(required<HTMLElement>(document, '#modal'), key);

export interface Answer { response: Response; text: string }
/** What a form says about itself: the text's key, or a text of the server's; the lines under it; a page to open beside this
 * one; the way to ask once more. */
export interface Note { key: string; text?: string; lines?: string[]; link?: { href: string; key: string }; again?: () => void }

/** How a sending ended: a page of the server's, an address to go to, or why the form stays. */
export type Ended = { how: 'page'; answer: Answer } | { how: 'go'; url: string } | { how: 'lost'; offline: boolean } | { how: 'refused'; note: Note };

const isSignIn = (url: string): boolean => new URL(url, document.baseURI).pathname.startsWith('/accounts/login');

// The form token of whoever signed in since the page was opened, once the person was told so: the page's forms carry the one of
// before (an island draws its own again at any time, so the fields alone would not hold it).
let token: string | null = null;

/** The words of a page of the server's that is not the form: what it says is wrong, else its heading. */
function wordsOf(page: Document): string {
  const main = page.querySelector('main') ?? page.body;
  const said = main.querySelector('[data-not-saved]') ?? main.querySelector('.flash-error, .form-error') ?? main.querySelector('h1, h2');
  return said?.textContent?.replace(/\s+/g, ' ').trim() ?? '';
}

/** Sends `body` to the form's address and waits for what comes of it. */
export async function send(form: HTMLFormElement, body: FormData, { headers = {}, signal, wait }: {
  headers?: Record<string, string>; signal?: AbortSignal; wait?: number } = {}): Promise<Ended> {
  if (token !== null && body.has('csrfmiddlewaretoken')) body.set('csrfmiddlewaretoken', token);
  const stop = new AbortController();
  signal?.addEventListener('abort', () => stop.abort());
  const hasFile = [...body.values()].some((value) => value instanceof File && value.size > 0);
  const late = window.setTimeout(() => stop.abort(), wait ?? (hasFile ? UPLOAD_WAIT : SAVE_WAIT));
  const offline = !navigator.onLine;      // no network at all: when nothing is answered, nothing was sent
  let answer: Answer;
  try {
    // the attributes: a field of the form may be named "action"
    const response = await fetch(new URL(form.getAttribute('action') ?? '', document.baseURI), { method: 'POST', body,
      credentials: 'same-origin', headers: { ...headers, 'X-Stay': '1' }, signal: stop.signal });
    answer = { response, text: await response.text() };
  } catch {
    return { how: 'lost', offline };      // no connection, or its time is up
  } finally {
    window.clearTimeout(late);
  }
  const { response, text } = answer;
  if (response.status >= 500) return { how: 'lost', offline: false };
  const next = response.headers.get('X-Go-To') ?? (response.redirected ? response.url : null);
  if (next !== null && isSignIn(next)) {
    return { how: 'refused', note: { key: 'signedout', link: { href: new URL(next, document.baseURI).pathname, key: 'signin' } } };
  }
  if (next !== null) return { how: 'go', url: next };
  if (response.status >= 400 && response.status !== 422) {
    const page = new DOMParser().parseFromString(text, 'text/html');
    const fresh = response.headers.get('X-CSRFToken');
    if (response.headers.has('X-Not-Saved') && fresh) {
      token = fresh;
      document.querySelectorAll<HTMLInputElement>('input[name="csrfmiddlewaretoken"]').forEach((input) => { input.value = fresh; });
      return { how: 'refused', note: { key: 'notsaved', text: wordsOf(page) } };
    }
    if (response.status === 403) return { how: 'refused', note: { key: 'forbidden' } };
    const words = wordsOf(page);
    return { how: 'refused', note: { key: 'refused', ...(words ? { lines: [words] } : {}) } };
  }
  return { how: 'page', answer };
}

/** What a form says when its sending came to nothing: the server's reason, or that no answer came. A form with the key of its
 * first sending, or with its record's version, is recorded once however often it is sent; of any other the person looks
 * first. */
export function noteOf(ended: Ended, form: HTMLFormElement): Note {
  if (ended.how === 'refused') return ended.note;
  if (ended.how === 'lost' && ended.offline) return { key: 'offline' };
  return { key: form.querySelector('input[name="entry_key"], input[name="token"], input[name="version"]') ? 'resend' : 'unsaved' };
}

// Forms with something entered that is not saved carry data-typed: leaving the page is asked about first, by the browser.
export const TYPED = 'form[data-typed]';
const ask = (event: BeforeUnloadEvent): void => { if (document.querySelector(TYPED)) event.preventDefault(); };

/** Something was entered in `form`, by typing (components.ts, `initLeaving`) or by a press that changes what it holds (the card
 * designer's add, move, undo). */
export function entered(form: HTMLFormElement): void {
  form.dataset.typed = '';
  window.addEventListener('beforeunload', ask);     // only now: a page with it is not kept for Back by every browser
}

/** Leaves for the page the server named. What was entered in another form of this page is asked about first by the browser:
 * the person may stay, and the form is open again (`stayed`). */
export function go(url: string, form: HTMLFormElement, stayed: () => void): void {
  const to = new URL(url, document.baseURI);
  delete form.dataset.typed;
  if (document.querySelector(TYPED)) window.setTimeout(stayed, 3000);
  if (to.hash && to.href.split('#')[0] === window.location.href.split('#')[0]) {
    // the same page at another place of it is only scrolled to: it is loaded again, and what was sent is not kept in it
    form.reset();
    window.history.replaceState(null, '', to.href);
    window.location.reload();
  } else {
    window.location.assign(to.href);
  }
}

/** The messages of a page the server answered with, in the place of this page's: after the lines that say the page is old
 * (stale.ts), which stay as they are and stand where the messages do, over a panel too (panel.ts). */
export function showMessages(page: Document): void {
  const own = (root: ParentNode): Element[] => [...root.querySelectorAll(`${SAID}:not(#page-old)`)];
  own(document).forEach((each) => each.remove());
  const said = own(page).map((each) => document.importNode(each, true));
  const old = document.getElementById('page-old');
  if (old) old.after(...said);
  else document.querySelector('main')?.prepend(...said);
}

/** What a form holds that no page of the server's brings back, and how it is put into the same fields of the form drawn
 * since: the files chosen, but not in a field the server says is wrong, and the links held back (link-list.ts). */
export function unsentOf(form: HTMLFormElement): (drawn: HTMLFormElement) => void {
  const files = new Map([...form.querySelectorAll<HTMLInputElement>('input[type="file"]')]
    .flatMap((input) => (input.name && input.files?.length ? [[input.name, input.files] as const] : [])));
  const links = heldLinks(form);
  return (drawn) => {
    for (const input of drawn.querySelectorAll<HTMLInputElement>('input[type="file"]')) {
      const chosen = files.get(input.name);
      if (chosen && !input.closest('.has-error') && input.getAttribute('aria-invalid') !== 'true') input.files = chosen;
    }
    links(drawn);
  };
}

/** Closes a form while it is out, so that what is shown is what is saved, and gives what opens it again. */
export function shut(form: HTMLFormElement, button: HTMLElement | null): () => void {
  const parts = [...form.children].flatMap((part) => (part.matches('.form-actions, .form-notes') ? []
    : button && part.contains(button) ? [...part.querySelectorAll('input, select, textarea')] : [part]))
    .filter((part): part is HTMLElement => part instanceof HTMLElement && !part.inert && part !== button);
  const buttons = [...form.querySelectorAll<HTMLButtonElement>('button:not([type="button"]):enabled')];
  parts.forEach((part) => { part.inert = true; });
  buttons.forEach((each) => { each.disabled = true; });
  button?.setAttribute('aria-busy', 'true');
  form.dataset.saving = '';
  return () => {
    parts.forEach((part) => { part.inert = false; });
    buttons.forEach((each) => { each.disabled = false; });
    button?.removeAttribute('aria-busy');
    delete form.dataset.saving;
    if (document.activeElement === document.body) button?.focus({ preventScroll: true });
  };
}
