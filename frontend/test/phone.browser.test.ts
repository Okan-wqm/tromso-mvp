// What a person reads and touches on a phone, in a real browser (Playwright on the machine's own Chrome or Edge; skipped where
// there is none), in both looks: the REAL shell with the real scripts and sheets, its content written as the templates and
// Django's own widgets write it. It holds:
//   - a page is no wider than the phone, however long the word in it: a content hash breaks, the table of the database's
//     tables keeps its descriptions readable, a chip takes a second line before its words are cut (UI-14);
//   - the boxes of a list to tick, a treatment's tanks, stand a thumb apart, and the whole row ticks (UI-C4);
//   - a box is written in 16 px on a touch screen: under it Safari on a phone zooms in on the box, and the rest of the form
//     leaves the screen (UI-C4; the size is what a machine without an iPhone can hold, Safari's zoom is not seen here);
//   - a form's label stands nearer its own box than the box before it, so a figure goes into the box it is for (UI-C6).
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, skipWithout } from './browsers.js';
import { mirrors } from './sheets.js';
import { each, type Look } from './shell.js';

const PHONE = 390;
/** What runs past the window's right edge outside a frame that scrolls: empty on a page that fits. */
const past = (tab: Page): Promise<string[]> => tab.evaluate(() => {
  const limit = document.documentElement.clientWidth;
  const found = [...document.querySelectorAll('main *')].filter((part) => !part.parentElement?.closest('.table-wrap') && part.getClientRects().length && part.getBoundingClientRect().right > limit + 1);
  return document.documentElement.scrollWidth > limit || found.length
    ? [`${document.documentElement.scrollWidth} px in a window of ${limit}`, ...found.map((part) => `${part.tagName}.${part.className}`)] : [];
});

/** A report's page, what is about to be recorded as filed (reports/report_detail.html): a plate, in it a notice, in it the
 *  content's hash, as core/templatetags/readpage.py writes the two in each look. */
const filing = (look: Look): string => {
  const words = `<strong>What you are about to record as filed</strong><p>Content hash: <code>${'9f2c'.repeat(16)}</code> · <a href="/print/">The values to type</a></p>`;
  return look === 'next' ? `<div class="ui-plates"><section class="ui-plate" data-span="12"><div class="ui-plate-body"><div class="ui-notice" role="note"><svg class="icon" viewBox="0 0 24 24"></svg><div class="ui-notice-body">${words}</div></div></div></section></div>`
    : `<div class="detail"><section class="detail-section"><div class="notice" role="note">${words}</div></section></div>`;
};
/** core/database/overview.html: a table's name over the database's own for it, what it holds, its rows. */
const TABLES = `<section class="db-section"><div class="table-wrap" id="tables"><table class="data-table"><thead><tr><th scope="col">Table</th><th scope="col">What it holds</th><th scope="col" class="num">Rows</th><th scope="col" class="num">Deleted</th></tr></thead><tbody>
<tr><td><a class="row-title" href="/t/">Equipment assignments of production units</a><span class="row-sub mono">production_unit_equipment_assignments</span></td><td class="holds">The ordinary working time of a kind of work (its week, over how many weeks it is averaged, its longest day), for the people who do not have the standard week.</td><td class="num">1 240</td><td class="num"><span class="badge badge-closed">12</span></td></tr></tbody></table></div></section>`;
/** _metric_card.html: a tile whose sub-line is a warning chip. */
const TILE = `<div class="ui-tiles"><a class="ui-tile" href="/reports/" data-metric="reports-due" data-status="warning"><span class="ui-tile-label"><span class="tw:min-w-0">Reports due</span></span><span class="ui-tile-figure" data-figure>4</span>
<span class="tw:flex"><span class="ui-chip" data-status="warning"><svg class="icon" viewBox="0 0 24 24"></svg>2 sites are not set up for reports</span></span></a><a class="ui-tile" href="/tasks/" data-metric="tasks-overdue"><span class="ui-tile-label"><span class="tw:min-w-0">Tasks</span></span><span class="ui-tile-figure" data-figure>3</span></a></div>`;

test('no page is wider than a phone: a hash breaks, a table says what it holds, a chip\'s words are whole (UI-14)', { skip: skipWithout(BROWSERS) }, async () => {
  assert.deepEqual(mirrors('core/database/overview.html', '<section class="db-section"', '<div class="table-wrap">', '<table class="data-table">', '<a class="row-title"', '<span class="row-sub mono">'), []);
  assert.deepEqual(mirrors('_metric_card.html', '<span class="tw:flex"><span class="ui-chip" data-status="warning">', '<{% if url %}a class="ui-tile"'), []);
  assert.deepEqual(mirrors('reports/report_detail.html', '<code>{{ preview_hash }}</code>'), []);
  await each((look) => `${filing(look)}${TABLES}${TILE}`, async (look, open) => {
    const phone = await open(PHONE);
    assert.deepEqual(await past(phone), [], `${look}: the page is wider than the phone`);
    const cut = await phone.evaluate(() => [...document.querySelectorAll('.ui-tile .ui-chip')].filter((chip) => {
      const words = document.createRange();
      words.selectNodeContents(chip);
      const all = words.getBoundingClientRect();
      const tile = (chip.closest('.ui-tile') as Element).getBoundingClientRect();
      return all.right > tile.right || chip.getBoundingClientRect().right > tile.right || chip.scrollWidth > chip.clientWidth + 1;
    }).map((chip) => chip.textContent));
    assert.deepEqual(cut, [], `${look}: a chip's words are cut at its tile's edge`);
    await phone.close();
    // from a phone's width to a small tablet's: what a table holds is read in a column, not letter under letter
    for (const width of [PHONE, 660, 820]) {
      const tab = await open(width);
      const holds = await tab.evaluate(() => (document.querySelector('.holds') as Element).getBoundingClientRect().width);
      assert.ok(holds >= 200, `${look} ${width}: what a table holds is written ${Math.round(holds)} px wide`);
      // as a card it is read whole; from 640 px it is a table that scrolls in its frame
      const aside = await tab.evaluate(() => { const frame = document.getElementById('tables') as HTMLElement; return frame.scrollWidth - frame.clientWidth; });
      if (width === PHONE) assert.ok(aside <= 1, `${look}: a table's card is ${aside} px wider than its frame: its words are read by scrolling sideways`);
      assert.deepEqual(await past(tab), [], `${look} ${width}`);
      await tab.close();
    }
  });
});

/** A fieldset of boxes to tick, as registration/_field.html and Django's own CheckboxSelectMultiple write the tanks of a treatment. */
const TANKS = `<div class="form-grid"><fieldset class="field field-set" id="tanks"><legend>Units</legend><div id="id_units">${['T-01', 'T-02', 'T-03', 'T-04'].map((tank, index) => `<div><label for="id_units_${index}"><input type="checkbox" name="units" value="${index}" id="id_units_${index}"> ${tank}</label></div>`).join('')}</div></fieldset></div>`;
/** Every kind of box a form has, in `.field`s and beside them (a table's cell, a list's search). */
const BOXES = `<form class="record-form"><div class="form-grid"><div class="field"><label for="day">Date</label><input type="text" id="day" data-date-input="day"></div><div class="field"><label for="unit">Unit</label><select id="unit"><option>T-01</option></select></div>
<div class="field"><label for="notes">Notes</label><textarea id="notes"></textarea></div><div class="field"><label for="dose">Dose</label><input type="number" id="dose"></div></div>
<table class="data-table" data-across><tbody><tr><td class="field"><input type="text" id="counted" aria-label="Counted"></td><td><select id="place" aria-label="Place"><option>A</option></select></td><td><input type="number" id="loose" aria-label="Loose"></td></tr></tbody></table></form>
<div class="toolbar"><form class="ui-search"><input type="search" id="search" aria-label="Search"></form></div>`;

test('on a touch screen a list\'s boxes to tick stand a thumb apart, and the whole row ticks its own (UI-C4)', { skip: skipWithout(BROWSERS) }, async () => {
  assert.deepEqual(mirrors('registration/_field.html', 'field{% if field.use_fieldset %} field-set{% endif %}', '<legend>{{ field.label }}</legend>'), []);
  await each(() => TANKS, async (look, open) => {
    const tab = await open(PHONE, true);
    const rows = await tab.evaluate(() => [...document.querySelectorAll('#tanks label')].map((row) => {
      const { top, bottom, left } = row.getBoundingClientRect();
      const box = (row.querySelector('input') as Element).getBoundingClientRect();
      return { top, bottom, left, middle: box.top + box.height / 2 };
    }));
    assert.equal(rows.length, 4);
    rows.forEach((row, index) => {
      const next = rows[index + 1];
      if (next) assert.ok(next.middle - row.middle >= 44, `${look}: the boxes of two tanks are ${Math.round(next.middle - row.middle)} px apart`);
    });
    // a thumb that lands anywhere in a row's 44 px, to its lower edge, ticks that row's tank and no other
    const [first, second] = rows;
    assert.ok(first && second);
    await tab.touchscreen.tap(first.left + 40, first.middle + 20);
    await tab.touchscreen.tap(second.left + 40, second.middle - 20);
    assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll<HTMLInputElement>('#tanks input:checked')].map((box) => box.value)), ['0', '1'], look);
    await tab.close();
  });
});

test('on a touch screen every box is written in 16 px, so a phone does not zoom in on it (UI-C4)', { skip: skipWithout(BROWSERS) }, async () => {
  await each(() => BOXES, async (look, open) => {
    const sizes = (tab: Page): Promise<[string, number][]> => tab.evaluate(() => [...document.querySelectorAll<HTMLElement>('main :is(input, select, textarea)')]
      .map((box) => [box.id, parseFloat(getComputedStyle(box).fontSize)] as [string, number]).filter(([, size]) => size < 16));
    const phone = await open(PHONE, true);
    assert.deepEqual(await sizes(phone), [], `${look}: written smaller than 16 px`);
    // the same in the dialog, where most records are made
    await phone.evaluate(() => { const modal = document.getElementById('modal') as HTMLDialogElement; modal.append(document.querySelector('.record-form') as Element); modal.showModal(); });
    assert.deepEqual(await phone.evaluate(() => [...document.querySelectorAll<HTMLElement>('#modal :is(input, select, textarea)')].filter((box) => parseFloat(getComputedStyle(box).fontSize) < 16).map((box) => box.id)), [], `${look}: in the dialog`);
    await phone.close();
  });
});

test('a label stands nearer its own box than the box before it, so a figure goes where it belongs (UI-C6)', { skip: skipWithout(BROWSERS) }, async () => {
  // the water sample's groups and the storage count's fields: .field after .field in a .form-grid, some with a help text
  for (const template of ['farm/water_record.html', 'inventory/count.html']) assert.deepEqual(mirrors(template, '<div class="form-grid">'), [], template);
  const fields = ['Temperature (°C)', 'Oxygen (mg/l)', 'pH', 'Salinity (‰)'].map((label, index) => `<div class="field"><label for="value-${index}">${label}</label><input type="text" id="value-${index}">${index === 1 ? '<div class="help">Limits for salmon: 7 to 12.</div>' : ''}</div>`).join('');
  await each(() => `<form class="record-form"><fieldset class="form-fieldset"><legend>Water</legend><div class="form-grid" id="values">${fields}</div></fieldset></form>`, async (look, open) => {
    for (const touch of [true, false]) {
      const tab = await open(PHONE, touch);
      const gaps = await tab.evaluate(() => {
        const all = [...document.querySelectorAll('#values > .field')];
        const edge = (part: Element | null | undefined): DOMRect => (part as Element).getBoundingClientRect();
        return all.slice(1).map((field, index) => ({
          before: edge(field.querySelector('label')).top - edge(all[index]?.lastElementChild).bottom,
          own: edge(field.querySelector('input')).top - edge(field.querySelector('label')).bottom,
        }));
      });
      assert.equal(gaps.length, 3);
      for (const { before, own } of gaps) {
        assert.ok(before >= 8 && before > own, `${look}: a label is ${Math.round(before)} px under the field before it and ${Math.round(own)} px over its own box`);
      }
      await tab.close();
    }
  });
});
