// A round's table (templates/farm/water_round.html, mortality_round.html) in a real browser (Playwright on the machine's own
// Chrome or Edge; skipped where there is none), in both looks, in the REAL shell with the real scripts and sheets: on a desk a
// place is one line, its fields side by side under their columns; on a phone a place is a card, the mortality round's with the
// number beside its cause and the remark under them, the water round's with its values two and two and the note under them (the
// oxygen stood past a sideways scroll), in sight and large enough for a glove; the places stand behind one button
// there, so the first place's field is in sight at once, and on a desk every button ends where the table ends. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, skipWithout } from './browsers.js';
import { each } from './shell.js';

const CAUSES = ['Unknown', 'Infectious disease', 'Low oxygen', 'Injured while being handled', 'Predators', 'Failed smoltification', 'Other'];
const field = (name: string, control: string, extra = ''): string => `<td class="field${extra}"><label class="sr-only" for="${name}">${name}</label>${control}</td>`;
const dead = (unit: string): string => `<tr><th scope="row"><span class="unit-code">${unit}</span> <span class="ui-cell-sub">Hall A · B-2026-001 · 1,000 fish</span></th>
${field(`${unit}-count`, `<input id="${unit}-count" type="text" inputmode="numeric">`)}${field(`${unit}-cause`, `<select id="${unit}-cause">${CAUSES.map((cause) => `<option>${cause}</option>`).join('')}</select>`)}
${field(`${unit}-notes`, `<input id="${unit}-notes" type="text">`, ' places-remark')}</tr>`;
const heads = (...names: string[]): string => `<thead><tr>${names.map((name) => `<th scope="col">${name}</th>`).join('')}</tr></thead>`;
const rounds = (): string => `<h1>Rounds</h1><div class="ui-table-wrap" id="dead"><table class="ui-table places-table">${heads('Unit', 'Dead fish', 'Cause', 'Remark')}<tbody>${dead('T-01')}${dead('T-02')}</tbody></table></div>
<div class="table-wrap" id="water"><table class="data-table round-table">${heads('Point', 'Temperature', 'Oxygen', 'Notes')}<tbody><tr><th scope="row">T-01 middle</th>${['t', 'o', 'n'].map((name) => field(name, `<input id="${name}" type="text">`, name === 'n' ? ' places-remark' : '')).join('')}</tr></tbody></table></div>`;

/** Where the fields of a table's first row stand: [left, top, right, height]. */
const places = (tab: Page, id: string): Promise<number[][]> => tab.evaluate((table) => [...document.querySelectorAll(`#${table} tbody tr:first-child :is(input, select)`)]
  .map((control) => control.getBoundingClientRect()).map((box) => [box.left, box.top, box.right, box.height].map(Math.round)), id);

test('a round\'s place is one line on a desk, and a card on a phone', { skip: skipWithout(BROWSERS) }, async () => {
  await each(rounds, async (look, open) => {
    const desk = await open(1280);
    for (const table of ['dead', 'water']) {
      const fields = await places(desk, table);
      assert.equal(fields.length, 3, `${look}, ${table}`);
      assert.equal(new Set(fields.map(([, top]) => top)).size, 1, `${look}, ${table}: the fields of one place stand on one line: ${JSON.stringify(fields)}`);
      const columns = await desk.evaluate((id) => [...document.querySelectorAll(`#${id} thead th`)].slice(1).map((head) => Math.round(head.getBoundingClientRect().left)), table);
      fields.forEach(([left], at) => assert.ok(Math.abs((left as number) - (columns[at] as number)) < 24, `${look}, ${table}: field ${at + 1} stands under its column`));
    }
    await desk.close();
    const phone = await open(390, true);
    await phone.waitForFunction(() => ['dead', 'water'].every((id) => document.querySelector(`#${id} table`)?.hasAttribute('data-cards')));
    const [warmth, oxygen, note] = await places(phone, 'water') as [number[], number[], number[]];
    assert.ok((oxygen[0] as number) >= (warmth[2] as number) && Math.abs((oxygen[1] as number) - (warmth[1] as number)) <= 1, `${look}: the oxygen beside the temperature: ${JSON.stringify([warmth, oxygen])}`);
    assert.ok((note[1] as number) > (oxygen[1] as number) && Math.abs((note[2] as number) - (oxygen[2] as number)) <= 1, `${look}: the note under both: ${JSON.stringify([oxygen, note])}`);
    for (const box of [warmth, oxygen, note]) assert.ok((box[2] as number) <= 390 && (box[3] as number) >= 44, `${look}: in sight, and a target for a glove: ${JSON.stringify(box)}`);
    const [count, cause, remark] = await places(phone, 'dead') as [number[], number[], number[]];
    assert.ok((cause[0] as number) >= (count[2] as number) && Math.abs((cause[1] as number) - (count[1] as number)) <= 1, `${look}: the cause beside the number: ${JSON.stringify([count, cause])}`);
    assert.ok((remark[1] as number) > (count[1] as number) && Math.abs((remark[0] as number) - (count[0] as number)) <= 1 && Math.abs((remark[2] as number) - (cause[2] as number)) <= 1, `${look}: the remark under both, as wide as both: ${JSON.stringify([count, cause, remark])}`);
    for (const box of [count, cause, remark]) assert.ok((box[2] as number) <= 390 && (box[3] as number) >= 44, `${look}: in sight, and a target for a glove: ${JSON.stringify(box)}`);
    await phone.close();
  });
});

const control = (name: string, kind = '<input type="text">'): string => `<div class="field"><label>${name}</label>${kind}</div>`;
const LEAD = 'One row for the fish of each unit, and one for the cleaner fish beside them. '.repeat(5);
/** templates/farm/round.html with a round's rows, its places behind the button of templates/ui/_folded_filters.html. */
const round = (table: string, shared: string) => (look: string): string => `<h1>Round</h1><p class="panel-help">${LEAD}</p>
<details class="ui-more"><summary><span class="ui-more-closed">Read it all</span><span class="ui-more-open">Show less</span></summary></details>
${look === 'next' ? '<div class="ui-plates"><section class="ui-plate" data-span="12"><div class="ui-plate-body">' : ''}
<form class="round-scope"><details class="ui-filters"><summary class="ui-btn">Test Site North · Hall A · Loop 1</summary></details>
<div class="form-grid">${['Site', 'Department', 'System'].map((name) => control(name, '<select><option>A</option></select>')).join('')}</div>
<div class="form-actions"><button type="submit" class="button button-ghost" id="show">Show the units</button></div></form>
${look === 'next' ? '</div></section><section class="ui-plate" data-span="12"><div class="ui-plate-body">' : ''}
<form class="record-form round-form"><div class="form-grid">${shared}</div>${table}
<div class="form-actions"><a class="button button-ghost" href="/">Cancel</a><button type="submit" class="button button-inline" id="record">Record the round</button></div></form>
${look === 'next' ? '</div></section></div>' : ''}`;
const deadRound = round(`<div class="ui-table-wrap" id="table"><table class="ui-table places-table">${heads('Unit', 'Dead fish', 'Cause', 'Remark')}<tbody>${dead('T-01')}${dead('T-02')}</tbody></table></div>`, control('Date'));
const fedRound = round(`<div class="ui-table-wrap" id="table"><table class="ui-table places-table">${heads('Unit', 'Feed given (kg)', 'Feed', 'Remark')}<tbody>${dead('T-01')}${dead('T-02')}</tbody></table></div>`,
  `<div class="feeding-shared">${control('Date', '<input id="day" type="text" value="01.01.2027">')}${control('Time of the last meal', '<input type="time" value="14:30">')}${control('Meals')}</div>`);

for (const [name, drawn] of [['mortality', deadRound], ['feeding', fedRound]] as const) {
  test(`the ${name} round: the first place is in sight on a phone, the places stand behind one button, and Save stands where every form has it`, { skip: skipWithout(BROWSERS) }, async () => {
    await each(drawn, async (look, open) => {
      const desk = await open(1280);
      const edges = (): Promise<number[][]> => desk.evaluate(() => ['#table', '#show', '#record', '.round-form > .form-actions > :first-child'].map((id) => (document.querySelector(id) as Element).getBoundingClientRect()).map((box) => [Math.round(box.left), Math.round(box.right)]));
      assert.equal(await desk.locator('.round-scope select').first().isVisible(), false, `${look}: the places stand behind their button on a desk too`);
      await desk.locator('.ui-filters summary').click();
      assert.equal(await desk.locator('.round-scope select').first().isVisible(), true, `${look}: and open with it`);
      const [table, show, record, cancel] = await edges() as [number[], number[], number[], number[]];
      assert.ok(Math.abs((show[1] as number) - (table[1] as number)) <= 1, `${look}: what shows the places ends where they end: ${JSON.stringify([table, show])}`);
      if (look === 'next') assert.ok(Math.abs((cancel[0] as number) - (table[0] as number)) <= 1 && (record[0] as number) > (cancel[1] as number), `${look}: the bar begins where the table begins: ${JSON.stringify([table, cancel, record])}`);
      await desk.close();
      const phone = await open(390, true);
      await phone.waitForFunction(() => document.querySelector('#table table')?.hasAttribute('data-cards'));
      assert.equal(await phone.locator('.round-scope select').first().isVisible(), false, `${look}: the places stand behind their button`);
      const seen = await phone.evaluate(() => ({
        field: (document.querySelector('#T-01-count') as Element).getBoundingClientRect().bottom,
        bar: Math.min(innerHeight, ...[...document.querySelectorAll('nav')].filter((each) => getComputedStyle(each).position === 'fixed' && each.getClientRects().length).map((each) => each.getBoundingClientRect().top).filter((top) => top > innerHeight / 2)),
        wide: document.documentElement.scrollWidth - innerWidth,
        cut: [...document.querySelectorAll<HTMLInputElement>('#day')].some((each) => each.scrollWidth > each.clientWidth),
      }));
      assert.ok(seen.field <= seen.bar && seen.wide <= 0 && !seen.cut, `${look}: ${JSON.stringify(seen)}`);
      await phone.locator('.ui-filters summary').click();
      assert.equal(await phone.locator('.round-scope select').first().isVisible(), true, `${look}: and open with it`);
      await phone.close();
    });
  });
}
