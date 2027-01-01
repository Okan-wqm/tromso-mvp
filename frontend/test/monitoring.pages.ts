// Operations › Monitoring screen in the new look in a real browser (Playwright on the machine's own Chrome or Edge, as the other
// page tests), on the pages the real views printed in the test run's database from THE test world (core/test_world.py
// `world` and `monitoring_world`: a unit in every state a card can be in), kept in .build/monitor-pages by
// monitoring/tests/test_next_pages.py (never a recording of a real database: the repository is public). Each page is the
// SHELL the server prints (no card, "Loading the cards…"), served under the product's Content-Security-Policy with the
// nonce it was printed with, with every sheet and script it names; its polls (frontend/poll.ts: the start-up gate, the
// merge by key) are answered with the fragments the same views printed, and the strip with its own. Run by
// `npm run test:pages` after the Django tests (CI's Django job); missing pages fail it, never skip it. It holds:
//   - every screen (Small, Simple, Detailed, Big, a board of Operator view cards) at 1440, 1920 and 390 px, the Small and
//     the Simple cards (every unit's default) in English, Norwegian and Turkish, the others in English: the cards come
//     with the first poll; every card has its link to Tank › Water; every state's glyph is drawn (a mask of the icon
//     set) and its word is there; no CSP violation, no critical or serious axe finding, every card text at 4.5:1 on
//     what it stands on, nothing scrolls sideways;
//   - the Big screen in English, Norwegian and Turkish: the design's Big card (its head over a hairline, its values and
//     its water's tiles, the chart's frame, the boxes, an empty unit's cells), nothing of a tile cut or out of
//     its place, its text at 4.5:1 in the six themes;
//   - the pane: the Big card of the unit gone into, filled by its own poll, with its own link to the water, the design's
//     Big card, standing BESIDE the cards (never above them) at 1440 and 1920 px, its Close a 44 px target;
//   - the wall of Small cards at 1920x1080 and 3840x2160: one screen, nothing scrolls, no card text under 11 px, nothing
//     over the band, a card's state word or the wall's buttons (the toolbar is its two buttons);
//   - polling and the announcer in the new look: a card that gets worse is said ("TW-01 is now Critical."), a failed
//     poll marks the grid not updated, the next answer says "Updated again."; a first answer that fails says the
//     cards cannot be read, and the cards come when the server answers again.
// With SHOTS=<folder> it writes the screenshots.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { watchCsp } from './checks.js';
import { policy } from './csp.js';
import { legibleUnit } from '../wall/slots.js';

const PAGES = resolve('.build/monitor-pages');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
const LANGUAGES = ['en', 'nb', 'tr'] as const;

interface Answer { status: number; next: string }
interface Screen { page: Answer; cards: Answer; worse?: Answer; pane?: Answer; nonce: string; lang: string }

// What the stub answers with now: the screen whose page was asked last, and how the grid's polls are answered.
let current = 'small-en';
let mode: 'cards' | 'worse' | 'fail' = 'cards';
// When set, the stub answers static/css/glyphs.css with a 404 (a sheet that did not load).
let noGlyphs = false;

/** A kept answer; '' when there is none (the stub then answers 404, as the server does for a pane that is gone). */
function read(name: string): string {
  const file = join(PAGES, `${name}.html`);
  return existsSync(file) ? readFileSync(file, 'utf8') : '';
}

/** The critical and serious axe findings, each with the elements it found (axe-core served from `origin`/axe.js). */
async function axeFindings(tab: Page, origin: string): Promise<string[]> {
  await tab.addScriptTag({ url: `${origin}/axe.js` });
  return tab.evaluate(async () => {
    const axe = (window as unknown as { axe: { run: (context: unknown, options: unknown) => Promise<{ violations: { id: string; impact: string; nodes: { target: string[] }[] }[] }> } }).axe;
    const result = await axe.run(document, { resultTypes: ['violations'] });
    return result.violations.filter((v) => v.impact === 'critical' || v.impact === 'serious')
      .map((v) => `${v.id}: ${v.nodes.map((node) => node.target.join(' ')).slice(0, 4).join(' | ')}`);
  });
}

/** What reaches past the right edge of the window (the elements, outermost first): [] when nothing does. */
function sideways(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const past: string[] = [];
    for (const element of document.querySelectorAll<HTMLElement>('body *')) {
      const box = element.getBoundingClientRect();
      if (box.right <= document.documentElement.clientWidth + 1 || box.width === 0) continue;
      if (element.parentElement && element.parentElement.getBoundingClientRect().right > document.documentElement.clientWidth + 1
          && element.parentElement !== document.body) continue;
      past.push(`${element.tagName.toLowerCase()}.${String(element.className).split(' ').slice(0, 3).join('.')} to ${Math.round(box.right)}`);
    }
    return past.slice(0, 8);
  });
}

function serve(index: Record<string, Screen>): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const screen = index[current];
    const headers = { 'Content-Security-Policy': policy(screen?.nonce ?? '') };
    const page = /^\/page\/([\w-]+)$/.exec(url.pathname);
    const html = (body: string, extra: Record<string, string> = {}): void => {
      response.writeHead(200, { ...headers, 'Content-Type': 'text/html; charset=utf-8', ...extra }).end(body);
    };
    if (page) {
      current = page[1] ?? '';
      const found = index[current];
      if (!found) return void response.writeHead(404, headers).end();
      response.writeHead(200, { 'Content-Security-Policy': policy(found.nonce), 'Content-Type': 'text/html; charset=utf-8' })
        .end(read(`page-${current}`));
      return;
    }
    const next = { 'X-Poll-Next': `${url.pathname}${url.search}`, 'Cache-Control': 'no-store' };
    if (url.pathname === '/operations/monitoring/cards/') {
      if (mode === 'fail') return void response.writeHead(503, headers).end('The cards cannot be read just now.');
      const body = read(mode === 'worse' && screen?.worse ? `cards-${current}-worse` : `cards-${current}`);
      return body ? html(body, next) : void response.writeHead(404, headers).end();
    }
    if (url.pathname === '/operations/monitoring/pane/') {
      const body = read(`pane-${current}`);
      return body ? html(body, next) : void response.writeHead(404, headers).end();
    }
    if (url.pathname === '/ui/strip/') return html(read(`strip-${screen?.lang ?? 'en'}`));
    let file = '';
    if (noGlyphs && url.pathname.endsWith('/glyphs.css')) return void response.writeHead(404, headers).end();
    if (url.pathname.startsWith('/static/')) file = resolve(`.${url.pathname}`);
    else if (url.pathname === '/axe.js') file = resolve('node_modules/axe-core/axe.min.js');
    if (file && file.startsWith(resolve('.')) && existsSync(file)) {
      response.writeHead(200, { ...headers, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' })
        .end(readFileSync(file));
      return;
    }
    response.writeHead(404, headers).end();
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

/** The text of the cards, the band and the pane (or of `within`) under 4.5:1 on the ground it stands on: the nearest
 *  opaque background, and every hatch an ancestor draws behind it on the way there (a ::before with a gradient: the
 *  blind head's, review round 2, B4: the text lay on its stripe at 3.2 to 3.7:1), against the hatch's stripe. */
function lowContrast(tab: Page, within = '.monitor-grid *, .monitor-dock *'): Promise<string[]> {
  return tab.evaluate((selector) => {
    // (a colour as rgb() or, from color-mix, as color(srgb 0..1 ...))
    const parse = (value: string): number[] => {
      const found = (value.match(/[\d.]+/g) ?? []).map(Number);
      return value.trim().startsWith('color(') ? found.map((each, index) => (index < 3 ? each * 255 : each)) : found;
    };
    const lum = ([r = 0, g = 0, b = 0]: number[]): number => {
      const c = [r, g, b].map((v) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; });
      return 0.2126 * (c[0] ?? 0) + 0.7152 * (c[1] ?? 0) + 0.0722 * (c[2] ?? 0);
    };
    const grounds = (element: Element): number[][] => {
      const stripes: number[][] = [];
      for (let at: Element | null = element; at; at = at.parentElement) {
        const value = parse(getComputedStyle(at).backgroundColor);
        if (value.length === 3 || (value[3] ?? 0) > 0.5) return [value.slice(0, 3), ...stripes];
        const before = getComputedStyle(at, '::before');
        const stripe = before.content !== 'none' && before.backgroundImage.includes('gradient')
          ? /(?:rgba?|color)\([^)]*\)/.exec(before.backgroundImage) : null;
        if (stripe) stripes.push(parse(stripe[0]).slice(0, 3));
      }
      return [parse(getComputedStyle(document.body).backgroundColor).slice(0, 3), ...stripes];
    };
    const low: string[] = [];
    for (const element of document.querySelectorAll(selector)) {
      const own = Array.from(element.childNodes).some((node) => node.nodeType === 3 && (node.textContent ?? '').trim());
      const box = element.getBoundingClientRect();
      if (!own || box.width < 2 || element.closest('svg, .sr-only, [aria-hidden="true"]')) continue;
      const fore = parse(getComputedStyle(element).color).slice(0, 3);
      for (const behind of grounds(element)) {
        const [high, lower] = [lum(fore), lum(behind)].sort((a, b) => b - a);
        const ratio = ((high ?? 0) + 0.05) / ((lower ?? 0) + 0.05);
        if (ratio < 4.5) low.push(`${element.className || element.tagName} "${(element.textContent ?? '').trim().slice(0, 30)}" ${ratio.toFixed(2)}`);
      }
    }
    return low;
  }, within);
}

/** On the desk page's cards: what is cut that must never be (a code, a state's word, a figure, "old", the saturation
 *  beside a label, a reason's figure and bound, the fish line, a figure running out of its cell), and cards of one kind
 *  that are not one size (Small cards; Big cards of a stocked unit, a row at a time; cards that flow). [] when none is. */
function uncut(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    const cards = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card'));
    const sizes = new Map<string, Set<string>>();
    for (const card of cards) {
      const box = card.getBoundingClientRect();
      // (a Big card of a stocked unit is as tall as the tallest of its ROW, its rows each as high as their own cards;
      // an empty unit's Big card takes its own height: review H2, the coordinator's item 4)
      const fill = card.hasAttribute('data-fill') || card.hasAttribute('data-big');
      const kind = fill ? (card.dataset.state === 'empty' ? '' : `a row of Big cards at ${Math.round(box.top)}`)
        // (cards that flow: one size a row, each row as tall as its own longest card, as the design's grid draws them, on a
        // grid that mixes kinds of card too (review 2, N8); the whole screen one size left rows of blank under the
        // shorter cards: REVIEW-1, the coordinator's monitor-design-2)
        : card.className.includes('is-fit') ? 'fit' : `a row of cards that flow at ${Math.round(box.top)}`;
      if (kind && !sizes.has(kind)) sizes.set(kind, new Set());
      sizes.get(kind)?.add(`${Math.round(box.width)}x${Math.round(box.height)}`);
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      // (review round 2, B2: the oxygen's saturation beside its label, the reason's figure and the bound it is past,
      // the fish line's figures; a label that says a second figure has it in a slot of its own)
      for (const label of Array.from(card.querySelectorAll<HTMLElement>('dt'))) {
        if ((label.textContent ?? '').includes(' · ') && !label.querySelector('.monitor-beside')) {
          wrong.push(`${code}: "${(label.textContent ?? '').trim()}" has no slot for its second figure`);
        }
      }
      for (const node of Array.from(card.querySelectorAll<HTMLElement>(
        'h3, .monitor-state-word, dd b, [data-old], dt .monitor-beside, .monitor-figure, .monitor-bound, .monitor-card-fish, .monitor-under-own'))) {
        if (!node.offsetParent) continue;
        // (a value's row for a screen reader only: the design's Big card shows that value in its tile)
        // (nor the shown value's own age where a decided value took its line: REVIEW-FINAL-3 F3-1)
        if (node.closest('[data-bound], .sr-only, .monitor-under:has(> .monitor-under-decided)')) continue;
        // (the other unit and "old" give way WHOLE where a tile's label cannot hold them beside the parameter's name:
        // wrapped onto the line the label hides, never cut; REVIEW-FINAL-4 F4-5), but never an other unit that carries
        // the tile's alert (its shape stands before the name): "old" gives way before it (REVIEW-FINAL-5 F5-1)
        const line = node.parentElement?.tagName === 'DT' ? node.parentElement.getBoundingClientRect() : null;
        const alerting = node.matches('.monitor-beside') && Boolean(node.parentElement?.querySelector('.monitor-label .monitor-shape'));
        if (line && !alerting && node.getBoundingClientRect().top >= line.bottom - 1) continue;
        const own = node.getBoundingClientRect();
        const cut = (node.scrollWidth > node.clientWidth + 1 && getComputedStyle(node).overflowX !== 'visible')
          || (node.scrollHeight > node.clientHeight + 1 && getComputedStyle(node).overflowY !== 'visible');
        let clipped = false;
        for (let up = node.parentElement; up && up !== card.parentElement; up = up.parentElement) {
          const style = getComputedStyle(up);
          const frame = up.getBoundingClientRect();
          if (style.overflowX !== 'visible' && (own.right > frame.right + 1.5 || own.left < frame.left - 1.5)) clipped = true;
          if (style.overflowY !== 'visible' && (own.bottom > frame.bottom + 1.5 || own.top < frame.top - 1.5)) clipped = true;
        }
        const cell = node.closest('dl')?.getBoundingClientRect();
        if (cut || clipped || (cell && own.right > cell.right + 1.5)) wrong.push(`${code}: "${(node.textContent ?? '').trim()}"`);
      }
      // (a figure's cell, which the next one is drawn over: "stoklamada 13.11.202" was the day of a weight with its year cut)
      for (const words of Array.from(card.querySelectorAll<HTMLElement>('.metrics > div > dd'))) {
        const said = document.createRange();
        said.selectNodeContents(words);
        const cell = words.parentElement?.getBoundingClientRect();
        if (words.offsetParent && cell && said.getBoundingClientRect().right > cell.right + 1) wrong.push(`${code}: "${(words.textContent ?? '').trim()}" past its cell`);
      }
    }
    if (innerWidth >= 1100) for (const [kind, seen] of sizes) if (seen.size > 1) wrong.push(`${kind} cards of ${seen.size} sizes: ${[...seen].join(' ')}`);
    return wrong;
  });
}

/** On a wall: what another element lies over (review round 2, B1: the new look's toolbar was drawn over the band, and
 *  the wall's buttons over a card's state word): the band's time and every tally, the state word of every card on the
 *  screen and the wall's buttons must each be what the screen shows at their middle; and the toolbar is no wider than
 *  its buttons. [] when nothing is covered. */
function covered(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    const seen = (node: HTMLElement): boolean => {
      const at = node.getBoundingClientRect();
      const top = document.elementFromPoint(at.left + at.width / 2, at.top + at.height / 2);
      return top !== null && (node === top || node.contains(top));
    };
    const words = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card .monitor-state-word'))
      .filter((word) => { const at = word.getBoundingClientRect(); return at.top >= 0 && at.bottom <= innerHeight; });
    const buttons = Array.from(document.querySelectorAll<HTMLElement>('.monitor-actions .button'));
    for (const node of [...document.querySelectorAll<HTMLElement>('.monitor-band .monitor-head, .monitor-tally li'), ...words, ...buttons]) {
      if (!seen(node)) wrong.push(`covered: "${(node.textContent ?? '').trim().slice(0, 40)}"`);
    }
    const toolbar = document.querySelector<HTMLElement>('.monitor-toolbar')?.getBoundingClientRect();
    const actions = document.querySelector<HTMLElement>('.monitor-actions')?.getBoundingClientRect();
    if (toolbar && actions && toolbar.width > actions.width + 2) wrong.push(`the toolbar is ${toolbar.width} px wide, its buttons ${actions.width}`);
    if (!words.length || !buttons.length) wrong.push(`${words.length} state words, ${buttons.length} buttons on the screen`);
    return wrong;
  });
}

/** The Big card (a full-height fitted card: the Big screen's, a board's, the pane's, a wall's) as the design draws it in
 *  the new look ("Suderra Console", Monitoring, the Big card and "Focus · the big card beside the overview"): the head
 *  over a hairline, nothing of it lying over the unit's code; its four first values hairline tiles; the Deffeyes chart
 *  in a hairline frame, the region the water is in hatched, an old mark hollow (the sheet's colour) even in a region;
 *  the water of its middle point as the design's tiles, four to a line or two on a phone, exactly where the server says
 *  they fit (`data-tiles`), a row a value elsewhere; the other points (each value with its age) and the stock
 *  hairline boxes; a unit with no fish says the unit, the chart's place and the boxes, and is no taller
 *  than what it says. Never cut: every cell of a tile whole inside its tile, every row of the water inside its place,
 *  the card's foot ("State from") inside the card. [] when the cards are so. */
function bigCards(tab: Page, root = '.monitor-grid', design = true): Promise<string[]> {
  return tab.evaluate(([selector, design]) => {
    const wrong: string[] = [];
    const line = (element: Element | null, side: 'Top' | 'Right' | 'Bottom' | 'Left'): number =>
      (element ? Number.parseFloat(getComputedStyle(element)[`border${side}Width`]) : 0);
    const inside = (node: Element, frame: DOMRect): boolean => {
      const box = node.getBoundingClientRect();
      return box.left >= frame.left - 1 && box.right <= frame.right + 1 && box.top >= frame.top - 1 && box.bottom <= frame.bottom + 1;
    };
    const meets = (a: DOMRect, b: DOMRect): boolean =>
      a.width > 0 && b.width > 0 && a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
    const colour = (value: string): string => { const probe = document.createElement('i'); probe.style.color = value; document.body.append(probe); const found = getComputedStyle(probe).color; probe.remove(); return found; };
    const sheet = colour('var(--surface-sheet)');
    // (the fitted Big card, on a wall and in the pane; the design's Big card, the new look's on the desk: the owner's
    // decision of 2026-12-04, templates/monitoring/_card_big.html)
    const cards = Array.from(document.querySelectorAll<HTMLElement>(`${selector} .monitor-card:is(.is-fit[data-fill], .is-big)`));
    if (!cards.length) wrong.push('no Big card');
    for (const card of cards) {
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      const frame = card.getBoundingClientRect();
      if (!frame.height) continue;           // (a card on another page of a wall)
      const big = card.classList.contains('is-big');
      const head = card.querySelector(':scope > .monitor-card-head');
      if (design && line(head, 'Bottom') < 1) wrong.push(`${code}: no hairline under the head`);
      const title = card.querySelector('h3 a')?.getBoundingClientRect();
      for (const other of Array.from(head?.querySelectorAll<HTMLElement>('.monitor-card-state > *, .monitor-card-name > p, .monitor-big-name') ?? [])) {
        if (title && other.offsetParent && meets(title, other.getBoundingClientRect())) wrong.push(`${code}: "${(other.textContent ?? '').trim().slice(0, 20)}" lies over the code`);
      }
      for (const tile of design ? Array.from(card.querySelectorAll<HTMLElement>('.w-value > dl')) : []) {
        // (the design's Big card draws a tile's hairlines on its cell, the grid's: its line on the grid's left and top)
        const cell = big ? tile.parentElement : tile;
        if (line(cell, 'Right') < 1 || line(cell, 'Bottom') < 1 || (!big && line(tile, 'Top') < 1)) wrong.push(`${code}: a value that is not a tile`);
      }
      const chart = card.querySelector<SVGElement>('svg.monitor-chart-svg');
      if (chart) {
        if (design && Number.parseFloat(getComputedStyle(chart).outlineWidth) < 1) wrong.push(`${code}: the chart has no frame`);
        for (const zone of design ? ['co2', 'nh3'] : []) {
          const region = chart.querySelector(`.chart-region-${zone}`);
          if (!region) continue;
          const hatched = getComputedStyle(region).fill.startsWith('url(');
          const inZone = chart.classList.contains(`in-${zone}`) && chart.classList.contains('is-critical');
          if (hatched !== inZone) wrong.push(`${code}: the ${zone} region ${hatched ? 'hatched' : 'not hatched'} with the water ${inZone ? 'in' : 'out of'} it`);
        }
        // (its words stand apart: on a phone the picture keeps the width at which they do and scrolls: review L4)
        const words = Array.from(chart.querySelectorAll('text, .chart-locator')).map((node) => [node.textContent?.trim().slice(0, 16) ?? '', node.getBoundingClientRect()] as const)
          .filter(([, box]) => box.width > 0);
        words.forEach(([one, a], index) => words.slice(index + 1).forEach(([two, b]) => {
          if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) wrong.push(`${code}: "${one}" lies over "${two}" in the chart`);
        }));
        const mark = chart.querySelector('.chart-water');
        if (design && mark && chart.classList.contains('is-old') && getComputedStyle(mark).fill !== sheet) wrong.push(`${code}: an old mark is not hollow (${getComputedStyle(mark).fill})`);
      }
      for (const box of design ? Array.from(card.querySelectorAll<HTMLElement>(':is(.w-points, .w-stock) > section')) : []) {
        if (line(box, 'Top') < 1 || line(box, 'Left') < 1) wrong.push(`${code}: a box without its hairline`);
      }
      for (const section of design ? Array.from(card.querySelectorAll<HTMLElement>('.w-points > section')) : []) {
        const box = section.getBoundingClientRect();
        // each point: its name (it gives way first, whole in its title, but never to nothing), its age when it has a
        // value (said once, beside the name), its values, all whole and inside the box
        for (const head of Array.from(section.querySelectorAll<HTMLElement>(':scope > .monitor-point-head'))) {
          const name = head.querySelector<HTMLElement>('.monitor-point-name');
          const age = head.querySelector<HTMLElement>('.monitor-point-age');
          const values = [];
          for (let next = head.nextElementSibling; next && next.matches('span[title]') && !next.matches('.monitor-point-head'); next = next.nextElementSibling) {
            if (!next.hasAttribute('hidden')) values.push(next as HTMLElement);       // (a point with no value says it once)
          }
          const said = values.some((value) => /\d/.test(value.textContent ?? ''));
          // (a name that gives way keeps at least three letters of room: a short one is whole)
          if (!name || name.clientWidth < Math.min(name.scrollWidth, 3 * Number.parseFloat(getComputedStyle(name).fontSize))) wrong.push(`${code}: the point "${name?.textContent?.trim()}" has no room for its name`);
          if (said && !age?.textContent?.trim()) wrong.push(`${code}: the point "${name?.textContent?.trim()}" says no age`);
          for (const part of [head, ...(age ? [age] : []), ...values]) {
            if (!inside(part, box)) wrong.push(`${code}: "${(part.textContent ?? '').trim()}" runs out of the other points' box`);
          }
          for (const part of [...(age ? [age] : []), ...values]) {
            if (part.scrollWidth > part.clientWidth + 1 && getComputedStyle(part).overflowX !== 'visible') wrong.push(`${code}: "${(part.textContent ?? '').trim()}" is cut`);
          }
        }
      }
      if (design && card.dataset.state === 'empty') {
        for (const part of ['.monitor-cells', '.w-chart', '.w-points', '.w-stock']) {
          if (!card.querySelector<HTMLElement>(part)?.offsetParent) wrong.push(`${code}: an empty unit's card without ${part}`);
        }
      }
      // an alert (critical, warning, no recent data) is never folded away where nobody can hover: every reason of such a
      // card in sight, or the card says in words how many more there are (and to look at the band)
      if (['critical', 'warning', 'blind'].includes(card.dataset.state ?? '')) {
        const hidden = Array.from(card.querySelectorAll<HTMLElement>('.monitor-reasons > li')).filter((reason) => !reason.offsetParent).length;
        const said = card.querySelector<HTMLElement>('.monitor-reasons-more');
        // (said in words, as alerts, never a bare "+N": .is-alert carries the words "N more alerts", a link to the unit's
        // page, where every one is said with its value and its limit: the owner's decision on REVIEW-FINAL F2)
        if (hidden && !(said?.offsetParent && said.classList.contains('is-alert') && said.textContent?.includes(String(hidden)))) wrong.push(`${code}: ${hidden} alerts folded away`);
        if (hidden && !said?.querySelector('a.monitor-reasons-link[href]')) wrong.push(`${code}: its folded alerts are no link to the unit's page`);
        if (hidden && said?.offsetParent && !inside(said, frame)) wrong.push(`${code}: "${(said.textContent ?? '').trim()}" is not inside the card`);
      }
      // drawn at the size of its place (the pane, a wall): its reasons a region of their own as many lines as the
      // server's fold said (rl-N; a reason's lines counted from its words: render.reason_lines), every one of them in
      // it; what they take the CHART gives first, and it keeps at least a quarter of a line above its least height
      // (cm-N: the catalogue's give_units), so a value's tile and a reason are never cut and the card holds a quarter
      // line more than it says (FIT_ALERTS is measured by this)
      const region = card.querySelector<HTMLElement>('.monitor-reasons');
      const fitted = Boolean(card.closest('.monitor-dock') || document.documentElement.hasAttribute('data-wall'));
      if (fitted && region) {
        // (none, rl-0, where a note card's water takes the room and its notes all fold into "+N")
        const said = /\brl-(\d+)\b/.exec(region.className);
        const lines = Number(said?.[1] ?? 0);
        const line = Number.parseFloat(getComputedStyle(region).lineHeight);
        const high = region.getBoundingClientRect().height;
        const refolded = Boolean(region.querySelector('[data-shown-here], [data-folded-here]'));
        if (!said) wrong.push(`${code}: its reasons' region says no lines`);
        else if (!refolded && high > lines * line * 1.02 + 1) wrong.push(`${code}: its reasons take ${(high / line).toFixed(2)} lines, the server said ${lines}`);
        for (const reason of Array.from(region.querySelectorAll<HTMLElement>(':scope > li')).filter((each) => each.offsetParent)) {
          if (!inside(reason, region.getBoundingClientRect())) wrong.push(`${code}: "${(reason.textContent ?? '').trim().slice(0, 24)}" out of its reasons' region`);
        }
        const drawing = card.querySelector<HTMLElement>('.w-chart');
        if (drawing && drawing.getBoundingClientRect().height) {
          const least = Number.parseFloat(getComputedStyle(drawing).minHeight);
          const spare = (drawing.getBoundingClientRect().height - least) / line;
          // (the quarter line is what the fold's lines are measured by: a card that shows reasons; a note card whose
          // water took the room shows none, rl-0, and is held to nothing cut, below)
          if (!least && !card.hasAttribute('data-tight')) wrong.push(`${code}: the chart has no least height to give way to`);
          else if (card.hasAttribute('data-tight')) { /* (the guard took the chart's least height: below, nothing else cut) */ }
          else if (lines > 0 && spare < 0.25) wrong.push(`${code}: the chart ${spare.toFixed(2)} lines above its least height`);
          else if (spare < 0) wrong.push(`${code}: the chart under its least height`);
        }
      }
      // a value another fresh value decided says so in sight, whole ("worst 5.00 · sample": the owner's decision of
      // 2026-11-29), and the chart's verdict line stays in sight while the chart gives way (REVIEW-FINAL-2 N3)
      for (const decided of Array.from(card.querySelectorAll<HTMLElement>('.monitor-decided-words'))) {
        // (on the design's Big card a value's row is its tile, and the row of a value a tile already shows is for a
        // screen reader only)
        if (big && decided.closest('[data-bound]')) continue;
        const tile = (big ? decided.closest('[role="row"], .w') : decided.closest('.w'))?.getBoundingClientRect();
        if (!decided.offsetParent || decided.scrollWidth > decided.clientWidth + 1 || (tile && !inside(decided, tile))) wrong.push(`${code}: "${(decided.textContent ?? '').trim()}" is not whole in its tile`);
      }
      const verdict = card.querySelector<HTMLElement>('.w-chart figcaption');
      const drawing = verdict?.closest<HTMLElement>('.w-chart');
      if (fitted && verdict && drawing && verdict.offsetParent && !inside(verdict, drawing.getBoundingClientRect())) wrong.push(`${code}: the chart's verdict "${(verdict.textContent ?? '').trim().slice(0, 24)}" is cut`);
      // ... and every word of it in sight in the chart's frame, on the desk too, wherever a frame that scrolls sideways
      // (a phone) stands: scrolled to its start, to its end and back (REVIEW-1 H1: at 390 px the frame scrolled to the
      // water's mark showed ".83" for "In the CO₂ region: 0.83 pH past the limit", "n · old:" for "Last known position")
      const scroller = verdict?.parentElement;
      if (verdict && scroller && verdict.offsetParent) {
        const was = scroller.scrollLeft;
        const out = new Set<string>();
        for (const at of [0, scroller.scrollWidth, was]) {
          scroller.scrollLeft = at;
          const room = scroller.getBoundingClientRect();
          const words = document.createTreeWalker(verdict, NodeFilter.SHOW_TEXT);
          for (let node = words.nextNode(); node; node = words.nextNode()) {
            const said = (node.textContent ?? '').trim();
            if (!said) continue;
            const range = document.createRange();
            range.selectNodeContents(node);
            if (Array.from(range.getClientRects()).some((box) => box.width > 0 && (box.left < room.left - 1 || box.right > room.right + 1))) out.add(said.slice(0, 30));
          }
        }
        scroller.scrollLeft = was;
        for (const said of out) wrong.push(`${code}: the chart's words "${said}" out of sight in its frame`);
      }
      // nothing of a widget runs out of its place (a value's tile squeezed over its hairline by the reasons above the
      // grid: round 5); a frame that scrolls is its own
      for (const widget of Array.from(card.querySelectorAll<HTMLElement>('.card-grid > .w'))) {
        const room = widget.getBoundingClientRect();
        if (!room.height) continue;
        for (const node of Array.from(widget.querySelectorAll<HTMLElement>('*'))) {
          if (node.closest('svg, .sr-only, [hidden]')) continue;
          if (!Array.from(node.childNodes).some((child) => child.nodeType === 3 && (child.textContent ?? '').trim())) continue;
          let scrolled = false;
          for (let up = node.parentElement; up && up !== widget; up = up.parentElement) {
            const style = getComputedStyle(up);
            if (/(auto|scroll)/.test(style.overflowX + style.overflowY)) scrolled = true;
          }
          const box = node.getBoundingClientRect();
          if (scrolled || !box.width || !box.height) continue;
          if (box.top < room.top - 1 || box.bottom > room.bottom + 1) {
            wrong.push(`${code}: "${(node.textContent ?? '').trim().slice(0, 24)}" runs out of its ${widget.classList[1] ?? 'widget'}`);
            break;
          }
        }
      }
      const basis = card.querySelector('[data-basis]');
      if (basis && !inside(basis, frame)) wrong.push(`${code}: its foot ("State from") is not inside the card`);
      // (on the desk an empty unit's card is as tall as what it says, never a screen of blank: its foot at its bottom)
      if (basis && card.dataset.state === 'empty' && !card.closest('.monitor-dock') && !document.documentElement.hasAttribute('data-wall')
          && frame.bottom - basis.getBoundingClientRect().bottom > 40) wrong.push(`${code}: an empty unit's card ${Math.round(frame.bottom - basis.getBoundingClientRect().bottom)} px taller than what it says`);
      // (the design's Big card draws every value as a tile, past eight too, in its grid of values: the frames of its
      // water are no boxes there, its checks are designBig's)
      const place = big ? null : card.querySelector<HTMLElement>('.w-water_table');
      for (const rows of big ? [] : Array.from(card.querySelectorAll<HTMLElement>('.w-water_table .monitor-rows'))) {
        const tiles = rows.hasAttribute('data-tiles');
        for (const table of Array.from(rows.querySelectorAll<HTMLElement>(':scope > [role="table"]'))) {
          const values = Array.from(table.querySelectorAll<HTMLElement>(':scope > [role="row"]')).filter((row) => row.querySelector('[role="rowheader"]'));
          const drawnAsTiles = values.length > 0 && getComputedStyle(values[0] as Element).display !== 'contents';
          if (design && drawnAsTiles !== tiles) wrong.push(`${code}: ${values.length} values drawn as ${drawnAsTiles ? 'tiles' : 'rows'}, the server says ${tiles ? 'tiles' : 'rows'}`);
          if (!tiles || !design) continue;
          const head = table.querySelector<HTMLElement>(':scope > [role="row"]:has(> [role="columnheader"])');
          if (head && head.getBoundingClientRect().width > 2) wrong.push(`${code}: the water's head is shown over tiles`);
          const lines = new Map<number, number>();
          for (const row of values) {
            const box = row.getBoundingClientRect();
            lines.set(Math.round(box.top), (lines.get(Math.round(box.top)) ?? 0) + 1);
            if (line(row, 'Bottom') < 1 || line(row, 'Right') < 1) wrong.push(`${code}: a water tile without its hairline`);
            for (const cell of Array.from(row.children)) {
              const shown = getComputedStyle(cell);
              if (shown.display === 'none' || !cell.textContent?.trim()) continue;
              const cut = (cell as HTMLElement).scrollWidth > (cell as HTMLElement).clientWidth + 1 && shown.overflowX !== 'visible';
              if (cut || !inside(cell, box)) wrong.push(`${code}: "${(cell.textContent ?? '').trim()}" is cut or out of its tile`);
            }
          }
          const most = Math.max(...lines.values());
          if (most > (frame.width < 480 ? 2 : 4)) wrong.push(`${code}: ${most} water tiles to a line`);
          if (values.length > 1 && most < 2) wrong.push(`${code}: the water tiles stand one to a line`);
        }
      }
      for (const rows of big ? [] : Array.from(card.querySelectorAll<HTMLElement>('.w-water_table .monitor-rows'))) {
        const tables = Array.from(rows.querySelectorAll<HTMLElement>(':scope > [role="table"]'));
        tables.forEach((table, index) => {
          const own = table.getBoundingClientRect();
          for (const cell of Array.from(table.querySelectorAll<HTMLElement>('[role="rowheader"], [role="cell"], [role="columnheader"]'))) {
            if (!cell.getBoundingClientRect().width || cell.closest('[role="row"]')?.getBoundingClientRect().width === 1) continue;
            if (!inside(cell, own)) wrong.push(`${code}: "${(cell.textContent ?? '').trim().slice(0, 24)}" outside its water table`);
          }
          for (const other of tables.slice(index + 1)) if (meets(own, other.getBoundingClientRect())) wrong.push(`${code}: two water tables lie over each other`);
        });
      }
      if (place) {
        const room = place.getBoundingClientRect();
        for (const row of Array.from(place.querySelectorAll<HTMLElement>('[role="row"]'))) {
          const box = row.getBoundingClientRect();
          if (box.height > 2 && box.bottom > room.bottom + 1.5) wrong.push(`${code}: "${(row.textContent ?? '').trim().slice(0, 30)}" below the water's place`);
        }
      }
    }
    return wrong;
  }, [root, design] as const);
}

/** The design's Big card on the desk (templates/monitoring/_card_big.html; the owner's decision of 2026-12-04, "the
 *  monitoring cards follow the design console's design, Big included"): two cards to a row at 1440 px and one on a phone;
 *  in each, the design's order (the head, the reasons, the chart, the pH window, the values, the boxes, the foot), each
 *  part under the one before it; the values four to a line (two on a card narrower than 30 rem), every figure whole in
 *  its tile, a value a tile already shows never a second tile. [] when every card is so. */
function designBig(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    const cards = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card.is-big'));
    if (!cards.length) return ['no design Big card'];
    const stocked = cards.filter((card) => card.dataset.state !== 'empty');
    const columns = new Set(stocked.map((card) => Math.round(card.getBoundingClientRect().left))).size;
    if (innerWidth >= 1100 && innerWidth < 1600 && columns !== 2) wrong.push(`${columns} Big cards to a row at ${innerWidth} px`);
    // (three at 1920 px, as the design's, whose Big card is at least 520 px wide: REVIEW-1 M3)
    if (innerWidth >= 1800 && innerWidth < 2400 && columns !== 3) wrong.push(`${columns} Big cards to a row at ${innerWidth} px`);
    if (innerWidth < 640 && columns !== 1) wrong.push(`${columns} Big cards to a row at ${innerWidth} px`);
    // (the lines of a text node: its boxes as the browser lays them out, none of a screen reader's own words)
    const boxes = (root: Element): DOMRect[] => {
      const found: DOMRect[] = [];
      const words = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let node = words.nextNode(); node; node = words.nextNode()) {
        if (!(node.textContent ?? '').trim() || node.parentElement?.closest('.sr-only')) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        found.push(...Array.from(range.getClientRects()).filter((box) => box.width > 0));
      }
      return found;
    };
    // (a node in sight in its tile: drawn, visible, never a screen reader's own words (.sr-only, a clip, hidden, see-
    // through), inside the tile, and cut by no frame between them that hides what runs out; the node itself first:
    // REVIEW-2 R2-L2, a 1 by 1 px node for a screen reader lay inside its tile)
    const inSight = (node: HTMLElement, tile: HTMLElement): boolean => {
      const own = node.getBoundingClientRect();
      if (!own.width || !own.height || node.closest('.sr-only')) return false;
      if (getComputedStyle(node).visibility !== 'visible') return false;
      for (let up: HTMLElement | null = node; up; up = up === tile ? null : up.parentElement) {
        const style = getComputedStyle(up);
        const room = up.getBoundingClientRect();
        if (Number.parseFloat(style.opacity) === 0 || !['none', 'auto'].includes(style.clipPath === 'none' ? style.clip : style.clipPath)) return false;
        if (up === node) continue;
        if ((up === tile || style.overflowX !== 'visible') && (own.left < room.left - 1 || own.right > room.right + 1)) return false;
        if ((up === tile || style.overflowY !== 'visible') && (own.top < room.top - 1 || own.bottom > room.bottom + 1)) return false;
      }
      return true;
    };
    for (const card of cards) {
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      const frame = card.getBoundingClientRect();
      // the reasons under the code, inset as the head and the chart are (never on the card's coloured edge), each one's
      // shape on the first line of its words and its words beside it, never under it (REVIEW-1 M1: the shapes sat on
      // the card's 4 px edge; on TW-16 a shape stood alone on its line)
      const title = card.querySelector<HTMLElement>(':scope > .monitor-card-head h3')?.getBoundingClientRect();
      const reasons = card.querySelector<HTMLElement>(':scope > .monitor-reasons');
      const inset = reasons && title ? reasons.getBoundingClientRect().left - title.left : 0;
      if (Math.abs(inset) > 1.5) wrong.push(`${code}: the reasons start ${Math.round(inset)} px from the code's left`);
      for (const reason of Array.from(reasons?.querySelectorAll<HTMLElement>(':scope > li') ?? [])) {
        const shape = reason.querySelector<HTMLElement>(':scope > .monitor-shape')?.getBoundingClientRect();
        const lines = boxes(reason);
        const first = lines[0];
        if (!shape || !first) continue;
        const said = (reason.textContent ?? '').trim().slice(0, 24);
        if (shape.bottom <= first.top || shape.top >= first.bottom) wrong.push(`${code}: a reason's shape is not on the line of its words "${said}"`);
        if (lines.some((box) => box.left < shape.right - 0.5)) wrong.push(`${code}: a reason's words run under its shape "${said}"`);
      }
      // (an empty unit's card: the chart's place first, then the unit's cells, as the design's: REVIEW-1 N1)
      const parts = [':scope > .monitor-card-head', ':scope > :is(.monitor-reasons, .monitor-card-fish)', ':scope > .monitor-big-chart',
        ':scope > .monitor-cells', ':scope > .monitor-big-window', ':scope > .monitor-big-values', ':scope > .monitor-big-boxes',
        ':scope > [data-basis]'].map((selector) => [selector, card.querySelector<HTMLElement>(selector)] as const)
        .filter(([, node]) => node && node.getBoundingClientRect().height > 0);
      parts.forEach(([name, node], index) => {
        const box = (node as HTMLElement).getBoundingClientRect();
        if (box.left < frame.left - 1 || box.right > frame.right + 1 || box.bottom > frame.bottom + 1) wrong.push(`${code}: ${name} runs out of the card`);
        const before = parts[index - 1];
        if (before && box.top < (before[1] as HTMLElement).getBoundingClientRect().bottom - 1) wrong.push(`${code}: ${name} is not under ${before[0]}`);
      });
      if (card.dataset.state !== 'empty') {
        for (const part of ['.monitor-big-chart', '.monitor-big-values', '.monitor-big-boxes', '[data-basis]']) {
          if (!card.querySelector(`:scope > ${part}`)) wrong.push(`${code}: no ${part}`);
        }
      }
      // what the person may not read, what could not be read, the withdrawal, the unit's status and why a pH window
      // cannot be drawn: whole, in sight (REVIEW-1 M5: the design's Big card draws them too)
      for (const said of Array.from(card.querySelectorAll<HTMLElement>('.monitor-hidden, .monitor-failed, .monitor-withdrawal, .monitor-status, .monitor-ph-refused'))) {
        const cut = said.scrollWidth > said.clientWidth + 1 && getComputedStyle(said).overflowX !== 'visible';
        if (!said.offsetParent || cut || !inSight(said, card)) wrong.push(`${code}: "${(said.textContent ?? '').trim().slice(0, 30)}" is cut or out of sight`);
      }
      // every word of its charts (the Deffeyes chart, the pH window: the ticks, the regions' names, the notes) at least
      // 11.2 px, the smallest step (0.8) of the card's least unit (14 px, monitoring/cards/slots.py FLOOR); and where its
      // labels stand apart at the card's own size (1440 px), at that size, never shrunk (REVIEW-2 R2-M1)
      const svgs = Array.from(card.querySelectorAll<SVGElement>('svg.monitor-chart-svg, svg.monitor-ph-window'));
      for (const svg of svgs) {
        const sizes = Array.from(svg.querySelectorAll('text')).filter((text) => (text.textContent ?? '').trim())
          .map((text) => [Number.parseFloat(getComputedStyle(text).fontSize), (text.textContent ?? '').trim()] as const);
        const least = sizes.reduce((low, each) => (each[0] < low[0] ? each : low), [Infinity, ''] as readonly [number, string]);
        if (least[0] < 11.15) wrong.push(`${code}: "${least[1]}" in its ${svg.classList[0]} at ${least[0].toFixed(1)} px`);
      }
      const picture = card.querySelector<SVGElement>(':scope > .monitor-big-chart svg.monitor-chart-svg');
      if (picture && innerWidth >= 1100 && innerWidth < 1600) {
        const own = Number.parseFloat(getComputedStyle(picture).fontSize);
        const body = Number.parseFloat(getComputedStyle(card).fontSize);
        if (own < body - 0.05) wrong.push(`${code}: the chart's words at ${own.toFixed(1)} px, the card's ${body.toFixed(1)}`);
      }
      // a figure's atoms on one line: an age ("1 d"), when a value arrived ("22.11 07:42"), a source, a batch's code, a
      // weight, a density: a line breaks only between them, at " · " (REVIEW-2 R2-L1: "07:42 · 1 / d", "B-2026- / 013")
      for (const holder of Array.from(card.querySelectorAll<HTMLElement>('.monitor-under-own, .monitor-big-values [role="row"]:not([data-bound]) > span[role="cell"]:last-child, .w-stock section > span:nth-of-type(even)'))) {
        if (!holder.offsetParent) continue;
        const words = document.createTreeWalker(holder, NodeFilter.SHOW_TEXT);
        for (let node = words.nextNode(); node; node = words.nextNode()) {
          const text = node.textContent ?? '';
          let at = 0;
          for (const atom of text.split(' · ')) {
            const start = text.indexOf(atom, at);
            at = start + atom.length;
            if (!atom.trim()) continue;
            const range = document.createRange();
            range.setStart(node, start + (atom.length - atom.trimStart().length));
            range.setEnd(node, start + atom.trimEnd().length);
            const tops = new Set(Array.from(range.getClientRects()).filter((box) => box.width > 0).map((box) => Math.round(box.top)));
            if (tops.size > 1) wrong.push(`${code}: "${atom.trim()}" breaks over lines`);
          }
        }
      }
      const grid = card.querySelector<HTMLElement>(':scope > .monitor-big-values');
      if (!grid) continue;
      const tiles = [...Array.from(grid.querySelectorAll<HTMLElement>(':scope > .w-value')),
        ...Array.from(grid.querySelectorAll<HTMLElement>('[role="row"]:has(> [role="rowheader"])')).filter((row) => !row.hasAttribute('data-bound'))];
      const lines = new Map<number, number>();
      for (const tile of tiles) {
        const box = tile.getBoundingClientRect();
        if (box.width < 2) { wrong.push(`${code}: a value's tile not in sight`); continue; }
        lines.set(Math.round(box.top), (lines.get(Math.round(box.top)) ?? 0) + 1);
        for (const figure of Array.from(tile.querySelectorAll<HTMLElement>('dd b, b[role="cell"]'))) {
          const cut = figure.scrollWidth > figure.clientWidth + 1 && getComputedStyle(figure).overflowX !== 'visible';
          const own = figure.getBoundingClientRect();
          if (cut || own.right > box.right + 1 || own.left < box.left - 1) wrong.push(`${code}: "${(figure.textContent ?? '').trim()}" is cut or out of its tile`);
          // (a figure on one line, its alert's shape beside it: REVIEW-1 L1, "NH₃-N ⓘ" over "0.3346")
          const tops = new Set(boxes(figure).map((each) => Math.round(each.top + each.height / 2)));
          const shape = figure.querySelector<HTMLElement>(':scope > .monitor-shape')?.getBoundingClientRect();
          const first = boxes(figure)[0];
          if (tops.size > 1 || (shape && first && (shape.bottom <= first.top || shape.top >= first.bottom))) wrong.push(`${code}: the figure "${(figure.textContent ?? '').trim()}" breaks over lines`);
        }
      }
      // what each of the template's values says of its age, in sight in its tile: where it came from and how old it is
      // under the figure, and "old" beside its label whenever it is old, never wrapped out of sight nor said to a screen
      // reader only (REVIEW-1 M2, the coordinator's decision of 2026-12-05: as the design shows, "sensor · 40 s", per
      // ISA-101; TW-08's old oxygen lost its "old" behind the saturation that carries its alarm)
      for (const tile of Array.from(grid.querySelectorAll<HTMLElement>(':scope > .w-value'))) {
        const label = tile.querySelector<HTMLElement>('dt');
        const named = (label?.textContent ?? '').trim().slice(0, 20);
        const old = label?.querySelector<HTMLElement>('[data-old]');
        if (old && !inSight(old, tile)) wrong.push(`${code}: "old" of "${named}" is not in sight`);
        const under = tile.querySelector<HTMLElement>('.monitor-under-own');
        if (under && !inSight(under, tile)) wrong.push(`${code}: "${(under.textContent ?? '').trim()}" of "${named}" is not in sight`);
      }
      const olds = grid.querySelectorAll('[role="row"][data-bound] [data-old]').length;
      const shown = Array.from(grid.querySelectorAll<HTMLElement>(':scope > .w-value')).filter((tile) => {
        const old = tile.querySelector<HTMLElement>('dt [data-old]');
        return old !== null && inSight(old, tile);
      }).length;
      if (shown < olds) wrong.push(`${code}: ${olds} values old in their rows, ${shown} of their tiles say "old" in sight`);
      const narrow = card.getBoundingClientRect().width < 480;
      const most = Math.max(0, ...lines.values());
      if (most > (narrow ? 2 : 4)) wrong.push(`${code}: ${most} values to a line`);
      if (tiles.length >= (narrow ? 2 : 4) && most < (narrow ? 2 : 4)) wrong.push(`${code}: ${most} values to a line, ${narrow ? 2 : 4} hold one`);
      for (const row of Array.from(grid.querySelectorAll<HTMLElement>('[role="row"][data-bound], [role="row"]:has(> [role="columnheader"])'))) {
        if (row.getBoundingClientRect().width > 2) wrong.push(`${code}: a row for a screen reader is in sight: "${(row.textContent ?? '').trim().slice(0, 24)}"`);
      }
    }
    return wrong;
  });
}

/** No label of a sampling point's value breaks inside a word, however narrow the card (a board's compact width: "O₂
 *  (mg/L)" was a letter a line beside its source at 17rem): each run of the label between its spaces lies on one line
 *  (REVIEW-3 R3-L3: a two-word label broken once inside its first word passed "no more lines than words"). [] when
 *  every label is whole. */
function pointLabelsWhole(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    for (const label of Array.from(document.querySelectorAll<HTMLElement>('.monitor-card.is-next .monitor-point dt'))) {
      if (!label.getBoundingClientRect().height) continue;
      const walk = document.createTreeWalker(label, NodeFilter.SHOW_TEXT);
      for (let node = walk.nextNode(); node; node = walk.nextNode()) {
        for (const run of (node.textContent ?? '').matchAll(/[^ \t\n]+/g)) {
          const range = document.createRange();
          range.setStart(node, run.index ?? 0);
          range.setEnd(node, (run.index ?? 0) + run[0].length);
          const lines = new Set(Array.from(range.getClientRects()).filter((rect) => rect.width > 0).map((rect) => Math.round(rect.top))).size;
          if (lines > 1) {
            const code = label.closest('.monitor-card')?.querySelector('h3')?.textContent?.trim() ?? '?';
            wrong.push(`${code}: "${run[0]}" of "${(label.textContent ?? '').trim()}" broken over ${lines} lines`);
          }
        }
      }
    }
    return wrong;
  });
}

/** The design's parts of the cards that flow, as the design draws them (REVIEW-3, design fidelity): the Warning chip a
 *  tint with no border, the No recent data chip the grey tint of the sunken surface (the "Next meal" box's) with no
 *  border; the fish's three figures 15 to 20 px by their cell's width, each on one line ("100.0 %" never split, R3-L4);
 *  the density bar's tick at 80 % of the bar; the meal's squares centred beside the meal's figure and its line; the
 *  meal's words in two clauses, each on one line (R3-L1); "no data" of a point inset as its rows are (R3-L5). [] when
 *  the cards are so. */
function designParts(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    const lines = (element: Element): number => {
      const range = document.createRange();
      range.selectNodeContents(element);
      return new Set(Array.from(range.getClientRects()).filter((rect) => rect.width > 0).map((rect) => Math.round(rect.top))).size;
    };
    const sunken = document.querySelector<HTMLElement>('.monitor-meal-box');
    const tint = sunken ? getComputedStyle(sunken).backgroundColor : '';
    for (const card of Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card.is-next'))) {
      if (!card.getBoundingClientRect().height) continue;
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      const chip = card.querySelector<HTMLElement>(':scope > .monitor-card-head .monitor-card-state > .monitor-state');
      if (chip && ['warning', 'blind'].includes(card.dataset.state ?? '')) {
        const style = getComputedStyle(chip);
        if (style.borderTopStyle !== 'none' && Number.parseFloat(style.borderTopWidth) > 0 && style.borderTopColor !== 'rgba(0, 0, 0, 0)') {
          wrong.push(`${code}: its ${card.dataset.state} chip has a border`);
        }
        if (card.dataset.state === 'blind' && tint && style.backgroundColor !== tint) wrong.push(`${code}: its No recent data chip is ${style.backgroundColor}, not the grey tint ${tint}`);
      }
      for (const figure of Array.from(card.querySelectorAll<HTMLElement>('.monitor-figures > div > dd, .monitor-figures-more > div > dd'))) {
        if (!figure.getBoundingClientRect().height) continue;
        if (lines(figure) > 1) wrong.push(`${code}: "${(figure.textContent ?? '').trim()}" on ${lines(figure)} lines`);
      }
      for (const figure of Array.from(card.querySelectorAll<HTMLElement>('.monitor-figures > div > dd'))) {
        // (the design's: clamp(15px, 13cqi, calc(20px * var(--k))), its cell the container, k the density)
        const cell = figure.parentElement as HTMLElement;
        const style = getComputedStyle(cell);
        const room = cell.clientWidth - Number.parseFloat(style.paddingLeft) - Number.parseFloat(style.paddingRight);
        const size = Number.parseFloat(getComputedStyle(figure).fontSize);
        const k = Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--k')) || 1;
        const design = Math.min(20 * k, Math.max(15, 0.13 * room));
        if (Math.abs(size - design) > 0.75) wrong.push(`${code}: a fish figure at ${size} px, the design's ${design.toFixed(1)} in its cell`);
      }
      const bar = card.querySelector<SVGElement>('.capacity-bar');
      const tick = card.querySelector<SVGElement>('.capacity-bar .capacity-tick');
      if (bar && !tick) wrong.push(`${code}: no 80 % tick on its density bar`);
      if (bar && tick) {
        const box = bar.getBoundingClientRect();
        const mark = tick.getBoundingClientRect();
        const at = (mark.left + mark.width / 2 - box.left) / box.width;
        if (Math.abs(at - 0.8) > 0.02) wrong.push(`${code}: its density tick at ${Math.round(at * 100)} %`);
        if (mark.top > box.top - 1 || mark.bottom < box.bottom + 1) wrong.push(`${code}: its density tick does not stand out of the bar`);
      }
      const pips = card.querySelector<HTMLElement>('.monitor-meal-box .monitor-pips');
      const meal = card.querySelector<HTMLElement>('.monitor-meal-box > .monitor-meal');
      const line = card.querySelector<HTMLElement>('.monitor-meal-box > .monitor-meal-line');
      if (pips && meal && line && pips.getBoundingClientRect().height) {
        const said = (meal.getBoundingClientRect().top + line.getBoundingClientRect().bottom) / 2;
        const squares = pips.getBoundingClientRect();
        const words = card.querySelector<HTMLElement>('.monitor-meal-count')?.getBoundingClientRect();
        const block = words ? (squares.top + words.bottom) / 2 : (squares.top + squares.bottom) / 2;
        if (Math.abs(block - said) > 4) wrong.push(`${code}: the meal's squares ${Math.round(block - said)} px off the middle of the meal`);
        if (squares.left < meal.getBoundingClientRect().right - 1 && squares.left < line.getBoundingClientRect().right - 1) wrong.push(`${code}: the meal's squares not beside it`);
      }
      const count = card.querySelector<HTMLElement>('.monitor-meal-count');
      const said = count?.firstChild;
      if (count && said && said.nodeType === Node.TEXT_NODE && count.getBoundingClientRect().height) {
        // (each clause, "5 meals done" and "4 planned", on one line: never "0 meals done, 4" / "planned")
        for (const clause of (said.textContent ?? '').matchAll(/[^,]+/g)) {
          const at = (clause.index ?? 0) + clause[0].length - clause[0].trimStart().length;
          const range = document.createRange();
          range.setStart(said, at);
          range.setEnd(said, at + clause[0].trim().length);
          if (new Set(Array.from(range.getClientRects()).filter((rect) => rect.width > 0).map((rect) => Math.round(rect.top))).size > 1) {
            wrong.push(`${code}: "${clause[0].trim()}" of the meal's words broken over lines`);
          }
        }
      }
      for (const point of Array.from(card.querySelectorAll<HTMLElement>('.monitor-point'))) {
        const head = point.querySelector<HTMLElement>(':scope > p.row-sub:first-child');
        const none = point.querySelector<HTMLElement>(':scope > p.row-sub:not(:first-child)');
        if (!head || !none || !none.getBoundingClientRect().height) continue;
        const range = document.createRange();
        range.selectNodeContents(none);
        const text = range.getBoundingClientRect().left;
        const headText = document.createRange();
        headText.selectNodeContents(head);
        if (Math.abs(text - headText.getBoundingClientRect().left) > 1.5) wrong.push(`${code}: "${(none.textContent ?? '').trim()}" of a point not inset as its head (${Math.round(text - headText.getBoundingClientRect().left)} px)`);
      }
    }
    return wrong;
  });
}

/** A board of a fixed card width (compact, comfortable): its cards at least the board's width, whatever their kind and
 *  whatever the screen's mode (monitor-design-2 REVIEW-2 R2-L4, the coordinator's decision of 2026-12-07: the
 *  screen's mode sizes the columns of the automatic width only), as many to a row as that width fits, and the band
 *  saying the board's own screen, Simple. [] when the grid is so. */
function boardWidth(tab: Page, least: string): Promise<string[]> {
  return tab.evaluate((least) => {
    const wrong: string[] = [];
    const grid = document.querySelector<HTMLElement>('.monitor-grid');
    if (!grid) return ['no grid'];
    const style = getComputedStyle(grid);
    const min = style.getPropertyValue('--card-min').trim();
    if (min !== least) wrong.push(`the cards at least ${min}, the board's width is ${least}`);
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
    const gap = parseFloat(style.columnGap) || 0;
    const room = grid.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const fits = Math.max(1, Math.floor((room + gap) / (parseFloat(least) * rem + gap)));
    const cards = Array.from(grid.querySelectorAll<HTMLElement>(':scope > .monitor-card'));
    const columns = new Set(cards.map((card) => Math.round(card.getBoundingClientRect().left))).size;
    if (columns !== fits) wrong.push(`${columns} cards to a row, the board's width fits ${fits}`);
    const band = grid.querySelector<HTMLElement>(':scope > .monitor-band');
    if (band?.dataset.mode !== 'simple') wrong.push(`the band says the screen is ${band?.dataset.mode}, the board's is simple`);
    return wrong;
  }, least);
}

/** The design's cards that flow (Simple, Detailed: "Suderra Console", Monitoring, the flowing cards; the owner's
 *  decision of 2026-12-04, the monitoring cards follow the design): columns of at least the design's width, 330 px for
 *  Simple and 380 px for Detailed (three and two to a row at 1440 px, four at 1920, one on a phone), each row as tall
 *  as its longest card, no more (no card ends in a blank its row does not need). [] when the grid is so. */
function designFlow(tab: Page, screen: string): Promise<string[]> {
  return tab.evaluate((screen) => {
    const wrong: string[] = [];
    const cards = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card.is-next'));
    if (!cards.length) return ['no card that flows'];
    const columns = new Set(cards.map((card) => Math.round(card.getBoundingClientRect().left))).size;
    const expected = innerWidth < 640 ? 1 : innerWidth >= 1800 ? 4 : innerWidth >= 1100 && innerWidth < 1600 ? (screen === 'detailed' ? 2 : 3) : 0;
    if (expected && columns !== expected) wrong.push(`${columns} cards to a row at ${innerWidth} px, the design has ${expected}`);
    const rows = new Map<number, HTMLElement[]>();
    for (const card of cards) {
      const top = Math.round(card.getBoundingClientRect().top);
      rows.set(top, [...(rows.get(top) ?? []), card]);
    }
    for (const [top, row] of rows) {
      // (the blank above each card's foot, which the foot's own margin pushes to the card's bottom: the row's longest
      // card has none to spare; REVIEW-1 M4, the card's box measured nothing)
      const spare = row.map((card) => {
        const foot = card.querySelector<HTMLElement>(':scope > .monitor-card-foot');
        const parts = Array.from(card.children).filter((part) => part !== foot && (part as HTMLElement).getBoundingClientRect().height > 0) as HTMLElement[];
        const before = parts.filter((part) => foot && part.getBoundingClientRect().bottom <= foot.getBoundingClientRect().top + 1).pop();
        return foot && before ? foot.getBoundingClientRect().top - before.getBoundingClientRect().bottom : 0;
      });
      const least = Math.min(...spare);
      if (least > 24) wrong.push(`the row at ${top} px: ${Math.round(least)} px of blank under its longest card`);
    }
    const meets = (a: DOMRect, b: DOMRect): boolean => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
    for (const card of cards) {
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      // an empty unit says the unit in four cells, two to a line, as the design's card of an empty unit
      if (card.dataset.state === 'empty') {
        const cells = Array.from(card.querySelectorAll<HTMLElement>(':scope > .monitor-cells > div')).filter((cell) => cell.getBoundingClientRect().height > 0);
        const lines = new Set(cells.map((cell) => Math.round(cell.getBoundingClientRect().top))).size;
        if (cells.length !== 4 || lines !== 2) wrong.push(`${code}: an empty unit's ${cells.length} cells on ${lines} lines, the design's four on two`);
      }
      // why a batch has no ration is in the "Next meal" box; the meal's pips beside its figure, never over it
      for (const line of Array.from(card.querySelectorAll<HTMLElement>('.monitor-feeding > p'))) wrong.push(`${code}: "${(line.textContent ?? '').trim().slice(0, 30)}" outside the meal's box`);
      const pips = card.querySelector<HTMLElement>('.monitor-pips')?.getBoundingClientRect();
      const box = card.querySelector<HTMLElement>('.monitor-meal-box')?.getBoundingClientRect();
      // (the meal's words: its name and its figure, each line of them as the browser lays it out)
      const said: DOMRect[] = [];
      const meal = card.querySelector<HTMLElement>('.monitor-meal-next');
      const walk = meal ? document.createTreeWalker(meal, NodeFilter.SHOW_TEXT) : null;
      for (let node = walk?.nextNode(); node; node = walk?.nextNode()) {
        if (!(node.textContent ?? '').trim()) continue;
        const range = document.createRange();
        range.selectNodeContents(node);
        said.push(...Array.from(range.getClientRects()));
      }
      if (pips && said.some((words) => meets(pips, words))) wrong.push(`${code}: the meal's pips over its figure`);
      if (pips && box && (pips.right > box.right + 1 || pips.top < box.top - 1)) wrong.push(`${code}: the meal's pips out of its box`);
      // the design's order: the fish's three figures, the "Next meal" box, then the fish's further figures; the treatments
      // after the tasks
      const top = (selector: string): number | undefined => card.querySelector<HTMLElement>(selector)?.getBoundingClientRect().top;
      const order = ['.monitor-figures', '.monitor-meal-box', '.monitor-figures-more'].map(top);
      if (order.every((at) => at !== undefined) && !((order[0] ?? 0) < (order[1] ?? 0) && (order[1] ?? 0) < (order[2] ?? 0))) wrong.push(`${code}: the fish's figures, the meal and the further figures not in the design's order`);
      const tasks = top('.w-tasks');
      const health = top('.w-health');
      if (tasks !== undefined && health !== undefined && health < tasks) wrong.push(`${code}: the treatments before the tasks`);
      // each term of the meal's line kept with its figure (REVIEW-1 L2: "Remaining" ended one line, "0.6 kg" began the
      // next); a point's state said in words beside its glyph
      for (const pair of Array.from(card.querySelectorAll<HTMLElement>('.monitor-line-pair'))) {
        const tops = new Set(Array.from(pair.getClientRects()).map((box) => Math.round(box.top)));
        if (tops.size > 1) wrong.push(`${code}: "${(pair.textContent ?? '').trim()}" breaks over lines`);
      }
      for (const state of Array.from(card.querySelectorAll<HTMLElement>('.monitor-point-state'))) {
        if (!(state.textContent ?? '').trim() || !state.querySelector('.monitor-shape') || state.getBoundingClientRect().width < 2) wrong.push(`${code}: a point's state without its word or glyph`);
      }
      // every sampling point says its values or "no data" under its name
      for (const point of Array.from(card.querySelectorAll<HTMLElement>('.monitor-point:has(> p.row-sub:first-child)'))) {
        const said = Boolean(point.querySelector('dt')) || point.querySelectorAll(':scope > p.row-sub').length > 1;
        if (!said) wrong.push(`${code}: the point "${(point.querySelector('p')?.textContent ?? '').trim()}" says nothing under its name`);
      }
    }
    return wrong;
  }, screen);
}

/** Every word of a card that lies outside the card (content running out of its card: review H2, review 2 N10), or
 *  outside the frame that holds it; a word in a frame that scrolls is that frame's (it is reached by scrolling). [] when
 *  every word is inside its card. */
function spills(tab: Page, root = '.monitor-grid'): Promise<string[]> {
  return tab.evaluate((selector) => {
    const wrong: string[] = [];
    for (const card of Array.from(document.querySelectorAll<HTMLElement>(`${selector} .monitor-card`))) {
      const frame = card.getBoundingClientRect();
      if (!frame.height) continue;
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      for (const node of Array.from(card.querySelectorAll<HTMLElement>('*'))) {
        if (node.closest('svg, .sr-only, [hidden]')) continue;
        const own = Array.from(node.childNodes).some((child) => child.nodeType === 3 && (child.textContent ?? '').trim());
        if (!own) continue;
        const box = node.getBoundingClientRect();
        if (!box.width || !box.height) continue;
        let scrolled = false;
        for (let up = node.parentElement; up && up !== card; up = up.parentElement) {
          const style = getComputedStyle(up);
          if (/(auto|scroll)/.test(style.overflowX + style.overflowY)) scrolled = true;
        }
        if (scrolled) continue;
        if (box.left < frame.left - 1.5 || box.right > frame.right + 1.5 || box.top < frame.top - 1.5 || box.bottom > frame.bottom + 1.5) {
          wrong.push(`${code}: "${(node.textContent ?? '').trim().slice(0, 30)}" outside its card`);
        }
      }
    }
    return wrong;
  }, root);
}

/** Every chart of a full-height card brought down to its least height (its reasons' region made as high as the card
 *  allows: the chart gives way first, down to cm-N): its words, labels and locator, that lie over one another; and
 *  whether it reached that height. [] when every chart there still reads. */
function chartAtItsLeast(tab: Page, root: string): Promise<string[]> {
  return tab.evaluate((selector) => {
    const wrong: string[] = [];
    for (const card of Array.from(document.querySelectorAll<HTMLElement>(`${selector} .monitor-card.is-fit[data-fill]`))) {
      const drawing = card.querySelector<HTMLElement>('.w-chart');
      const chart = drawing?.querySelector<SVGElement>('svg.monitor-chart-svg');
      const region = card.querySelector<HTMLElement>('.monitor-reasons');
      if (!drawing || !chart || !region || !card.getBoundingClientRect().height) continue;
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      const before = region.style.minHeight;
      region.style.minHeight = '40lh';
      const least = Number.parseFloat(getComputedStyle(drawing).minHeight);
      if (Math.abs(drawing.getBoundingClientRect().height - least) > 1) wrong.push(`${code}: the chart did not come down to its least height`);
      const words = Array.from(chart.querySelectorAll('text, .chart-locator')).map((node) => [node.textContent?.trim().slice(0, 16) ?? '', node.getBoundingClientRect()] as const)
        .filter(([, box]) => box.width > 0);
      words.forEach(([one, a], index) => words.slice(index + 1).forEach(([two, b]) => {
        if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) wrong.push(`${code}: "${one}" lies over "${two}" at the chart's least height`);
      }));
      region.style.minHeight = before;
    }
    return wrong;
  }, root);
}

/** Every Small card that folds its alerts without saying so (the coordinator's rule of 2026-11-28: a Small card stays
 *  one line, but never hides that alerts exist): a card in an alert state (critical, warning, no recent data) whose
 *  reasons are more than its line says ends in "N more alerts", N the folded ones (its title), in the card's tone, bold,
 *  whole and in sight in its line; a bare "+N" is for notes only. The cards on the screen (a wall's page). [] when every
 *  Small card says it. */
function smallSaid(tab: Page, root = '.monitor-grid'): Promise<string[]> {
  return tab.evaluate((selector) => {
    const wrong: string[] = [];
    for (const card of Array.from(document.querySelectorAll<HTMLElement>(`${selector} .monitor-card.is-fit:not([data-fill])`))) {
      const frame = card.getBoundingClientRect();
      if (!frame.height || frame.bottom <= 0 || frame.top >= innerHeight) continue;
      const code = card.querySelector('h3')?.textContent?.trim() ?? '?';
      const items = Array.from(card.querySelectorAll<HTMLElement>('.monitor-reasons > li'));
      // the value and the bound of its one line are never what gives way: the parameter's name and the point do
      // (REVIEW-FINAL F6); on a wall the line is one line
      const one = items[0];
      if (one?.classList.contains('monitor-reason-split') && document.documentElement.hasAttribute('data-wall')) {
        const room = (one.closest('.monitor-card-line') ?? card).getBoundingClientRect();
        const own = one.getBoundingClientRect();
        const name = one.querySelector<HTMLElement>('.monitor-name');
        const place = one.querySelector<HTMLElement>('.monitor-place');
        if (name && name.scrollWidth > name.clientWidth + 1 && place && place.getBoundingClientRect().width > 1) wrong.push(`${code}: "${(name.textContent ?? '').trim()}" gives way before the point's name`);
        for (const decided of Array.from(card.querySelectorAll<HTMLElement>('.monitor-decided-words'))) {
          // (whole, and inside its own cell: never over the next cell's figure)
          const cell = decided.closest('.w')?.getBoundingClientRect() ?? frame;
          const box = decided.getBoundingClientRect();
          if (!decided.offsetParent || decided.scrollWidth > decided.clientWidth + 1 || box.right > cell.right + 1 || box.bottom > cell.bottom + 1
              || box.bottom > frame.bottom + 1) wrong.push(`${code}: "${(decided.textContent ?? '').trim()}" is not whole in its cell`);
        }
        for (const part of Array.from(one.querySelectorAll<HTMLElement>('.monitor-figure, .monitor-bound'))) {
          const box = part.getBoundingClientRect();
          if (!box.width || box.right > own.right + 1 || box.right > room.right + 1 || box.right > frame.right + 1
              || part.scrollWidth > part.clientWidth + 1) wrong.push(`${code}: "${(part.textContent ?? '').trim()}" is cut`);
        }
      }
      const last = items.at(-1);
      if (items.length < 2 || !last) continue;
      const folded = (last.title || '').split(' · ').length;
      const said = (last.querySelector('.monitor-more-words, [aria-hidden="true"]')?.textContent ?? '').trim();
      if (!['critical', 'warning', 'blind'].includes(card.dataset.state ?? '')) {
        if (last.classList.contains('is-alert')) wrong.push(`${code}: its notes said as alerts ("${said}")`);
        continue;
      }
      if (!last.classList.contains('is-alert') || !said.includes(String(folded)) || /^\+/.test(said)) {
        wrong.push(`${code}: ${folded} alerts folded into "${said}"`);
        continue;
      }
      const box = last.getBoundingClientRect();
      const line = (last.closest('.monitor-card-line') ?? card).getBoundingClientRect();
      const list = (last.closest('.monitor-reasons') ?? card).getBoundingClientRect();
      const out = (outer: DOMRect): boolean => box.left < outer.left - 1 || box.right > outer.right + 1 || box.top < outer.top - 1 || box.bottom > outer.bottom + 1;
      if (!box.width || out(line) || out(list) || out(frame) || last.scrollWidth > last.clientWidth + 1) wrong.push(`${code}: "${said}" is not whole in sight`);
      if (!last.querySelector('a.monitor-reasons-link[href]')) wrong.push(`${code}: "${said}" is no link to the unit's page`);
      const style = getComputedStyle(last);
      if (Number.parseInt(style.fontWeight, 10) < 600) wrong.push(`${code}: "${said}" is not bold`);
      const first = items[0];
      if (first && card.dataset.state !== 'blind' && style.color !== getComputedStyle(first).color) wrong.push(`${code}: "${said}" is not in the card's tone (${style.color})`);
    }
    return wrong;
  }, root);
}

/** On the desk's Small cards: every value another fresh value decided says it whole on the line under its figure,
 *  inside its cell, over nothing (the shown value's own source and age give way to it), in two lines at most: a desk
 *  cell is narrower than "worst 4.50 · sample" at 1440 px (REVIEW-FINAL-3 F3-1: the words were cut and printed over
 *  the shown value's source). [] when every one does. */
function deskDecided(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    for (const words of Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .is-fit:not([data-fill]) .monitor-under-decided'))) {
      if (!words.offsetParent) { wrong.push('a decided value not shown on the desk'); continue; }
      const code = words.closest('article')?.querySelector('h3')?.textContent?.trim() ?? '?';
      const said = (words.textContent ?? '').trim();
      const box = words.getBoundingClientRect();
      const cell = words.closest('.w')?.getBoundingClientRect();
      const line = words.closest('dd');
      const own = line?.querySelector<HTMLElement>('.monitor-under-own')?.getBoundingClientRect();
      if (words.scrollWidth > words.clientWidth + 1 || (cell && (box.right > cell.right + 1 || box.left < cell.left - 1 || box.bottom > cell.bottom + 1))) wrong.push(`${code}: "${said}" is cut or out of its cell`);
      if (own && own.width > 0 && Math.min(own.right, box.right) - Math.max(own.left, box.left) > 1 && Math.min(own.bottom, box.bottom) - Math.max(own.top, box.top) > 1) wrong.push(`${code}: "${said}" lies over its value's own source`);
      if (line && line.getBoundingClientRect().height > Number.parseFloat(getComputedStyle(line).lineHeight) * 2.5) wrong.push(`${code}: the line under its figure is more than two lines`);
    }
    return wrong;
  });
}

/** Every value tile's label whose parameter's name is cut ("…") or out of its tile: the name never gives way, the
 *  same quantity in its other unit and "old" do first (REVIEW-FINAL-4 F4-5: TW-08's O₂ read "⊙… · 47.5 % old" on a
 *  wall). [] when every one is whole. */
function labelsWhole(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    for (const label of Array.from(document.querySelectorAll<HTMLElement>('.monitor-card:is(.is-fit, .is-big) .w-value dt > .monitor-label'))) {
      if (!label.offsetParent) continue;
      const code = label.closest('article')?.querySelector('h3')?.textContent?.trim() ?? '?';
      const box = label.getBoundingClientRect();
      const tile = label.closest('dl')?.getBoundingClientRect();
      if (label.scrollWidth > label.clientWidth + 1 || (tile && (box.right > tile.right + 1.5 || box.left < tile.left - 1.5))) {
        wrong.push(`${code}: "${(label.textContent ?? '').trim()}" is cut`);
      }
      // the other unit that carries the tile's alert (its shape before the name) is in sight, whole (REVIEW-FINAL-5 F5-1:
      // TW-08's critical 47.5 % gave way on the wall while "old" stayed)
      const beside = label.parentElement?.querySelector<HTMLElement>(':scope > .monitor-beside');
      const line = label.parentElement?.getBoundingClientRect();
      if (beside && label.querySelector('.monitor-shape') && line) {
        const own = beside.getBoundingClientRect();
        if (own.top < line.top - 1 || own.bottom > line.bottom + 1 || own.right > line.right + 1.5) {
          wrong.push(`${code}: its alerting "${(beside.textContent ?? '').trim()}" is not in sight`);
        }
      }
    }
    return wrong;
  });
}

/** Production units, the page the card's "N more alerts" opens (REVIEW-FINAL-4 F4-1, F4-2): its list's water columns
 *  in sight on a desk, and a value's "worst …" line never the reason the list or the drawer's water table scrolls
 *  sideways; the drawer's water values in sight beside their row heads. [] when they are. */
function unitsInSight(tab: Page, desk: boolean): Promise<string[]> {
  return tab.evaluate((desk) => {
    const wrong: string[] = [];
    const scroller = (node: Element | null): HTMLElement | null => {
      for (let up = node?.parentElement ?? null; up; up = up.parentElement) {
        if (['auto', 'scroll'].includes(getComputedStyle(up).overflowX)) return up;
      }
      return document.scrollingElement as HTMLElement | null;
    };
    // (the classic list's own line, or the new look's sub-line that ends with it: the island joins a cell's sub-lines)
    const worst = (root: Element): HTMLElement[] => Array.from(root.querySelectorAll<HTMLElement>('.wq-decided, .ui-cell-sub'))
      .filter((each) => (each.textContent ?? '').includes('worst '));
    const heads = Array.from(document.querySelectorAll<HTMLElement>('thead th')).filter((th) => /°C\)|O₂/.test(th.textContent ?? ''));
    const list = heads[0]?.closest('table');
    if (!list) wrong.push('no list with water columns');
    else {
      const wrap = scroller(list);
      const right = Math.min(innerWidth, wrap ? wrap.getBoundingClientRect().right : innerWidth);
      if (desk) for (const head of heads) if (head.getBoundingClientRect().right > right + 1) wrong.push(`the list's "${(head.textContent ?? '').trim()}" column is out of sight`);
      const lines = worst(list);
      if (!lines.length) wrong.push('the list says no "worst" value');
      const before = wrap?.scrollWidth ?? 0;
      for (const line of lines) line.style.display = 'none';
      const after = wrap?.scrollWidth ?? 0;
      for (const line of lines) line.style.display = '';
      if (before > after + 1) wrong.push(`the list's "worst" lines widen it by ${before - after} px`);
    }
    const water = document.querySelector<HTMLElement>('.water-drawer');
    if (water) {
      const wrap = scroller(water);
      const box = wrap?.getBoundingClientRect();
      if (wrap && wrap.scrollWidth > wrap.clientWidth + 1) wrong.push(`the drawer's water table scrolls sideways by ${wrap.scrollWidth - wrap.clientWidth} px`);
      for (const row of Array.from(water.querySelectorAll<HTMLElement>('tbody tr'))) {
        const value = row.querySelector<HTMLElement>('td:last-child');
        if (value && box && value.getBoundingClientRect().right > box.right + 1) wrong.push(`${(row.querySelector('th')?.firstChild?.textContent ?? '').trim()}: its value is out of sight`);
      }
    }
    return wrong;
  }, desk);
}

/** The cards of the grid that lie over one another (a Big card drawn over the Small cards under it: review H2). */
function overlapping(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const cards = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card'));
    const boxes = cards.map((card) => [card.querySelector('h3')?.textContent?.trim() ?? '?', card.getBoundingClientRect()] as const);
    const wrong: string[] = [];
    boxes.forEach(([a, one], index) => boxes.slice(index + 1).forEach(([b, two]) => {
      if (one.left < two.right - 1 && two.left < one.right - 1 && one.top < two.bottom - 1 && two.top < one.bottom - 1) wrong.push(`${a} over ${b}`);
    }));
    return wrong;
  });
}

/** Every control of the Big cards, the pane, the band and the overview's code links whose hit box is under 44 by 44 px
 *  (the brief's target): the box is found as the browser finds a tap, by what lies at each point around the control's
 *  middle (the control or something in it), across and down. [] when every one is a target. */
function smallTargets(tab: Page, only = ''): Promise<string[]> {
  return tab.evaluate((only) => {
    const selector = only || ['.monitor-card.is-fit h3 a', '.monitor-card.is-fit .monitor-flip', '.monitor-card.is-fit .monitor-view a',
                      '.monitor-card.is-fit[data-fill] .monitor-water-link', '.monitor-card.is-fit[data-fill] .monitor-reasons-link',
                      '.monitor-card.is-big :is(h3 a, .monitor-flip, .monitor-view a, .monitor-water-link)', '.monitor-dock-close', '.monitor-band .monitor-modes a',
                      '.monitor-band .monitor-view a'].join(', ');
    const wrong: string[] = [];
    // (each control is scrolled into the middle to be measured; a chart's frame that scrolls sideways is put back where
    // it stood after, so the checks after this one see the page as it was drawn: the view's links under a chart are
    // held at the frame's left, and centring them scrolled the frame on and on)
    const frames = Array.from(document.querySelectorAll<HTMLElement>('.monitor-chart[tabindex]')).map((frame) => [frame, frame.scrollLeft] as const);
    for (const control of Array.from(document.querySelectorAll<HTMLElement>(selector))) {
      if (!control.offsetParent) continue;
      control.scrollIntoView({ block: 'center', inline: 'center' });
      const box = control.getBoundingClientRect();
      if (box.width === 0) continue;
      const mine = (x: number, y: number): boolean => { const found = document.elementFromPoint(x, y); return found !== null && (found === control || control.contains(found)); };
      const x = box.left + box.width / 2;
      const y = box.top + Math.min(box.height / 2, 10);
      if (!mine(x, y)) { wrong.push(`${control.textContent?.trim() || control.id}: not reached at its middle`); continue; }
      const run = (dx: number, dy: number): number => { let n = 0; while (n < 80 && mine(x + dx * (n + 1), y + dy * (n + 1))) n += 1; return n; };
      const across = run(-1, 0) + run(1, 0) + 1;
      const down = run(0, -1) + run(0, 1) + 1;
      if (across < 44 || down < 44) wrong.push(`${(control.textContent ?? '').trim().slice(0, 20) || control.id}: ${across} x ${down} px`);
    }
    for (const [frame, left] of frames) frame.scrollLeft = left;
    return wrong;
  }, only);
}

/** The pane beside the overview, as the design's "Focus · the big card beside the overview": on a desk wide enough for a
 *  readable Big card and a column of Small cards, the pane stands at the right of the cards, beside them (never above
 *  them); its Close a target of at least 44 px (the brief's). [] when it does. */
function besideTheCards(tab: Page): Promise<string[]> {
  return tab.evaluate(() => {
    const wrong: string[] = [];
    const pane = document.querySelector('#monitor-dock .monitor-window')?.getBoundingClientRect();
    const cards = Array.from(document.querySelectorAll('.monitor-grid > .monitor-card')).map((card) => card.getBoundingClientRect());
    if (!pane || !cards.length) return ['no pane or no cards'];
    const right = Math.max(...cards.map((box) => box.right));
    const top = Math.min(...cards.map((box) => box.top));
    if (pane.left < right - 0.5) wrong.push(`the pane starts at ${pane.left}, the cards end at ${right}`);
    if (top > pane.bottom) wrong.push(`the cards start (${top}) under the pane (${pane.bottom})`);
    const close = document.querySelector('#monitor-dock .monitor-dock-close')?.getBoundingClientRect();
    if (!close || close.height < 44 || close.width < 44) wrong.push(`the pane's Close is ${close?.width} x ${close?.height}`);
    return wrong;
  });
}

// The six themes of the console: four days, two nights (core/theme.py).
const THEMES = ['industry', 'fjord', 'tang', 'laks', 'polarnatt', 'nordlys'] as const;

/** Card text under 4.5:1 in each of the six themes (`within`, as lowContrast), theme by theme; [] when none. */
async function lowInThemes(tab: Page, within?: string): Promise<string[]> {
  const low: string[] = [];
  for (const theme of THEMES) {
    await tab.evaluate((name) => { document.documentElement.dataset.theme = name; }, theme);
    low.push(...(await lowContrast(tab, within)).map((each) => `${theme}: ${each}`));
  }
  await tab.evaluate(() => { document.documentElement.dataset.theme = 'industry'; });
  return low;
}

interface Drawn { cards: number; links: number; states: string[]; glyphs: number; bare: number; sideways: number }

/** What the screen shows: its cards, their links to the water, their state words, the glyphs drawn and those not. */
function drawn(tab: Page, root = '.monitor-grid'): Promise<Drawn> {
  return tab.evaluate((selector) => {
    const cards = Array.from(document.querySelectorAll(`${selector} .monitor-card`));
    const shapes = Array.from(document.querySelectorAll(`${selector} .monitor-shape`)).filter((shape) => (shape as HTMLElement).offsetParent);
    return {
      cards: cards.length,
      links: cards.filter((card) => card.querySelector('a.monitor-water-link[href$="/water/"]')).length,
      states: cards.map((card) => card.querySelector('.monitor-state-word')?.textContent ?? ''),
      glyphs: shapes.filter((shape) => getComputedStyle(shape).maskImage.startsWith('url(')).length,
      bare: shapes.filter((shape) => { const box = shape.getBoundingClientRect(); return box.width < 6 || box.height < 6; }).length,
      sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    };
  }, root);
}

async function shot(tab: Page, name: string, full = true): Promise<void> {
  if (!process.env.SHOTS) return;
  mkdirSync(process.env.SHOTS, { recursive: true });
  await tab.screenshot({ path: join(process.env.SHOTS, `monitoring-${name}.png`), fullPage: full });
}

test('Operations › Monitoring screen in the new look, in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  assert.ok(existsSync(join(PAGES, 'index.json')), '.build/monitor-pages is missing: the Django tests write it (monitoring.tests.test_next_pages)');
  assert.ok(existsSync(join('static', 'js', 'poll.js')), 'npm run build first (static/js)');
  const index = JSON.parse(readFileSync(join(PAGES, 'index.json'), 'utf8')) as Record<string, Screen>;
  const server = await serve(index);
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  // (one page at a time: a page a failed check left open would go on polling the stub for another screen)
  const open = async (key: string, width: number, height: number): Promise<{ tab: Page; violations: string[] }> => {
    await Promise.all(browser.contexts().flatMap((context) => context.pages()).map((page) => page.close()));
    // (reduced motion: the rail is never caught half way through its width's transition, which once looked like a
    // squeezed rail in a screenshot)
    const tab = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' });
    const violations = await watchCsp(tab);
    await tab.goto(`${origin}/page/${key}`);
    return { tab, violations };
  };
  try {
    for (const language of LANGUAGES) {
      for (const screen of ['small', 'simple', 'detailed', 'big', 'operator', 'mixed']) {
        // every language: Small, Simple and Big (the Big card's tiles hold the longest words: Norwegian, Turkish)
        // (and Detailed, whose every parameter shows their longest names: REVIEW-3 R3-L3)
        if (language !== 'en' && !['small', 'simple', 'detailed', 'big'].includes(screen)) continue;
        // (the board that mixes Small and Big cards at a tablet's width too: review H2)
        // (Simple and Detailed on a phone of 360 px too: a card under 20 rem, its sources under its values: R3-L3)
        for (const width of screen === 'mixed' ? [1440, 1920, 1024, 640, 390] : ['simple', 'detailed'].includes(screen) ? [1440, 1920, 390, 360] : [1440, 1920, 390]) {
          await t.test(`${screen} ${language} at ${width} px: the cards, their links and glyphs, CSP, axe, 4.5:1`, async () => {
            mode = 'cards';
            const key = `${screen}-${language}`;
            const { tab, violations } = await open(key, width, 900);
            await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
            const seen = await drawn(tab);
            assert.ok(seen.cards >= 7, `${seen.cards} cards`);
            assert.equal(seen.links, seen.cards, 'every card links its tank\'s water');
            assert.ok(seen.states.every(Boolean), 'every card says its state');
            if (!['small', 'big', 'mixed'].includes(screen)) {
              // the design's card (monitoring/_card_next.html): every card, its Deffeyes chart's button among the actions
              // at its foot (it opens the unit's chart in the movable window), shown
              const flowing = await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card'))
                .map((card) => [card.classList.contains('is-next'),
                  Boolean(card.querySelector<HTMLElement>('.monitor-card-actions > button[data-window]')?.offsetParent)]));
              assert.ok(flowing.every(([next, chart]) => next && chart), JSON.stringify(flowing));
              if (['simple', 'detailed'].includes(screen)) assert.deepEqual(await designFlow(tab, screen), [], 'the design’s cards that flow: its columns, each row as tall as its longest card');
              assert.deepEqual(await pointLabelsWhole(tab), [], 'no label of a value broken inside a word');
              assert.deepEqual(await designParts(tab), [], 'the design\u2019s chips, figures, density bar, meal squares and words, and points');
            }
            if (width >= 1100) {
              // the rail keeps its width beside the top bar, whatever the strip says (its alarms sentence is long here)
              const rail = await tab.evaluate(() => [document.querySelector('.rail')?.getBoundingClientRect().width ?? 0,
                Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--rail-w'))]);
              assert.ok(Math.abs((rail[0] ?? 0) - (rail[1] ?? 0)) < 0.5, `the rail is ${rail[0]} px, not ${rail[1]}`);
            }
            assert.deepEqual(await uncut(tab), [], 'a code, a state word, a figure, the saturation, "old", the figure and bound of a reason are never cut; the cards are one size');
            if (screen === 'big' || screen === 'mixed') {
              assert.deepEqual(await bigCards(tab), [], 'the Big card of the design, nothing of it cut');
              if (screen === 'big') assert.deepEqual(await designBig(tab), [], 'the design’s Big card on the desk: its order, its values four to a line, two cards to a row');
              assert.deepEqual(await overlapping(tab), [], 'no card lies over another');
              assert.deepEqual(await spills(tab), [], 'nothing of a card runs out of it');
              if (width === 1440) assert.deepEqual(await lowInThemes(tab), [], 'Big card text under 4.5:1 in a theme');
            }
            if (screen === 'mixed') {
              // a Small card keeps its one size beside a Big one, whatever row it stands in
              const small = await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .is-fit:not([data-fill])'))
                .map((card) => Math.round(card.getBoundingClientRect().height)));
              assert.ok(small.length >= 5 && new Set(small).size === 1, `Small card heights ${small}`);
            }
            if (['small', 'big', 'mixed'].includes(screen)) assert.deepEqual(await smallTargets(tab), [], 'every control a 44 px target');
            if (['small', 'mixed'].includes(screen)) assert.deepEqual(await smallSaid(tab), [], 'a Small card never hides that alerts exist');
            if (['small', 'mixed'].includes(screen)) assert.deepEqual(await deskDecided(tab), [], 'a decided value whole at the end of its line, over nothing');
            if (screen === 'big' && width < 640) {
              // on a phone the chart's frame scrolls: the water's mark is in sight in it (frontend/chartframe.ts)
              const hidden = await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-chart[tabindex]'))
                .filter((frame) => frame.scrollWidth > frame.clientWidth + 1).flatMap((frame) => {
                  const box = frame.getBoundingClientRect();
                  const mark = frame.querySelector('.chart-water')?.getBoundingClientRect();
                  return mark && (mark.left < box.left || mark.right > box.right) ? [frame.closest('article')?.querySelector('h3')?.textContent?.trim() ?? '?'] : [];
                }));
              assert.deepEqual(hidden, [], 'the water\u2019s mark in sight in a chart that scrolls');
            }
            assert.ok(seen.glyphs > 0, 'the state glyphs are drawn');
            assert.equal(seen.bare, 0, 'no glyph is a speck');
            assert.deepEqual(seen.sideways ? await sideways(tab) : [], [], `nothing scrolls sideways (${seen.sideways} px)`);
            assert.deepEqual(await lowContrast(tab), [], 'card text under 4.5:1');
            assert.deepEqual(await axeFindings(tab, origin), [], 'axe');
            assert.deepEqual(violations, [], 'CSP violations');
            await shot(tab, `${key}-${width}`);
            await tab.close();
          });
        }
      }
    }

    // the design's Big card in the states the world's Big screen has not (REVIEW-1 M5; monitoring/tests/test_next_pages.py
    // keeps them): a withdrawal in force and the chart's source that could not be read, and a person who may read the
    // stock but not the water; each said whole, nothing of the card cut
    // a card flipped to Detailed on the Simple screen keeps the screen's columns, the design's by the screen's mode
    // (REVIEW-1 M5: one flipped card made every row of the screen two cards instead of three)
    for (const width of [1440, 1920]) {
      await t.test(`simple-flip-en at ${width} px: a card flipped to Detailed keeps the Simple screen's columns`, async () => {
        mode = 'cards';
        const { tab, violations } = await open('simple-flip-en', width, 900);
        await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        assert.deepEqual(await uncut(tab), [], 'nothing cut that must never be');
        assert.deepEqual(await designFlow(tab, 'simple'), [], 'the Simple screen\u2019s columns, a flipped card among them');
        assert.deepEqual(violations, [], 'CSP violations');
        await shot(tab, `simple-flip-en-${width}`);
        await tab.close();
      });
    }
    // a board of a fixed card width keeps it, its cards Detailed and its address asking for Detailed by hand: the
    // screen's mode sizes the columns of the automatic width only (REVIEW-2 R2-L4)
    for (const [key, least] of [['board-compact-en', '17rem'], ['board-comfortable-en', '28rem'], ['board-compact-nb', '17rem'],
      ['board-compact-tr', '17rem'], ['board-auto-detailed-en', '']] as const) {
      for (const width of [1440, 1920]) {
        await t.test(`${key} at ${width} px: the board's card width wins over the screen's mode`, async () => {
          mode = 'cards';
          const { tab, violations } = await open(key, width, 900);
          await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
          assert.deepEqual(await uncut(tab), [], 'nothing cut that must never be');
          // (the automatic width: its Detailed cards in Simple's columns, the board's screen: REVIEW-2 R2-L4, R3-L6)
          if (least) assert.deepEqual(await boardWidth(tab, least), [], 'the board\u2019s card width');
          else assert.deepEqual(await designFlow(tab, 'simple'), [], 'a board of Detailed cards at the automatic width: Simple\u2019s columns');
          assert.deepEqual(await sideways(tab), [], 'nothing scrolls sideways');
          assert.deepEqual(await designParts(tab), [], 'the design\u2019s chips, figures, density bar, meal squares and words, and points');
          assert.deepEqual(await pointLabelsWhole(tab), [], 'no label of a value broken inside a word, at the board\u2019s width too');
          assert.deepEqual(violations, [], 'CSP violations');
          await shot(tab, `${key}-${width}`);
          await tab.close();
        });
      }
    }

    for (const key of ['big-states-en', 'big-reader-en']) {
      for (const width of [1440, 390]) {
        await t.test(`${key} at ${width} px: the design's Big card with a withdrawal, a source that could not be read, a reader without the water`, async () => {
          mode = 'cards';
          const { tab, violations } = await open(key, width, 900);
          await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
          assert.deepEqual(await uncut(tab), [], 'nothing cut that must never be');
          assert.deepEqual(await bigCards(tab), [], 'the Big card of the design, nothing of it cut');
          assert.deepEqual(await designBig(tab), [], 'the design’s Big card on the desk, what it may not say whole');
          assert.deepEqual(await spills(tab), [], 'nothing of a card runs out of it');
          assert.deepEqual(await smallTargets(tab), [], 'every control a 44 px target');
          assert.deepEqual(await lowContrast(tab), [], 'card text under 4.5:1');
          assert.deepEqual(await axeFindings(tab, origin), [], 'axe');
          assert.deepEqual(violations, [], 'CSP violations');
          await shot(tab, `${key}-${width}`);
          await tab.close();
        });
      }
    }

    await t.test('the safety cues of the new look: the edge of each state, the hatch of an old value, the glyphs, the hatch in six themes', async () => {
      mode = 'cards';
      const { tab } = await open('small-en', 1440, 900);
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
      const cues = await tab.evaluate(() => {
        const cards = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card'));
        const edge: Record<string, string> = {};
        for (const card of cards) edge[card.dataset.state ?? ''] = getComputedStyle(card).borderLeftStyle;
        const stale = cards.filter((card) => card.hasAttribute('data-stale')).map((card) => getComputedStyle(card).backgroundImage);
        const masks = new Map<string, string>();
        for (const card of cards) {
          const shape = card.querySelector('.monitor-state .monitor-shape');
          if (shape) masks.set(card.dataset.state ?? '', getComputedStyle(shape).maskImage);
        }
        return { edge, stale, masks: Array.from(masks.entries()) };
      });
      // the classic look's edge style of each state: dashed for no recent data and no limit, dotted for empty
      assert.deepEqual([cues.edge.blind, cues.edge.unjudged, cues.edge.empty, cues.edge.critical, cues.edge.ok],
                       ['dashed', 'dashed', 'dotted', 'solid', 'solid']);
      // a card whose value is old keeps its hatch strip (an old critical, TW-08, and the blind ones)
      assert.ok(cues.stale.length >= 2 && cues.stale.every((image) => image.includes('gradient')), cues.stale.join(' | '));
      // one glyph of its own for each of the seven states
      assert.equal(cues.masks.length, 7);
      assert.equal(new Set(cues.masks.map(([, mask]) => mask)).size, 7);
      // the blind head's hatch reads in the six themes (its stripe against the plate)
      for (const theme of ['fjord', 'industry', 'polarnatt', 'nordlys', 'tang', 'laks']) {
        const ratio = await tab.evaluate((name) => {
          document.documentElement.dataset.theme = name;
          const card = document.querySelector('.monitor-grid > article.monitor-blind') as HTMLElement;
          const probe = document.createElement('i');
          card.append(probe);
          const colour = (value: string): number[] => {
            probe.style.setProperty('color', value);
            const text = getComputedStyle(probe).color;
            const found = (text.match(/[0-9.]+/g) ?? []).slice(0, 3).map(Number);
            return text.startsWith('color(') ? found.map((each) => each * 255) : found;
          };
          const lum = ([r = 0, g = 0, b = 0]: number[]): number => {
            const c = [r, g, b].map((v) => { const x = v / 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
            return 0.2126 * (c[0] ?? 0) + 0.7152 * (c[1] ?? 0) + 0.0722 * (c[2] ?? 0);
          };
          const [high, low] = [lum(colour('var(--hatch)')), lum(colour('var(--plate)'))].sort((a, b) => b - a);
          probe.remove();
          return ((high ?? 0) + 0.05) / ((low ?? 0) + 0.05);
        }, theme);
        assert.ok(ratio >= 1.5, `the hatch in ${theme}: ${ratio.toFixed(2)}:1`);
        // ... and the text on it still at 4.5:1 (review round 2, B4)
        assert.deepEqual(await lowContrast(tab, '.monitor-grid > .monitor-blind > .monitor-card-head *'), [], `text on the hatch in ${theme}`);
      }
      await tab.close();
      // without glyphs.css (a sheet that did not load): the classic shapes, never seven identical squares
      noGlyphs = true;
      try {
        const bare = await open('small-en', 1440, 900);
        await bare.tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        const shapes = await bare.tab.evaluate(() => Array.from(new Set(Array.from(document.querySelectorAll<HTMLElement>(
          '.monitor-grid > .monitor-card .monitor-state .monitor-shape')).map((shape) => {
          const style = getComputedStyle(shape);
          return [style.clipPath, style.borderStyle, style.borderRadius, style.backgroundColor === 'rgba(0, 0, 0, 0)'].join(' ');
        }))));
        assert.ok(shapes.length >= 5, shapes.join(' | '));
        await bare.tab.close();
      } finally {
        noGlyphs = false;
      }
    });

    await t.test('the Big card: its water as tiles where the server says, wherever the table\'s head stands; the hatch reads in six themes', async () => {
      mode = 'cards';
      // (a wall of Big cards: the fitted card, whose water's tiles are the server's answer; the desk's design Big card
      // draws every value as a tile: designBig)
      const { tab } = await open('wall-big-en', 1920, 1080);
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
      // a table whose head stands last, and one with no head: the tiles are what the server said, nothing else
      const moved = await tab.evaluate(() => {
        const tables = Array.from(document.querySelectorAll<HTMLElement>('.monitor-rows[data-tiles] > [role="table"]'));
        const [first, second] = tables;
        const head = (table: HTMLElement | undefined): HTMLElement | null => table?.querySelector(':scope > [role="row"]:has(> [role="columnheader"])') ?? null;
        const one = head(first);
        if (one && first) first.append(one);
        head(second)?.remove();
        return tables.length;
      });
      assert.ok(moved >= 2, `${moved} tables of tiles`);
      assert.deepEqual(await bigCards(tab), [], 'tiles with the head last or missing');
      for (const theme of THEMES) {
        const ratio = await tab.evaluate((name) => {
          document.documentElement.dataset.theme = name;
          const parse = (value: string): number[] => (value.match(/[\d.]+/g) ?? []).slice(0, 3).map(Number);
          const lum = ([r = 0, g = 0, b = 0]: number[]): number => {
            const c = [r, g, b].map((v) => { const x = v / 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
            return 0.2126 * (c[0] ?? 0) + 0.7152 * (c[1] ?? 0) + 0.0722 * (c[2] ?? 0);
          };
          const line = document.querySelector('.monitor-hatch-line');
          const ground = document.querySelector('.monitor-hatch-ground');
          if (!line || !ground) return 0;
          const [high, low] = [lum(parse(getComputedStyle(line).stroke)), lum(parse(getComputedStyle(ground).fill))].sort((a, b) => b - a);
          return ((high ?? 0) + 0.05) / ((low ?? 0) + 0.05);
        }, theme);
        assert.ok(ratio >= 3, `the hatch in ${theme}: ${ratio.toFixed(2)}:1`);
      }
      await tab.close();
    });

    await t.test('high contrast (forced colours): the chart\u2019s mark in the system\u2019s text colour, an old one hollow', async () => {
      mode = 'cards';
      const { tab } = await open('big-en', 1440, 900);
      await tab.emulateMedia({ forcedColors: 'active' });
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
      const marks = await tab.evaluate(() => {
        const probe = document.createElement('i');
        document.body.append(probe);
        probe.style.color = 'CanvasText';
        const text = getComputedStyle(probe).color;
        probe.style.color = 'Canvas';
        const ground = getComputedStyle(probe).color;
        probe.remove();
        return Array.from(document.querySelectorAll<SVGElement>('.monitor-grid svg.monitor-chart-svg.is-critical')).map((chart) => ({
          code: chart.closest('article')?.querySelector('h3')?.textContent?.trim(), old: chart.classList.contains('is-old'),
          fill: getComputedStyle(chart.querySelector('.chart-water') as Element).fill, text, ground }));
      });
      assert.ok(marks.some((mark) => mark.old) && marks.some((mark) => !mark.old), JSON.stringify(marks));
      for (const mark of marks) assert.equal(mark.fill, mark.old ? mark.ground : mark.text, `${mark.code}: ${JSON.stringify(mark)}`);
      await tab.close();
    });

    await t.test('the pane: the Big card of the unit gone into, beside the Small cards', async () => {
      mode = 'cards';
      for (const [width, height] of [[1440, 900], [1920, 1080]] as const) {
        const { tab, violations } = await open('pane-en', width, height);
        await tab.waitForSelector('.monitor-dock [data-poll-state="live"] .monitor-card.is-fit');
        await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        const pane = await drawn(tab, '.monitor-dock');
        assert.equal(pane.cards, 1);
        assert.deepEqual(await smallTargets(tab), [], 'every control a 44 px target');
        assert.deepEqual(await besideTheCards(tab), [], 'the pane beside the overview, as the design’s');
        assert.deepEqual(await bigCards(tab, '.monitor-dock'), [], 'the pane’s Big card is the design’s, nothing of it cut');
        assert.deepEqual(await lowInThemes(tab), [], 'card text under 4.5:1 in a theme, the pane’s too');
        assert.equal(pane.links, 1, 'the pane\'s card links its tank\'s water');
        assert.equal(await tab.locator('.monitor-dock a.monitor-water-link[id^="pane-water-"]').count(), 1, 'its own id');
        assert.deepEqual(await lowContrast(tab), [], 'card text under 4.5:1');
        assert.deepEqual(await axeFindings(tab, origin), [], 'axe');
        assert.deepEqual(violations, [], 'CSP violations');
        await shot(tab, `pane-en-${width}`);
        await tab.close();
      }
    });

    for (const language of LANGUAGES) {
      for (const [name, width, height] of [...['pane-tw08', 'pane-tw09', 'pane-tw12', 'pane-tw10', 'pane-tw11', 'pane-tw01', 'pane-tw14', 'pane-tw15', 'pane-tw16']
        .map((each) => [each, 1440, 900] as const), ...['pane-tw15', 'pane-tw16'].flatMap((each) => [[each, 1920, 1080], [each, 3840, 2160]] as const)]) {
        await t.test(`${name} ${language} at ${width}x${height}: the pane's Big card of an old, a many-valued, an old acid water, many alerts`, async () => {
          mode = 'cards';
          const { tab, violations } = await open(`${name}-${language}`, width, height);
          await tab.waitForSelector('.monitor-dock [data-poll-state="live"] .monitor-card.is-fit');
          await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
          assert.deepEqual(await bigCards(tab, '.monitor-dock'), [], 'the pane\u2019s Big card, nothing of it cut');
          assert.deepEqual(await spills(tab, '.monitor-dock'), [], 'nothing of the pane\u2019s card runs out of it');
          assert.deepEqual(await chartAtItsLeast(tab, '.monitor-dock'), [], 'the chart at its least height still reads');
          assert.deepEqual(await besideTheCards(tab), [], 'beside the cards');
          assert.deepEqual(await smallTargets(tab), [], 'every control a 44 px target');
          assert.deepEqual(await lowContrast(tab), [], 'card text under 4.5:1');
          assert.deepEqual(violations, [], 'CSP violations');
          if (language === 'en') await shot(tab, `${name}-en-${width}`);
          await tab.close();
        });
      }
      for (const [width, height] of [[1920, 1080], [3840, 2160]] as const) {
        await t.test(`the wall of Big cards ${language} at ${width}x${height}: its notices a row of their own, every card whole`, async () => {
          mode = 'cards';
          const { tab, violations } = await open(`wall-big-${language}`, width, height);
          await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
          await tab.waitForFunction(() => document.querySelector('.monitor-grid')?.hasAttribute('data-page'));
          // every page of the wall (it opens on the page of its worst card): to the first, then each in turn
          const pages = Number(await tab.evaluate(() => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.pageCount ?? '1'));
          const at = (): Promise<number> => tab.evaluate(() => Number(document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page ?? '1'));
          for (let guard = 0; guard < pages && (await at()) > 1; guard += 1) await tab.keyboard.press('PageUp');
          assert.equal(await at(), 1);
          for (let page = 1; page <= pages; page += 1) {
            if (page > 1) {
              await tab.keyboard.press('PageDown');
              await tab.waitForFunction((wanted) => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page === String(wanted), page);
            }
          const seen = await tab.evaluate(() => {
            const grid = document.querySelector('.monitor-grid') as HTMLElement;
            const notices = Array.from(document.querySelectorAll<HTMLElement>('.content > .alarm-watch > p'));
            // (the wall turns its pages inside the grid: what must hold is that every card on the screen lies whole in the
            // grid's room, under the band, and that the page itself does not scroll)
            const room = grid.getBoundingClientRect();
            const band = (grid.querySelector('.monitor-band') as HTMLElement).getBoundingClientRect();
            const cut = Array.from(grid.querySelectorAll<HTMLElement>(':scope > .monitor-card')).filter((card) => {
              const box = card.getBoundingClientRect();
              return box.height > 0 && box.bottom > band.bottom + 1 && box.top < room.bottom - 1 && (box.top < band.bottom - 1 || box.bottom > room.bottom + 1);
            }).map((card) => card.querySelector('h3')?.textContent?.trim());
            return { scrolls: document.documentElement.scrollHeight > innerHeight + 1, cut,
                     notices: notices.length, above: notices.every((notice) => notice.getBoundingClientRect().bottom <= grid.getBoundingClientRect().top + 0.5),
                     shown: Array.from(grid.querySelectorAll<HTMLElement>(':scope > .monitor-card'))
                       .filter((card) => { const box = card.getBoundingClientRect(); return box.height > 0 && box.bottom > 0 && box.top < innerHeight; }).length };
          });
          assert.ok(seen.notices >= 1, 'the alarms\u2019 notices are on the wall');
          assert.ok(seen.above, 'the notices stand above the grid');
          assert.equal(seen.scrolls, false, 'the wall is one screen');
          assert.deepEqual(seen.cut, [], 'the cards of the page shown are whole in the grid’s room');
          assert.ok(seen.shown >= 1, `${seen.shown} cards on the screen`);
          assert.deepEqual(await bigCards(tab), [], `page ${page}: every Big card whole, its foot in sight`);
          assert.deepEqual(await spills(tab), [], `page ${page}: nothing of a card runs out of it`);
          assert.deepEqual(await chartAtItsLeast(tab, '.monitor-grid'), [], `page ${page}: the chart at its least height still reads`);
          assert.deepEqual(await bigCards(tab), [], `page ${page}: every Big card whole again`);
          assert.deepEqual(await covered(tab), [], 'nothing lies over the band, a state word or the buttons of the wall');
          }
          assert.deepEqual(violations, [], 'CSP violations');
          if (language === 'en') await shot(tab, `wall-big-en-${width}`, false);
          await tab.close();
        });
      }
    }

    for (const [language, width, height] of [['en', 1920, 1080], ['en', 3840, 2160], ['nb', 1920, 1080], ['tr', 1920, 1080]] as const) {
      await t.test(`the wall of Small cards ${language} at ${width}x${height}: one screen, nothing scrolls, no text under 11 px, no alert hidden`, async () => {
        mode = 'cards';
        const { tab, violations } = await open(`wall-${language}`, width, height);
        await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        await tab.waitForFunction(() => document.querySelector('.monitor-grid')?.hasAttribute('data-page'));
        // every page of the wall: no Small card on it hides that it has more alerts (a wall nobody can hover)
        const pages = Number(await tab.evaluate(() => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.pageCount ?? '1'));
        const at = (): Promise<number> => tab.evaluate(() => Number(document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page ?? '1'));
        for (let guard = 0; guard < pages && (await at()) > 1; guard += 1) await tab.keyboard.press('PageUp');
        const codes = new Set<string>();
        for (let page = 1; page <= pages; page += 1) {
          if (page > 1) {
            await tab.keyboard.press('PageDown');
            await tab.waitForFunction((wanted) => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page === String(wanted), page);
          }
          assert.deepEqual(await smallSaid(tab), [], `page ${page}: a Small card never hides that alerts exist`);
          for (const code of await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card')).filter((card) => {
            const box = card.getBoundingClientRect();
            return box.height > 0 && box.bottom > 0 && box.top < innerHeight;
          }).map((card) => card.querySelector('h3')?.textContent?.trim() ?? ''))) codes.add(code);
        }
        assert.ok(codes.has('TW-14') && codes.has('TW-15'), `the walls' pages show TW-14 and TW-15: ${[...codes]}`);
        for (let guard = 0; guard < pages && (await at()) > 1; guard += 1) await tab.keyboard.press('PageUp');
        const seen = await tab.evaluate(() => {
          const cards = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card'));
          let smallest = 1000;
          for (const card of cards) {
            for (const element of card.querySelectorAll('*')) {
              const own = Array.from(element.childNodes).some((node) => node.nodeType === 3 && (node.textContent ?? '').trim());
              if (!own || element.closest('svg, .sr-only') || !(element as HTMLElement).offsetParent) continue;
              smallest = Math.min(smallest, parseFloat(getComputedStyle(element).fontSize));
            }
          }
          return { scrolls: document.documentElement.scrollHeight > window.innerHeight + 1
                     || document.documentElement.scrollWidth > window.innerWidth + 1,
                   smallest, links: cards.filter((card) => card.querySelector('a.monitor-water-link')).length, cards: cards.length };
        });
        assert.equal(seen.scrolls, false, 'the wall is one screen');
        assert.ok(seen.smallest >= 11, `the smallest text is ${seen.smallest} px`);
        assert.equal(seen.links, seen.cards);
        assert.deepEqual(await covered(tab), [], 'nothing lies over the band, a state word or the buttons of the wall');
        assert.deepEqual(violations, [], 'CSP violations');
        if (language === 'en') await shot(tab, `wall-en-${width}`, false);
        await tab.close();
      });
    }

    for (const language of LANGUAGES) {
      await t.test(`the CLASSIC wall of Small cards ${language} (the default look): no card hides that alerts exist`, async () => {
        mode = 'cards';
        const { tab, violations } = await open(`wall-classic-${language}`, 1920, 1080);
        await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        await tab.waitForFunction(() => document.querySelector('.monitor-grid')?.hasAttribute('data-page'));
        assert.equal(await tab.evaluate(() => document.documentElement.dataset.ui ?? ''), '', 'the classic look');
        const pages = Number(await tab.evaluate(() => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.pageCount ?? '1'));
        const at = (): Promise<number> => tab.evaluate(() => Number(document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page ?? '1'));
        for (let guard = 0; guard < pages && (await at()) > 1; guard += 1) await tab.keyboard.press('PageUp');
        const codes = new Set<string>();
        for (let page = 1; page <= pages; page += 1) {
          if (page > 1) {
            await tab.keyboard.press('PageDown');
            await tab.waitForFunction((wanted) => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page === String(wanted), page);
          }
          assert.deepEqual(await smallSaid(tab), [], `page ${page}: a Small card never hides that alerts exist`);
          for (const code of await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card')).filter((card) => {
            const box = card.getBoundingClientRect();
            return box.height > 0 && box.bottom > 0 && box.top < innerHeight;
          }).map((card) => card.querySelector('h3')?.textContent?.trim() ?? ''))) codes.add(code);
        }
        assert.ok(['TW-14', 'TW-15', 'TW-16'].every((code) => codes.has(code)), `the wall's pages: ${[...codes]}`);
        assert.deepEqual(violations, [], 'CSP violations');
        if (language === 'en') await shot(tab, 'wall-classic-en-1920', false);
        await tab.close();
      });
    }

    for (const [language, width, height] of [['en', 1920, 1080], ['en', 3840, 2160], ['nb', 1920, 1080], ['tr', 1920, 1080]] as const) {
      await t.test(`the CLASSIC wall of Big cards ${language} at ${width}x${height}: its reasons wrap and fold, nothing of a card runs out of it`, async () => {
        mode = 'cards';
        const { tab, violations } = await open(`wall-big-classic-${language}`, width, height);
        await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        await tab.waitForFunction(() => document.querySelector('.monitor-grid')?.hasAttribute('data-page'));
        assert.equal(await tab.evaluate(() => document.documentElement.dataset.ui ?? ''), '', 'the classic look');
        const pages = Number(await tab.evaluate(() => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.pageCount ?? '1'));
        const at = (): Promise<number> => tab.evaluate(() => Number(document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page ?? '1'));
        for (let guard = 0; guard < pages && (await at()) > 1; guard += 1) await tab.keyboard.press('PageUp');
        const codes = new Set<string>();
        for (let page = 1; page <= pages; page += 1) {
          if (page > 1) {
            await tab.keyboard.press('PageDown');
            await tab.waitForFunction((wanted) => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.page === String(wanted), page);
          }
          // (the cards the page shows, read before the target check scrolls each fold's link into view: that scroll
          // moves the wall off its page, and the page read after it is the last link's, not this one's)
          for (const code of await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card')).filter((card) => {
            const box = card.getBoundingClientRect();
            return box.height > 0 && box.bottom > 0 && box.top < innerHeight;
          }).map((card) => card.querySelector('h3')?.textContent?.trim() ?? ''))) codes.add(code);
          assert.deepEqual(await spills(tab), [], `page ${page}: nothing of a card runs out of it`);
          assert.deepEqual(await bigCards(tab, '.monitor-grid', false), [], `page ${page}: every Big card's reasons in its region, nothing of a widget cut`);
          assert.deepEqual(await smallTargets(tab, '.monitor-card.is-fit[data-fill] .monitor-reasons-link'), [], `page ${page}: the fold's link a 44 px target`);
        }
        assert.ok(['TW-15', 'TW-16'].every((code) => codes.has(code)), `the wall's pages: ${[...codes]}`);
        assert.deepEqual(violations, [], 'CSP violations');
        if (language === 'en') await shot(tab, `wall-big-classic-en-${width}`, false);
        await tab.close();
      });
    }

    await t.test('the guard: where a Big card\u2019s reasons take more than the server said, the chart gives way before anything else is cut', async (st) => {
      mode = 'cards';
      // (CARDFIT_REPEAT runs the cases again and again, to prove the guard steady, every failure said together:
      // test-reliability REVIEW-1 T1-7)
      const failures: string[] = [];
      // (the cases, and the chartless ones again with the card's head 1 to 19 px taller: the room left after the last
      // fold sweeps through less than the notice's one line, the condition the guard once ended a line over in; one
      // more reason only moves the slack by a whole reason: REVIEW-cardfit-flake-1 C1-1)
      const cases: [string, string, number, number, boolean, number, number][] = [
        ['pane-tw15-en', '.monitor-dock', 1440, 900, false, 6, 0], ['wall-big-classic-en', '.monitor-grid', 1920, 1080, false, 6, 0],
        ['wall-big-en', '.monitor-grid', 1920, 1080, false, 6, 0], ['pane-tw15-en', '.monitor-dock', 1440, 900, true, 20, 0],
        ['wall-big-en', '.monitor-grid', 1920, 1080, true, 20, 0]];
      for (let shift = 1; shift <= 19; shift += 2) {
        cases.push(['wall-big-en', '.monitor-grid', 1920, 1080, true, 20, shift], ['pane-tw15-en', '.monitor-dock', 1440, 900, true, 20, shift]);
      }
      for (let round = 1; round <= Math.max(1, Number(process.env.CARDFIT_REPEAT ?? '1') || 1); round += 1)
      for (const [key, root, width, height, chartless, copies, shift] of cases) {
        const { tab } = await open(key, width, height);
        await tab.waitForSelector(`${root} .monitor-card.is-fit[data-fill]`);
        await tab.waitForTimeout(300);
        const code = await tab.evaluate(([selector, chartless, copies, shift]) => {
          const card = Array.from(document.querySelectorAll<HTMLElement>(`${selector} .monitor-card.is-fit[data-fill]`)).find((each) => {
            const box = each.getBoundingClientRect();
            return box.height > 0 && box.bottom > 0 && box.top < innerHeight && each.querySelector('.w-chart');
          });
          const region = card?.querySelector<HTMLElement>('.monitor-reasons');
          const first = region?.querySelector<HTMLElement>(':scope > li');
          if (!card || !region || !first) return '';
          // (the server folded nothing: every reason shown, the notice hidden; the guard must count the notice's line it
          // will reveal, never reveal it after the fit: REVIEW-cardfit-flake-1 C1-1)
          for (const item of Array.from(region.querySelectorAll<HTMLElement>(':scope > li'))) item.removeAttribute('data-more');
          const notice = card.querySelector<HTMLElement>('.monitor-reasons-more');
          if (notice) notice.hidden = true;
          const head = card.querySelector<HTMLElement>('.monitor-card-head');
          if (head && shift) head.style.paddingBottom = `${shift}px`;
          // (reasons the server counted short, as a farm's long point names in capitals might be: a card without a chart
          // has its room to give first, so it takes more)
          for (let n = 0; n < copies; n += 1) {
            const copy = first.cloneNode(true) as HTMLElement;
            copy.removeAttribute('data-more');
            copy.textContent = 'WWWW MMMM '.repeat(14);
            region.append(copy);
          }
          // (a farm's template without a chart: nothing to give, so the card folds a reason more: REVIEW-FINAL-2 N3)
          if (chartless) card.querySelector('.w-chart')?.remove();
          // (re-checked on the events that lay a card out again, never only on a poll: REVIEW-FINAL-2 N4)
          document.dispatchEvent(new CustomEvent('dock:changed'));
          return card.querySelector('h3')?.textContent?.trim() ?? '?';
        }, [root, chartless, copies, shift] as const);
        const which = `round ${round}, ${key}${chartless ? ' without its chart' : ''}, ${copies} more, head +${shift} px`;
        assert.ok(code, `${which}: a Big card with a chart on the screen`);
        await tab.waitForFunction((wanted) => Array.from(document.querySelectorAll('.monitor-card.is-fit[data-fill]'))
          .some((card) => card.querySelector('h3')?.textContent?.trim() === wanted
            && (card.hasAttribute('data-tight') || card.querySelector('[data-folded-here]'))), code)
          .catch(() => { throw new Error(`${which} ${code}: neither tight nor a reason folded`); });
        // (never cut silently: the card is not tight any more, its folded alerts counted in words; a failure says the
        // case and the card's layout as the guard left it: test-reliability REVIEW-1 T1-7)
        const held = await tab.evaluate((wanted) => {
          const card = Array.from(document.querySelectorAll<HTMLElement>('.monitor-card.is-fit[data-fill]')).find((each) => each.querySelector('h3')?.textContent?.trim() === wanted);
          if (!card) return null;
          const notice = card.querySelector<HTMLElement>('.monitor-reasons-more');
          const chart = card.querySelector<HTMLElement>('.w-chart');
          return {
            over: card.scrollHeight - card.clientHeight, tight: card.hasAttribute('data-tight'), overfull: card.hasAttribute('data-overfull'),
            notice: notice ? (notice.hidden ? 'hidden' : `shown ${Math.round(notice.getBoundingClientRect().height)} px`) : 'none',
            folded: card.querySelectorAll('[data-folded-here]').length, shownHere: card.querySelectorAll('[data-shown-here]').length,
            reasons: card.querySelectorAll('.monitor-reasons > li').length,
            chart: chart ? `${Math.round(chart.getBoundingClientRect().height)} px, least ${getComputedStyle(chart).minHeight}` : 'none',
            fonts: document.fonts?.status ?? '?',
          };
        }, code);
        // (what each case met, said for a green one too, so a proof run shows the condition it exercised)
        st.diagnostic(`${which} ${code}: ${JSON.stringify(held)}`);
        if (!(held && held.over <= 1)) failures.push(`${which} ${code}: the card holds what it shows ${JSON.stringify(held)}`);
        // (the chart that gave everything may not read any more: its words may meet; what it gave is what keeps every
        // value whole, the trade the guard makes)
        const wrong = (await bigCards(tab, root, false)).filter((said) => said.startsWith(`${code}:`) && !/its reasons take|in the chart$/.test(said));
        failures.push(...wrong.map((said) => `${which}: the chart gave way, nothing else cut: ${said}`));
        await tab.close();
      }
      assert.deepEqual(failures, []);
    });

    for (const language of LANGUAGES) {
      for (const width of [1440, 390]) {
        await t.test(`the CLASSIC desk of Small cards ${language} at ${width} px: a decided value whole at the end of its line (REVIEW-FINAL-3 F3-1)`, async () => {
          mode = 'cards';
          const { tab } = await open(`small-classic-${language}`, width, 900);
          await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
          assert.equal(await tab.evaluate(() => document.documentElement.dataset.ui ?? ''), '', 'the classic look');
          assert.ok(await tab.locator('.monitor-under-decided').count() >= 1, 'TT-01 says its decided value');
          assert.deepEqual(await deskDecided(tab), [], 'a decided value whole, over nothing');
          if (language === 'en' && width === 1440) await shot(tab, 'small-classic-en-1440');
          await tab.close();
        });
      }
    }

    await t.test('a card still too full when it says only its worst alert says so in sight (REVIEW-FINAL-3 F3-7)', async () => {
      mode = 'cards';
      const { tab } = await open('pane-tw15-en', 1440, 900);
      await tab.waitForSelector('.monitor-dock .monitor-card.is-fit[data-fill]');
      await tab.evaluate(() => {
        const card = document.querySelector<HTMLElement>('.monitor-dock .monitor-card.is-fit[data-fill]');
        const region = card?.querySelector<HTMLElement>('.monitor-reasons');
        const first = region?.querySelector<HTMLElement>(':scope > li');
        if (!card || !region || !first) return;
        card.querySelector('.w-chart')?.remove();
        first.textContent = 'WWWW MMMM '.repeat(400);              // (its worst alert alone runs past the card)
        document.dispatchEvent(new CustomEvent('dock:changed'));
      });
      await tab.waitForFunction(() => document.querySelector('.monitor-dock .monitor-card.is-fit[data-fill]')?.hasAttribute('data-overfull'));
      const mark = await tab.evaluate(() => {
        const said = document.querySelector<HTMLElement>('.monitor-dock .monitor-card.is-fit[data-fill] .monitor-overfull');
        const card = said?.closest('article')?.getBoundingClientRect();
        const box = said?.getBoundingClientRect();
        return said && card && box ? { shown: Boolean(said.offsetParent), inside: box.top >= card.top - 1 && box.bottom <= card.bottom + 1, text: (said.textContent ?? '').trim() } : null;
      });
      assert.ok(mark?.shown && mark.inside && mark.text, JSON.stringify(mark));
      await tab.close();
    });

    await t.test('a value tile names its parameter whole: a neutral other unit, then "old", give way first; an alerting one never (REVIEW-FINAL-4 F4-5, REVIEW-FINAL-5 F5-1)', async () => {
      mode = 'cards';
      const wrong: string[] = [];
      for (const [key, width, height] of [['small-en', 1440, 900], ['small-en', 1920, 1080], ['small-en', 390, 900],
                                          ['small-nb', 1440, 900], ['small-tr', 1440, 900], ['small-classic-en', 1440, 900],
                                          ['small-classic-en', 390, 900], ['wall-en', 1920, 1080], ['wall-nb', 1920, 1080],
                                          ['wall-classic-en', 1920, 1080], ['wall-board-en', 1920, 1080], ['big-en', 1440, 900],
                                          ['wall-big-en', 1920, 1080], ['wall-big-classic-en', 1920, 1080],
                                          ['wall-en', 390, 844], ['wall-classic-en', 390, 844]] as const) {
        const { tab } = await open(key, width, height);
        await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
        wrong.push(...(await labelsWhole(tab)).map((each) => `${key} at ${width} px: ${each}`));
        if (key.startsWith('wall-') && !key.startsWith('wall-big') && !key.startsWith('wall-board')) {
          // TW-08: its oxygen old and critical, its saturation the critical figure beside the name (REVIEW-FINAL-5 F5-1)
          const said = await tab.evaluate(() => {
            const card = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card'))
              .find((each) => each.querySelector('h3')?.textContent?.trim() === 'TW-08');
            const label = Array.from(card?.querySelectorAll<HTMLElement>('.w-value dt') ?? []).find((dt) => dt.querySelector('.monitor-beside'));
            const beside = label?.querySelector<HTMLElement>('.monitor-beside');
            if (!label || !beside) return 'TW-08: no O₂ label with its saturation';
            const own = beside.getBoundingClientRect();
            const line = label.getBoundingClientRect();
            return own.bottom <= line.bottom + 1 && own.right <= line.right + 1.5 ? '' : `TW-08: "${(beside.textContent ?? '').trim()}" is not in sight`;
          });
          if (said) wrong.push(`${key} at ${width} px: ${said}`);
        }
        await tab.close();
      }
      assert.deepEqual(wrong, []);
    });

    await t.test('the day under a card\u2019s average weight is whole in its cell, in the longest words', async () => {
      const wrong: string[] = [];
      for (const width of [1280, 1440, 390]) {
        const { tab } = await open('simple-tr', width, 900);
        await tab.waitForSelector('.monitor-figures > div:nth-child(2) > dd');
        // (the test world's fish are all weighed: the line of a unit whose weight is the stocking's, as the server writes it)
        wrong.push(...(await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.monitor-figures > div:nth-child(2) > dd')).flatMap((figure) => {
          const line = document.createElement('span');
          line.className = 'row-sub';
          line.textContent = 'stoklamada 13.11.2026';
          figure.append(' ', line);
          const words = document.createRange();
          words.selectNodeContents(line);
          const cell = figure.parentElement?.getBoundingClientRect();
          return cell && figure.offsetParent && words.getBoundingClientRect().right > cell.right ? [`${Math.round(cell.width)} px: past its cell`] : [];
        }))).map((each) => `${width}: ${each}`));
        await tab.close();
      }
      assert.deepEqual(wrong, []);
    });

    await t.test('Production units and its drawer: the water in sight, a "worst" line never widens a table (REVIEW-FINAL-4 F4-1, F4-2, F4-8)', async () => {
      const wrong: string[] = [];
      for (const look of ['', '-classic']) {
        for (const width of [1440, 390]) {
          for (const name of ['units', 'units-tw16', 'units-tw12']) {
            const key = `${name}${look}-en`;
            const { tab } = await open(key, width, 900);
            await tab.waitForLoadState('load');
            await tab.waitForFunction(() => document.querySelectorAll('thead th').length > 0);
            if (name !== 'units') {
              // the drawer is open, and heads with the alerts the card counts (TW-12: its pH and its missing oxygen)
              await tab.waitForSelector('.drawer .drawer-alerts li');
              const alerts = await tab.locator('.drawer .drawer-alerts li').allTextContents();
              if (alerts.length < 2) wrong.push(`${key}: ${alerts.join(' | ')}`);
              if (name === 'units-tw12' && !alerts.some((each) => /oxygen/i.test(each))) wrong.push(`${key}: ${alerts.join(' | ')}`);
            }
            wrong.push(...(await unitsInSight(tab, width >= 1100 && name === 'units')).map((each) => `${key} at ${width} px: ${each}`));
            await tab.close();
          }
        }
      }
      assert.deepEqual(wrong, []);
    });

    await t.test('a wide place: a Big card shows the reasons its lines hold before it folds one (REVIEW-FINAL-2 N5)', async () => {
      mode = 'cards';
      const { tab } = await open('wall-big-en', 1920, 1080);
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
      await tab.waitForFunction(() => document.querySelector('.monitor-grid')?.hasAttribute('data-page'));
      const pages = Number(await tab.evaluate(() => document.querySelector<HTMLElement>('.monitor-grid')?.dataset.pageCount ?? '1'));
      let seen: number[] | null = null;
      for (let page = 1; page <= pages && !seen; page += 1) {
        if (page > 1) await tab.keyboard.press('PageDown');
        await tab.waitForTimeout(200);
        seen = await tab.evaluate(() => {
          const card = Array.from(document.querySelectorAll<HTMLElement>('.monitor-grid > .monitor-card.is-fit[data-fill]')).find((each) => {
            const box = each.getBoundingClientRect();
            return each.querySelector('h3')?.textContent?.trim() === 'TW-16' && box.height > 0 && box.top >= 0 && box.bottom <= innerHeight;
          });
          if (!card) return null;
          const items = Array.from(card.querySelectorAll<HTMLElement>('.monitor-reasons > li'));
          return [items.filter((li) => !li.hasAttribute('data-more')).length, items.filter((li) => li.offsetParent).length];
        });
      }
      assert.ok(seen, 'TW-16 on a page of the wall');
      const [server, shown] = seen ?? [0, 0];
      assert.ok(shown > server, `TW-16 shows ${shown} reasons, the server's count ${server}`);
      assert.deepEqual(await bigCards(tab), [], 'every Big card whole');
      await tab.close();
    });

    await t.test('a board read from 2 m on a 55" TV: its cards at the legible unit, the wall turning pages', async () => {
      mode = 'cards';
      const { tab, violations } = await open('wall-board-en', 1920, 1080);
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
      await tab.waitForFunction(() => document.querySelector('.monitor-grid')?.hasAttribute('data-page'));
      const seen = await tab.evaluate(() => {
        const grid = document.querySelector('.monitor-grid') as HTMLElement;
        const shown = Array.from(grid.querySelectorAll<HTMLElement>(':scope > .monitor-card'))
          .filter((card) => { const box = card.getBoundingClientRect(); return box.bottom > 1 && box.top < innerHeight - 1; });
        return { pages: Number(grid.dataset.pageCount), screen: [screen.width, screen.height],
                 units: shown.map((card) => Number.parseFloat(getComputedStyle(card.firstElementChild as Element).fontSize)),
                 scrolls: document.documentElement.scrollHeight > innerHeight + 1 };
      });
      const least = legibleUnit(55, 2, seen.screen[0] ?? 0, seen.screen[1] ?? 0);
      assert.ok(seen.pages > 1, `${seen.pages} pages`);
      assert.ok(seen.units.length > 0 && seen.units.every((unit) => unit >= least - 0.5), `units ${seen.units} under ${least}`);
      assert.equal(seen.scrolls, false);
      assert.deepEqual(await covered(tab), [], 'nothing lies over the band, a state word or the buttons of the wall');
      assert.deepEqual(violations, [], 'CSP violations');
      await shot(tab, 'wall-board-en-1920', false);
      await tab.close();
    });

    await t.test('polling in the new look: a worse card is said, a failed poll marks the grid, the next answer says so', async () => {
      mode = 'cards';
      const { tab } = await open('small-en', 1440, 900);
      const grid = tab.locator('.monitor-grid');
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card');
      const assertive = tab.locator('#monitor-announce [aria-live="assertive"]');
      assert.equal(await assertive.textContent(), '', 'the first load says nothing');
      const now = (): Promise<void> => grid.evaluate((element) => { element.dispatchEvent(new CustomEvent('poll:now')); });
      mode = 'worse';
      await now();
      await tab.waitForFunction(() => document.querySelector('#monitor-announce [aria-live="assertive"]')?.textContent !== '');
      assert.equal(await assertive.textContent(), 'TW-01 is now Critical.');
      assert.equal(await tab.locator('.monitor-grid > .monitor-card.monitor-critical a.monitor-water-link').count() >= 2, true,
        'the worse card is merged in, with its link');
      mode = 'fail';
      await now();
      await tab.waitForTimeout(300);
      await now();
      await tab.waitForSelector('.monitor-grid[data-poll-state="stale"]');
      const notice = await grid.evaluate((element) => getComputedStyle(element, '::before').content);
      assert.match(notice, /Not updated/);
      assert.equal(await tab.locator('.monitor-grid > .monitor-card').count() >= 7, true, 'the last picture stays');
      mode = 'cards';
      await now();
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"]');
      await tab.waitForFunction(() => /Updated again/.test(document.querySelector('#monitor-announce')?.textContent ?? ''));
      await tab.close();
    });

    await t.test('a first answer that fails says the cards cannot be read, and they come when the server answers', async () => {
      mode = 'fail';
      const { tab } = await open('small-en', 1440, 900);
      await tab.waitForSelector('.monitor-grid[data-poll-state="unread"]');
      assert.equal(await tab.locator('.monitor-grid .monitor-card').count(), 0, 'no card, no state: never "all is well"');
      assert.equal(await tab.locator('.monitor-grid [data-unread]').isVisible(), true);
      await tab.waitForFunction(() => /cannot be read/.test(document.querySelector('#monitor-announce [aria-live="polite"]')?.textContent ?? ''));
      await shot(tab, 'unread-en-1440', false);
      mode = 'cards';
      await tab.waitForSelector('.monitor-grid[data-poll-state="live"] > .monitor-card', { timeout: 20000 });
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
