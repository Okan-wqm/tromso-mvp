// A round's table (templates/farm/water_round.html, mortality_round.html) in a real browser (Playwright on the machine's own
// Chrome or Edge; skipped where there is none), in both looks, in the REAL shell with the real scripts and sheets: on a desk a
// place is one line, its fields side by side under their columns; on a phone the mortality round's place is a card with the
// number beside its cause and the remark under them, in sight and large enough for a glove. Test code only.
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
<div class="table-wrap" id="water"><table class="data-table round-table">${heads('Point', 'Temperature', 'Oxygen', 'Notes')}<tbody><tr><th scope="row">T-01 middle</th>${['t', 'o', 'n'].map((name) => field(name, `<input id="${name}" type="text">`)).join('')}</tr></tbody></table></div>`;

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
    await phone.waitForFunction(() => document.querySelector('#dead table')?.hasAttribute('data-cards'));
    const [count, cause, remark] = await places(phone, 'dead') as [number[], number[], number[]];
    assert.ok((cause[0] as number) >= (count[2] as number) && Math.abs((cause[1] as number) - (count[1] as number)) <= 1, `${look}: the cause beside the number: ${JSON.stringify([count, cause])}`);
    assert.ok((remark[1] as number) > (count[1] as number) && Math.abs((remark[0] as number) - (count[0] as number)) <= 1 && Math.abs((remark[2] as number) - (cause[2] as number)) <= 1, `${look}: the remark under both, as wide as both: ${JSON.stringify([count, cause, remark])}`);
    for (const box of [count, cause, remark]) assert.ok((box[2] as number) <= 390 && (box[3] as number) >= 44, `${look}: in sight, and a target for a glove: ${JSON.stringify(box)}`);
    await phone.close();
  });
});
