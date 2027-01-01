// What scrolls inside itself is reached by the keyboard, in a real browser (Playwright on the machine's own Chrome or Edge;
// skipped where there is none) on the real shell in both looks (frontend/scrolls.ts): a wide table read across and a long list,
// with nothing in them to press, take the focus and are named after what they stand under; a box with a link in it, or
// with room for all it holds, is no stop on the way. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, skipWithout } from './browsers.js';
import { each } from './shell.js';

const DAYS = Array.from({ length: 14 }, (_, at) => `${at + 10}.12.2026`);
const table = (cell: (day: string) => string): string => `<div class="table-wrap"><table class="data-table" data-across><thead><tr>${DAYS.map((day) => `<th scope="col">${day}</th>`).join('')}</tr></thead><tbody><tr>${DAYS.map((day) => `<td>${cell(day)}</td>`).join('')}</tr></tbody></table></div>`;
const PAGE = `<h1>Growth</h1><section id="read"><h2>Average <b>weight</b></h2>${table(() => '120.5 g')}</section>
<section id="pressed"><h2>Meals</h2>${table((day) => `<a href="/${day}">1.2 kg</a>`)}</section>
<section class="affected" id="long"><h2>Water limits deleted with it <span>60</span></h2><ul>${'<li>Oxygen</li>'.repeat(60)}</ul></section>
<section class="affected" id="short"><h2>Channels</h2><ul><li>Oxygen</li></ul></section><div id="later"></div>`;

const boxes = (tab: Page): Promise<Record<string, (string | null)[]>> => tab.evaluate(() => Object.fromEntries([...document.querySelectorAll('main section')].map((part) => {
  const box = part.querySelector('.table-wrap, ul') as Element;
  return [part.id, ['tabindex', 'role', 'aria-label'].map((name) => box.getAttribute(name))];
})));

test('a box that scrolls and holds nothing to press takes the focus and says what it holds', { skip: skipWithout(BROWSERS) }, async () => {
  const no = [null, null, null];
  await each(() => PAGE, async (look, open) => {
    const tab = await open(390);
    await tab.waitForSelector('#read [tabindex="0"]');
    assert.deepEqual(await boxes(tab), { read: ['0', 'group', 'Average weight'], pressed: no, long: ['0', null, 'Water limits deleted with it 60'], short: no }, look);
    await tab.focus('#read .table-wrap');
    await tab.keyboard.press('ArrowRight');
    await tab.waitForFunction(() => (document.querySelector('#read .table-wrap') as Element).scrollLeft > 0);
    // what comes later: a part that asks for itself again, and a window turned wide
    await tab.evaluate(() => { (document.getElementById('later') as Element).innerHTML = `<section id="new"><h2>Days</h2>${document.querySelector('#read .table-wrap')?.outerHTML.replace(/ (tabindex|role|aria-label|data-scrolls)="[^"]*"/g, '')}</section>`; });
    await tab.waitForSelector('#new [tabindex="0"]');
    assert.deepEqual((await boxes(tab)).new, ['0', 'group', 'Days'], look);
    await tab.setViewportSize({ width: 2400, height: 900 });
    await tab.waitForSelector('#read .table-wrap:not([tabindex])');
    assert.deepEqual((await boxes(tab)).read, no, `${look}: nothing scrolls on a wide window`);
    await tab.close();
  });
});

// templates/farm/_unit_chart.html in its window: the unit's other sampling points, a list of short names (WCAG 2.5.8).
test('a sampling point of a chart is pressed without hitting the next one', { skip: skipWithout(BROWSERS) }, async () => {
  const points = '<nav class="unit-chart-points" aria-label="Sampling points"><ul role="list"><li><strong aria-current="true">Middle</strong></li><li><a href="/a">In</a></li><li><a href="/b">Out</a></li></ul></nav>';
  await each(() => `<h1>Chart</h1>${points}`, async (look, open) => {
    const tab = await open(390);
    const small = await tab.evaluate(() => [...document.querySelectorAll('.unit-chart-points a')].map((link) => link.getBoundingClientRect()).filter((box) => box.width < 24 || box.height < 24).map((box) => `${Math.round(box.width)} x ${Math.round(box.height)}`));
    assert.deepEqual(small, [], look);
    await tab.close();
  });
});
