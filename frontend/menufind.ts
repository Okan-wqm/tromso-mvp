// The menu's search (templates/app_base.html, data-menu-find): every line the person may open, of every panel, found by its name, by
// where it stands and by the everyday words the server knows it by (config/menu_words.py: "dead fish" finds Production units). The
// lines are asked for once, the first time somebody searches, and are the server's answer to what the person may open
// (core/navigation.py find_lines): nothing else is ever offered. When they do not come, the lines drawn in the menu are searched
// and it says so. Ctrl+K anywhere (never a letter alone: WCAG 2.1.4) puts the person in the box; the arrows go through what is found, Enter opens the
// first, Esc leaves.
import { label, required } from './dom.js';

export interface Line { label: string; url: string; place: string; words: string }
export interface Found { line: Line; word: string }

const LETTERS: Record<string, string> = { ı: 'i', ø: 'o', æ: 'ae', å: 'a', ß: 'ss', đ: 'd' };

/** The letters a search compares: small, without their marks, so "olum" finds "Ölüm" and "for" finds "Fôr". */
export function plain(text: string): string {
  return text.replace(/İ/g, 'i').toLowerCase().normalize('NFD').replace(/\p{M}/gu, '').replace(/[ıøæåßđ]/g, (each) => LETTERS[each] ?? each)
    .replace(/\s+/g, ' ').trim();
}

/** What `query` finds, the best first: a name that begins with the very word, one that begins with its letters, a later word
 *  of a name, a name that holds it, an everyday word (`word` then says which), the place. Every word of the query must be somewhere in the line. */
export function search(lines: Line[], query: string): Found[] {
  const asked = plain(query);
  if (asked === '') return [];
  const parts = asked.split(' ');
  const ranked = lines.flatMap((line, at) => {
    const name = plain(line.label);
    const words = line.words.split(',').map((each) => each.trim()).filter(Boolean);
    const everything = [name, ...words.map(plain), plain(line.place)].join(' ');
    if (!parts.every((part) => everything.includes(part))) return [];
    const word = words.find((each) => plain(each).startsWith(asked)) ?? words.find((each) => plain(each).includes(asked))
      ?? words.find((each) => parts.some((part) => plain(each).includes(part) && !name.includes(part))) ?? '';
    const rank = `${name} `.startsWith(`${asked} `) ? 0 : name.startsWith(asked) ? 1 : name.includes(` ${asked}`) ? 2
      : name.includes(asked) ? 3 : word && plain(word).startsWith(asked) ? 4 : word ? 5 : 6;
    return [{ line, word: rank < 4 || parts.every((part) => name.includes(part)) ? '' : word, rank, at }];
  });
  return ranked.sort((a, b) => a.rank - b.rank || a.at - b.at).map(({ line, word }) => ({ line, word }));
}

/** Binds the search of `rail`; `show` and `leave` open and close the menu round it where it is not in sight (shell.ts). */
export function bindFind(rail: HTMLElement, show: () => void, leave: () => void): void {
  const box = rail.querySelector<HTMLElement>('[data-menu-find]');
  if (!box) return;
  const input = required<HTMLInputElement>(box, 'input');
  const said = required<HTMLElement>(box, '[data-find-said]');
  const list = required<HTMLElement>(rail, '.rail-found');
  const menu = required<HTMLElement>(rail, '.rail-nav');
  let lines: Line[] | null = null;
  let onlyHere = false;
  let asking: Promise<void> | null = null;
  box.hidden = false;

  const here = (): Line[] => Array.from(menu.querySelectorAll<HTMLAnchorElement>('a.rail-link'), (link) => ({
    label: link.querySelector('.rail-label')?.textContent ?? '', url: link.getAttribute('href') ?? '', place: '', words: '' }));

  async function ask(): Promise<void> {
    try {
      const answer = await fetch(box?.dataset.menuFind ?? '', { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(8000) });
      if (!answer.ok || answer.redirected) throw new Error(String(answer.status));
      lines = ((await answer.json()) as { lines: Line[] }).lines;
      onlyHere = false;
    } catch {
      lines = null;                        // asked again at the next letter: the network may be back
      onlyHere = true;
    }
    asking = null;
    draw();
  }

  function draw(): void {
    const asked = input.value.trim() !== '';
    list.hidden = !asked;
    menu.hidden = asked;
    list.replaceChildren();
    if (!asked) { said.textContent = ''; return; }
    const found = search(lines ?? here(), input.value);
    for (const { line, word } of found) {
      const link = document.createElement('a');
      link.className = 'rail-found-line';
      link.href = line.url;
      const name = document.createElement('span');
      name.textContent = line.label;
      link.append(name);
      const under = [line.place, word && `“${word}”`].filter(Boolean).join(' · ');
      if (under) {
        const place = document.createElement('small');
        place.textContent = under;
        link.append(place);
      }
      list.append(link);
    }
    const notes = [found.length === 0 && asking === null ? label(box as HTMLElement, 'none') : '', onlyHere ? label(box as HTMLElement, 'onlyHere') : ''].filter(Boolean);
    for (const note of notes) {
      const text = document.createElement('p');
      text.className = 'rail-found-note';
      text.textContent = note;
      list.append(text);
    }
    said.textContent = [found.length === 0 ? '' : found.length === 1 ? label(box as HTMLElement, 'foundOne') : label(box as HTMLElement, 'found').replace('#', String(found.length)), ...notes].filter(Boolean).join(' ');
  }

  function start(): void {
    show();
    input.focus();
    input.select();
  }

  input.addEventListener('focus', () => { if (lines === null && asking === null) asking = ask(); });
  input.addEventListener('input', () => {
    if (lines === null && asking === null) asking = ask();
    draw();
  });
  box.querySelector('.rail-find-open')?.addEventListener('click', start);
  rail.addEventListener('keydown', (event) => {
    const links = [...list.querySelectorAll<HTMLAnchorElement>('a')];
    const at = links.indexOf(document.activeElement as HTMLAnchorElement);
    if (document.activeElement !== input && at < 0) return;
    if (event.key === 'ArrowDown' && links.length) links[Math.min(at + 1, links.length - 1)]?.focus();
    else if (event.key === 'ArrowUp' && at >= 0) (links[at - 1] ?? input).focus();
    else if (event.key === 'Enter' && at < 0 && links[0]) links[0].click();
    else if (event.key === 'Escape') {
      const empty = input.value === '';
      input.value = '';
      draw();
      if (empty) { input.blur(); leave(); } else input.focus();
    } else return;
    event.preventDefault();
    event.stopPropagation();
  });
  rail.addEventListener('focusout', (event) => {
    if (!rail.contains(event.relatedTarget as Node | null) && input.value === '') leave();
  });
  document.addEventListener('keydown', (event) => {
    const asked = event.key.toLowerCase() === 'k' && (event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey;
    if (!asked || event.defaultPrevented || document.querySelector('dialog[open]')) return;
    event.preventDefault();
    start();
  });
}
