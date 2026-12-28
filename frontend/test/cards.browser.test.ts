// Lists on a phone in a real browser (Playwright on the machine's own Chrome or Edge; skipped where there is none), in both
// looks: the REAL shell (frontend/test/pages/shell-next.html) with the real scripts and sheets, its content replaced by lists
// as the templates write them. It holds what a person in the field must not have to look for: a row's warning, the words
// behind its colour and its actions are in sight without scrolling sideways (frontend/cards.ts, static/css/ds.css
// table[data-cards]), also in rows that come later; a table that is read across stays a table; from 640 px every list is the
// table it was, and a classic one keeps its actions at the frame's edge. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';

const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
const LOOKS = ['classic', 'next'] as const;
type Look = typeof LOOKS[number];

const HEADS = ['Connection', 'Broker', 'Client id', 'Devices', 'Channels', 'Last message', 'Recorded by', 'State'];
const row = (name: string, chip: string): string => `<tr class="late-${chip}"${chip === 'critical' ? ' data-status="critical"' : ''}><td><a class="row-title" href="/open/">${name}</a></td>
<td class="mono">broker-of-the-hall.example:8883 · TLS</td><td class="mono">ingest-hall-one</td><td class="num">3</td><td class="num">12</td><td class="nowrap">28.12.2026 14:20</td><td>test.person</td>
<td>Active <span class="ui-chip" data-status="${chip}">No heartbeat since 28.12.2026 14:20</span></td>
<td class="row-actions ui-actions"><a class="icon-button" href="/edit/" title="Edit ${name}"><svg class="icon" viewBox="0 0 24 24"></svg></a><button type="button" class="ui-btn">Acknowledge</button></td></tr>`;

function lists(look: Look): string {
  const own = look === 'next' ? 'ui-table' : 'data-table';
  const heads = `<thead><tr>${HEADS.map((head) => `<th scope="col">${head}</th>`).join('')}<th scope="col" class="ui-actions"><span class="sr-only">Actions</span></th></tr></thead>`;
  const across = `<thead><tr><th scope="col">Employee</th>${HEADS.map((_, day) => `<th scope="col">Monday ${day + 1} December</th>`).join('')}</tr></thead><tbody><tr><th scope="row">Test Person</th>${HEADS.map(() => '<td>07:00 to 15:00</td>').join('')}</tr></tbody>`;
  return `<h1>Lists</h1><div class="table-wrap" id="list"><table class="${own}">${heads}<tbody>${row('Hall one', 'critical')}${row('Hall two', 'ok')}</tbody></table></div>
<div class="table-wrap" id="across"><table class="${own}" data-across>${across}</table></div>
<div class="table-wrap" id="spans"><table class="ui-table"><thead><tr><th scope="col">Unit</th><th scope="col">Batch</th><th scope="col">Water</th></tr></thead><tbody>
<tr><th scope="rowgroup" rowspan="2">T-01</th><td>B-1</td><td rowspan="2">8.1 °C</td></tr><tr><td>B-2</td></tr><tr><td>T-02</td><td id="why">${'The end cannot be worked out: record the water temperature. '.repeat(3)}</td><td>7.9 °C</td></tr><tr><td colspan="3">Nothing more.</td></tr></tbody></table></div>`;
}

async function each(run: (look: Look, origin: string, open: (width: number) => Promise<Page>) => Promise<void>): Promise<void> {
  const browser = await launch();
  try {
    for (const look of LOOKS) {
      const page = readFileSync(resolve('frontend/test/pages/shell-next.html'), 'utf8').replace('data-ui="next"', look === 'next' ? 'data-ui="next"' : '')
        .replace(/(<main[^>]*>)[\s\S]*?(<\/main>)/, (_all, open: string, close: string) => `${open}${lists(look)}${close}`);
      const server = createServer((request, response) => {
        const { pathname } = new URL(request.url ?? '/', 'http://localhost');
        const type = TYPES[extname(pathname)];
        if (type) {
          try {
            response.writeHead(200, { 'Content-Type': type });
            response.end(readFileSync(join(resolve('.'), pathname)));
          } catch { response.end(); }
          return;
        }
        response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Content-Security-Policy': policy('layout') });
        response.end(page);
      });
      await new Promise<void>((done) => { server.listen(0, '127.0.0.1', done); });
      const address = server.address();
      const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
      try {
        await run(look, origin, async (width) => {
          const tab = await browser.newPage({ viewport: { width, height: 844 } });
          await tab.goto(`${origin}/`);
          return tab;
        });
      } finally { server.close(); }
    }
  } finally { await browser.close(); }
}

/** What of a list lies past its frame's right edge, before anyone scrolls: chips, buttons, links, any cell. */
const hidden = (tab: Page, id: string, what: string): Promise<string[]> => tab.evaluate(([frame, wanted]) => {
  const wrap = document.getElementById(frame as string) as HTMLElement;
  const edge = Math.min(window.innerWidth, wrap.getBoundingClientRect().right) + 1;
  return [...wrap.querySelectorAll<HTMLElement>(wanted as string)].filter((part) => part.getClientRects().length && part.getBoundingClientRect().right > edge)
    .map((part) => part.textContent?.trim() || part.title);
}, [id, what]);

test('on a phone a list\'s warning, its words and its actions are in sight without scrolling sideways', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, _origin, open) => {
    const tab = await open(390);
    assert.deepEqual(await hidden(tab, 'list', '.ui-chip'), [], `${look}: a warning is past the edge`);
    assert.deepEqual(await hidden(tab, 'list', 'tbody td, a, button'), [], `${look}: a value or an action is past the edge`);
    assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('#list tbody tr:first-child > td')].map((cell) => getComputedStyle(cell, '::before').content.replace(/ \/ .*$/, ''))),
      ['none', ...HEADS.slice(1).map((head) => `"${head}"`), 'none'], `${look}: each value stands under its column's name`);
    // a coloured row's edge is whole, and words of many lines have the card's whole width
    assert.ok(await tab.evaluate(() => [...document.querySelectorAll('#list tbody tr:first-child > td')].every((cell) => getComputedStyle(cell).backgroundColor === 'rgba(0, 0, 0, 0)')), `${look}: a cell covers its row's coloured edge`);
    assert.deepEqual(await tab.evaluate(() => { const [cell, line] = ['#why', '#spans tbody tr:last-child'].map((each) => (document.querySelector(each) as Element).getBoundingClientRect().width); return Math.round((cell as number) - (line as number)); }), 0, `${look}: long words in half a card`);
    // rows that come later (a part that refreshes itself, a row that is added)
    await tab.evaluate(() => {
      const body = document.querySelector('#list tbody') as HTMLElement;
      body.insertAdjacentHTML('beforeend', (body.lastElementChild as HTMLElement).outerHTML.replaceAll(/ data-label="[^"]*"/g, ''));
    });
    await tab.waitForFunction(() => document.querySelector('#list tbody tr:last-child > td:nth-child(8)')?.getAttribute('data-label') === 'State');
    await tab.evaluate(() => { const wrap = document.getElementById('list') as HTMLElement; wrap.innerHTML = wrap.innerHTML.replaceAll(/ data-(label="[^"]*"|cards="")/g, ''); });
    await tab.waitForFunction(() => document.querySelector('#list table')?.hasAttribute('data-cards'));
    assert.deepEqual(await hidden(tab, 'list', 'tbody td, .ui-chip, a, button'), [], `${look}: a list drawn anew`);
    await tab.close();
  });
});

test('a cell that spans rows or columns names no value by another\'s column', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, _origin, open) => {
    const tab = await open(390);
    assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('#spans tbody :is(th, td)')].map((cell) => cell.getAttribute('data-label'))), ['', 'Batch', 'Water', 'Batch', 'Unit', 'Batch', 'Water', ''], look);
    await tab.close();
  });
});

test('a table that is read across stays a table on a phone, and from 640 px every list is the table it was', { skip: skipWithout(BROWSERS) }, async () => {
  await each(async (look, _origin, open) => {
    const drawn = (tab: Page, id: string): Promise<string> => tab.evaluate((frame) => getComputedStyle(document.querySelector(`#${frame} tbody tr`) as Element).display, id);
    const phone = await open(390);
    assert.equal(await drawn(phone, 'across'), 'table-row', look);
    await phone.close();
    const tablet = await open(820);
    assert.equal(await drawn(tablet, 'list'), 'table-row', look);
    assert.ok(await tablet.evaluate(() => { const wrap = document.getElementById('list') as HTMLElement; return wrap.scrollWidth > wrap.clientWidth; }), `${look}: the list is wider than a tablet, or this proves nothing`);
    assert.deepEqual(await hidden(tablet, 'list', '.row-actions :is(a, button)'), [], `${look}: a row's action is past the edge on a tablet`);
    await tablet.close();
  });
});
