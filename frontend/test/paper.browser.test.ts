// A page on paper, in a real browser (Playwright on the machine's own Chrome or Edge; skipped where there is none), in both
// looks: the real shell printed. What is carried to the pens or handed to an inspector must say what the screen says: no
// value under a row's pinned actions, a status's words legible on white in every theme (the night themes too), an empty date
// box empty, an open panel or dialog whole and alone, no empty last sheet (static/css/ds.css, app.css, components.css
// @media print; scripts/tokens.mjs). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, skipWithout } from './browsers.js';
import { each, type Look } from './shell.js';
import { SHEET } from './sheets.js';

const THEMES = ['industry', 'fjord', 'polarnatt', 'nordlys', 'tang', 'laks'];
const HEADS = ['Unit', 'Batch', 'Fish', 'Average weight', 'Biomass', 'Density and capacity', 'Survival here', 'Temperature', 'Oxygen (mg/L)', 'Last fed'];

function list(look: Look): string {
  const pinned = look === 'next' ? 'ui-actions' : 'sticky-end';
  const row = (at: number): string => `<tr><td class="sticky-first"><a class="row-title" href="/open/">T-${at}</a> <span class="ui-chip" data-status="critical"><span>Critical, no recent data</span></span></td>
${HEADS.slice(1, -1).map((head) => `<td class="nowrap">${head} 12.5</td>`).join('')}<td class="nowrap" data-last>28.12.2026 14:20</td><td class="${pinned}"><button type="button" class="ui-btn">Record a meal</button><button type="button" class="ui-btn">Finish the paperwork</button></td></tr>`;
  const tile = `<div class="ui-tile" data-status="critical"><span class="ui-tile-label"><span class="ui-tile-label-text">${'Messages lost while the ingest alone held them '.repeat(3)}</span></span><span class="ui-tile-figure">No heartbeat since yesterday at noon</span><span class="ui-tile-sub">${'the last one came from the hall '.repeat(3)}</span></div>`;
  return `<div id="all"><h1>Units</h1><div class="ui-tiles" data-fixed>${tile.repeat(5)}</div><form class="toolbar"><input type="text" name="from" placeholder="28.12.2026"></form><div class="table-wrap ui-table-wrap"><table class="ui-table" data-across><thead><tr>
${HEADS.map((head) => `<th scope="col">${head}</th>`).join('')}<th scope="col" class="${pinned}"><span class="sr-only">Actions</span></th></tr></thead><tbody>${[1, 2, 3].map(row).join('')}</tbody></table></div><p id="end">The last line.</p></div>`;
}

// A list as the server and the islands draw it: its views, its filters with what they cover in words, a search nobody made,
// a plate with a table of fourteen columns (the severity rules') and the pager.
const WIDE = ['Name', 'Parameter', 'Water type', 'Critical under', 'Warning under', 'Note under', 'Note over', 'Warning over', 'Critical over', 'Delay before', 'Delay after', 'Repeat every', 'Valid from', 'Changed by'];
const full = (look: Look, columns = WIDE): string => `<nav class="ui-tabs" aria-label="Alarms"><a class="ui-tab" id="here" href="/a/" aria-current="page">Rules</a><a class="ui-tab" id="other" href="/b/">Recipients</a></nav>
<div class="ui-toolbar"><form method="get" class="${look === 'next' ? 'ui-list-filters' : 'toolbar-filter'}"><div class="ui-search" id="none"><input type="search" name="q" placeholder="Search"></div>
<details class="ui-filters"><summary class="ui-btn">Filters (1)</summary></details><p class="ui-filters-said">Status: Open</p><p class="ui-filters-covered">Site: All sites · Status: Open</p>
<label class="control"><select name="site"><option value="">All sites</option></select></label><select class="control" name="status"><option>Open</option></select></form></div>
<section class="ui-plate"><div class="ui-plate-head"><h2>Rules</h2></div><div class="ui-plate-body"><div class="table-wrap ui-table-wrap"><table class="${look === 'next' ? 'ui-table' : 'data-table'}" data-across><thead><tr>${columns.map((head) => `<th scope="col">${head}</th>`).join('')}</tr></thead>
<tbody><tr>${columns.map((head, at) => `<td class="nowrap">${at % 4 ? `${head} of the unit` : `<span class="ui-chip" data-status="warning"><span>${head} of the unit</span></span>`}<span class="row-sub nowrap">since 28.12.2026 14:20</span></td>`).join('')}</tr>
<tr>${columns.map(() => `<td class="num"><span class="figure">${columns === WIDE ? '1 234,567' : '1\u00a0234\u00a0567,89\u00a0kg'}</span></td>`).join('')}</tr></tbody></table></div></div></section>
<nav class="pager list-pager" aria-label="Pages"><span>1–50 of 120</span><span class="pager-links"><a class="ui-btn" href="?page=2">Next</a><span id="of">Page 1 of 3</span></span></nav>`;

const lines = (count: number): string => Array.from({ length: count }, (_, at) => `<p class="line">Line ${at + 1} of what is known of the unit.</p>`).join('');
const panel = (look: Look): string => `${list(look)}<div><aside class="drawer" tabindex="-1"><div class="drawer-head"><h2 class="drawer-title">T-1</h2></div><div class="drawer-body">${lines(60)}</div></aside></div>`;

async function print(tab: Page): Promise<void> {
  await tab.emulateMedia({ media: 'print' });
  await tab.setViewportSize({ width: SHEET, height: 733 });
}

const sheets = async (tab: Page): Promise<number> => ((await tab.pdf({ preferCSSPageSize: true })).toString('latin1').match(/\/Type\s*\/Page\b(?!s)/g) ?? []).length;

/** How far a text's colour stands from the ground it is printed on: its own fill where that is printed, else white paper. */
const contrast = (tab: Page, selector: string): Promise<number> => tab.evaluate((wanted) => {
  const part = document.querySelector(wanted) as HTMLElement;
  const channels = (colour: string): number[] => {
    const pen = document.createElement('canvas').getContext('2d') as CanvasRenderingContext2D;
    pen.fillStyle = '#fff'; pen.fillRect(0, 0, 1, 1); pen.fillStyle = colour; pen.fillRect(0, 0, 1, 1);
    return [...pen.getImageData(0, 0, 1, 1).data].slice(0, 3);
  };
  const light = (colour: string): number => {
    const [r, g, b] = channels(colour).map((value) => value / 255).map((value) => (value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)) as [number, number, number];
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const style = getComputedStyle(part);
  const [high, low] = [light(style.color), light(style.printColorAdjust === 'exact' ? style.backgroundColor : '#fff')].sort((a, b) => b - a) as [number, number];
  return (high + 0.05) / (low + 0.05);
}, selector);

test('on paper no value lies under a row\'s actions, an empty date box is empty and nothing stands under the last line', { skip: skipWithout(BROWSERS) }, async () => {
  await each(list, async (look, open) => {
    const tab = await open(1440);
    await print(tab);
    assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll<HTMLElement>('[data-last]')].filter((cell) => {
      const words = document.createRange(); words.selectNodeContents(cell);
      const box = words.getBoundingClientRect();
      return [box.left + 2, box.right - 2].some((x) => { cell.scrollIntoView({ block: 'center' }); const y = words.getBoundingClientRect().top + 4; const top = document.elementFromPoint(Math.min(x, innerWidth - 1), y); return top !== cell; });
    }).length), 0, `${look}: a row's last value is covered`);
    assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('main button')].filter((button) => button.getClientRects().length).length), 0, `${look}: a button is printed`);
    assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('.ui-tile span')].filter((part) => getComputedStyle(part).overflowX !== 'visible' && (part.scrollWidth > part.clientWidth + 1 || part.scrollHeight > part.clientHeight + 2)).map((part) => part.className)), [], `${look}: a tile's words are cut, and paper has no title to read them in`);
    assert.equal(await tab.evaluate(() => getComputedStyle(document.querySelector('[name="from"]') as Element, '::placeholder').color), 'rgba(0, 0, 0, 0)', `${look}: the example date is printed as if it were the day`);
    assert.ok(await tab.evaluate(() => document.documentElement.scrollHeight <= Math.max(innerHeight, (document.getElementById('end') as Element).getBoundingClientRect().bottom + scrollY + 20)), `${look}: room under the last line`);
    await tab.close();
  });
});

test('on paper a table of many columns has the sheet\'s width, a figure is whole and a plate has no frame', { skip: skipWithout(BROWSERS) }, async () => {
  for (const columns of [WIDE, WIDE.slice(0, 9)]) await each((look) => full(look, columns), async (look, open) => {
    const tab = await open(1440);
    await print(tab);
    const found = await tab.evaluate(() => {
      const table = document.querySelector('table') as HTMLElement;
      const past = [...table.querySelectorAll('th, td, td *')].filter((part) => part.getBoundingClientRect().right > innerWidth + 1).length;
      const split = [...table.querySelectorAll('.figure')].filter((part) => part.getClientRects().length > 1).length;
      return { table: table.getBoundingClientRect().right <= innerWidth + 1, past, split, frame: getComputedStyle(document.querySelector('.ui-plate') as Element).borderTopWidth };
    });
    assert.deepEqual(found, { table: true, past: 0, split: 0, frame: '0px' }, `${look}, ${columns.length} columns`);
    await tab.close();
  });
});

test('on paper a list says what it covers in words; its controls, its other views and the pager\'s links are left off', { skip: skipWithout(BROWSERS) }, async () => {
  await each((look) => full(look), async (look, open) => {
    const tab = await open(1440);
    const shown = (): Promise<string[]> => tab.evaluate(() => ['#here', '#other', '#none', '.ui-filters-covered', '.control', '.pager a', '#of'].filter((part) => [...document.querySelectorAll(part)].some((each) => each.getClientRects().length)));
    assert.deepEqual(await shown(), ['#here', '#other', '#none', '.control', '.pager a', '#of'], `${look}: on the screen`);
    await print(tab);
    assert.deepEqual(await shown(), ['#here', '.ui-filters-covered', '#of'], `${look}: on paper`);
    await tab.evaluate(() => { (document.querySelector('#none input') as HTMLInputElement).value = 'cod'; });
    assert.ok((await shown()).includes('#none'), `${look}: a search that was made is said`);
    await tab.close();
  });
});

test('a list that fills its sheet to the foot has no empty sheet after it', { skip: skipWithout(BROWSERS) }, async () => {
  await each(() => '<div id="all"><h1>Units</h1><p id="end">The last line.</p></div>', async (look, open) => {
    const tab = await open(1440);
    await print(tab);
    await tab.evaluate(() => { const end = document.getElementById('end') as HTMLElement; end.insertAdjacentHTML('beforebegin', '<svg id="fill" width="10" height="10"></svg>'); (document.getElementById('fill') as Element).setAttribute('height', String(700 - end.getBoundingClientRect().bottom)); });
    assert.equal(await sheets(tab), 1, look);
    await tab.close();
  });
});

test('on paper every theme\'s words are dark on white, and a critical status keeps the fill its words need', { skip: skipWithout(BROWSERS) }, async () => {
  await each(list, async (look, open) => {
    const tab = await open(1440);
    await print(tab);
    for (const theme of THEMES) {
      await tab.evaluate((name) => { document.documentElement.dataset.theme = name; }, theme);
      for (const part of ['h1', '[data-last]', '.ui-chip', '#end']) {
        const seen = await contrast(tab, part);
        assert.ok(seen >= 4.5, `${look}, ${theme}: ${part} on paper at ${seen.toFixed(2)}:1`);
      }
    }
    await tab.close();
  });
});

test('an open panel or dialog is printed alone and whole', { skip: skipWithout(BROWSERS) }, async () => {
  const seen = (tab: Page): Promise<{ list: boolean; lines: number; cut: number }> => tab.evaluate(() => {
    const shown = [...document.querySelectorAll<HTMLElement>('.line')].filter((line) => line.getClientRects().length);
    return { list: Boolean(document.getElementById('all')?.getClientRects().length), lines: shown.length,
      cut: shown.filter((line) => { for (let part = line.parentElement; part; part = part.parentElement) if (getComputedStyle(part).overflowY !== 'visible' && part !== document.body && part.getBoundingClientRect().bottom < line.getBoundingClientRect().bottom) return true; return false; }).length };
  });
  await each(panel, async (look, open) => {
    const tab = await open(1440);
    await print(tab);
    assert.deepEqual(await seen(tab), { list: false, lines: 60, cut: 0 }, `${look}: the panel`);
    assert.ok(await sheets(tab) >= 2, `${look}: the panel's lines go on over its sheets`);
    await tab.close();
  });
  await each(list, async (look, open) => {
    const tab = await open(1440);
    await tab.evaluate((words) => { const dialog = document.getElementById('modal') as HTMLDialogElement; dialog.innerHTML = `<div><div class="modal-head"><h2 class="modal-title">T-1</h2></div><div class="modal-body">${words}</div></div>`; dialog.showModal(); }, lines(60));
    await print(tab);
    assert.deepEqual(await seen(tab), { list: false, lines: 60, cut: 0 }, `${look}: the dialog`);
    assert.ok(await sheets(tab) >= 2, `${look}: the dialog's lines go on over its sheets`);
    await tab.close();
  });
});
