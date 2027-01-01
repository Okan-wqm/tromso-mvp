// The ± button of a number box that takes a value below 0 (frontend/sign-key.ts), in a real browser with the real shell,
// scripts and sheets, in both looks: on a touch screen (Playwright's emulation of one, `pointer: coarse`; what the keypad of an
// iPhone shows is not seen here) it stands inside its box, a thumb wide, changes the sign and keeps the box's focus; a box
// that takes no negative value has none; with a mouse there is none at all, and the box is the box it was. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BROWSERS, skipWithout } from './browsers.js';
import { mirrors } from './sheets.js';
import { each } from './shell.js';

const SIGN = 'data-sign="Change the sign (+/−)"';
/** As Django's own widgets write them: a form's field, one that takes no negative value, a round's cell, a closed one. */
const BOXES = `<form class="record-form"><div class="form-grid">
<div class="field"><label for="temperature">Temperature (°C)</label><input type="text" inputmode="decimal" id="temperature" ${SIGN}></div>
<div class="field"><label for="oxygen">Oxygen (mg/L)</label><input type="text" inputmode="decimal" id="oxygen"></div>
<div class="field"><label for="closed">Offset</label><input type="text" inputmode="decimal" id="closed" value="2" disabled ${SIGN}></div></div>
<div class="table-wrap"><table class="data-table round-table"><tbody><tr><td class="field"><input type="text" inputmode="decimal" id="cell" aria-label="T-01" ${SIGN}></td><td class="field"><input type="text" inputmode="decimal" id="plain" aria-label="T-01, oxygen"></td></tr></tbody></table></div></form>`;

test('a box that may be below 0 has a ± on a touch screen that changes the sign and keeps the focus (FBK-4)', { skip: skipWithout(BROWSERS) }, async () => {
  assert.deepEqual(mirrors('farm/water_round.html', '<table class="data-table round-table">'), []);
  await each(() => BOXES, async (look, open) => {
    const phone = await open(390, true);
    const keys = phone.locator('.ui-sign-key:visible');
    assert.equal(await keys.count(), 2, `${look}: the two open boxes that take a negative value, and no other`);
    await phone.evaluate(() => { document.body.dataset.typed = '0'; document.addEventListener('input', () => { document.body.dataset.typed = String(Number(document.body.dataset.typed) + 1); }); });
    for (const id of ['temperature', 'cell']) {
      const [box, key] = [phone.locator(`#${id}`), phone.locator(`#${id} + .ui-sign-key`)];
      const [outer, inner] = [await box.boundingBox(), await key.boundingBox()];
      assert.ok(outer && inner);
      assert.ok(inner.width >= 44 && inner.height >= 44, `${look} ${id}: ${inner.width} × ${inner.height} px`);
      assert.ok(inner.x >= outer.x && inner.x + inner.width <= outer.x + outer.width && inner.y >= outer.y && inner.y + inner.height <= outer.y + outer.height, `${look} ${id}: the button stands outside its box`);
      assert.equal(await key.getAttribute('aria-label'), 'Change the sign (+/−)');
      const held = (): Promise<[string, string]> => phone.evaluate((name) => [(document.getElementById(name) as HTMLInputElement).value, document.activeElement?.id ?? ''], id);
      await phone.touchscreen.tap(inner.x + inner.width / 2, inner.y + inner.height / 2);                   // an empty box: the minus
      assert.deepEqual(await held(), ['-', id], look);
      await phone.keyboard.type('1,5');                                                                      // typed on in the same box
      assert.deepEqual(await held(), ['-1,5', id], look);
      await phone.touchscreen.tap(inner.x + 2, inner.y + 2);
      assert.deepEqual(await held(), ['1,5', id], look);
      await phone.touchscreen.tap(inner.x + inner.width - 2, inner.y + inner.height - 2);
      assert.deepEqual(await held(), ['-1,5', id], look);
      // what is typed is read whole: it never runs under the button
      assert.ok(await box.evaluate((part) => parseFloat(getComputedStyle(part).paddingRight)) >= inner.width, `${look} ${id}: the figure runs under the button`);
    }
    assert.ok(Number(await phone.evaluate(() => document.body.dataset.typed)) >= 6, `${look}: a press is an input as any other`);
    await phone.close();

    const desk = await open(1366);
    assert.equal(await desk.locator('.ui-sign-key:visible').count(), 0, `${look}: a button with a mouse`);
    const sizes = await desk.evaluate(() => ['temperature', 'oxygen', 'cell', 'plain'].map((id) => { const { width, height } = (document.getElementById(id) as Element).getBoundingClientRect(); return [Math.round(width), Math.round(height)]; }));
    assert.deepEqual([sizes[0], sizes[2]], [sizes[1], sizes[3]], `${look}: a box is another size for its button`);
    await desk.close();
  });
});
