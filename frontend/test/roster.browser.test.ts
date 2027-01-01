// The roster grid in a real browser (Playwright; skipped where there is no Chrome or Edge, never under CI=1). It holds: the
// arrow keys move between the cells' controls (skipping a day with none), Home and End to the row's ends; the whole paint
// works by keyboard alone (choose a shift in the paint bar, select cells with Space and Enter, Apply) and posts the choice
// and the selected cells with the CSRF token; choosing the same paint again empties the selection; no CSP violation and
// no serious axe finding in any theme, at 1440 and at 390 wide, and the page never wider than the screen. On a phone, in both
// looks, the person's name stays while the week scrolls beside it and each day says its weekday: whose Friday is touched is
// read beside it (the name was 224 px wide and left the screen with the first swipe). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axe, islandPage, serve, watchCsp } from './island-page.js';
import { ROSTER_PROPS } from './pages/roster-props.js';
import { linksOf, mirrors } from './sheets.js';

const THEMES = ['industry', 'fjord', 'polarnatt', 'nordlys', 'tang', 'laks'];

// a whole week, as the server sends it (hr.resources.roster.list_next_props), and the classic page's table (templates/hr/roster.html)
const WEEK = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((weekday, index) => ({ key: `2026-11-${23 + index}`, weekday }));
const WEEK_PROPS = { ...ROSTER_PROPS, days: WEEK.map((day) => ({ ...day, head: `${day.weekday} ${day.key.slice(8)}.11.2026`, sub: '' })),
  rows: ROSTER_PROPS.rows.map((row, n) => ({ ...row, cells: WEEK.map((day) => ({ key: `${n + 1}:${day.key}`, add: { href: '#', label: 'Plan this day' } })) })) };
const CLASSIC = ['<table class="data-table roster" data-roster>', 'class="roster-paint" data-roster-paint', "data-weekday=\"{{ cell.day|date:'D' }}\"", 'class="roster-cell{%'];
const classic = () => `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>classic</title>${linksOf('app_base.html')}<link rel="stylesheet" href="/css/hr.css"></head><body><main class="content"><form class="roster-paint" data-roster-paint></form><div class="table-wrap">${CLASSIC[0]}
<thead><tr><th scope="col">Employee</th>${WEEK.map((day) => `<th scope="col" class="roster-day">${day.weekday}<span class="row-sub">${day.key.slice(8)}.11.</span></th>`).join('')}<th scope="col" class="num">Planned (h)</th></tr></thead>
<tbody><tr><th scope="row"><span class="row-title">Test Divertechnician-Haugland</span><span class="row-sub">Test Hall A</span></th>${WEEK.map((day) =>
    `<td class="roster-cell" data-weekday="${day.weekday}" data-roster-cell><a class="roster-add" href="#">+</a></td>`).join('')}<td class="num">0</td></tr></tbody></table></div></main></body></html>`;
// the classic paint bar with its script
const PAINT = ['class="roster-paint" data-roster-paint hidden>', '<input type="hidden" name="shift" value="">', 'data-shift="{{ shift.pk }}" aria-pressed="false"',
  '<button type="button" class="button button-ghost" data-roster-clear>', '<button type="submit" class="button button-inline">'];
const painted = () => `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>classic</title>${linksOf('app_base.html')}<link rel="stylesheet" href="/css/hr.css"></head><body><main class="content">
<form method="post" action="/plan" ${PAINT[0]}${PAINT[1]}<button type="button" class="shift-chip" data-shift="5" aria-pressed="false">TD</button>${PAINT[3]}Clear selection</button>${PAINT[4]}Apply to the selected days</button></form>
<table class="data-table roster" data-roster><tbody><tr><th scope="row">Test Person</th>${WEEK.map((day) => `<td class="roster-cell" data-roster-cell data-cell="1:${day.key}"><a class="roster-add" href="#">+</a></td>`).join('')}</tr></tbody></table>
</main><script type="module" src="/js/roster.js"></script></body></html>`;

test('the roster grid in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve((theme, language) => islandPage('rostergrid', ROSTER_PROPS, theme, language, 'Shift schedule'));
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const focused = (tab: import('playwright-core').Page) => tab.evaluate(() => {
    const here = document.activeElement as HTMLElement | null;
    return here?.getAttribute('href') ?? here?.getAttribute('aria-label') ?? here?.textContent ?? '';
  });
  try {
    await t.test('the arrow keys move between the cells, Home and End to the row ends', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/industry/en`);
      await tab.waitForSelector('[data-island="rostergrid"][data-mounted] table');
      await tab.focus('a[href="/hr/schedule/7/"]');
      await tab.keyboard.press('ArrowRight');
      assert.equal(await focused(tab), '/hr/schedule/new/?employee=1&day=2026-11-24');
      await tab.keyboard.press('ArrowDown');
      assert.equal(await focused(tab), '/hr/schedule/9/');
      await tab.keyboard.press('ArrowLeft');                 // the day the viewer does not reach has no control: stays
      assert.equal(await focused(tab), '/hr/schedule/9/');
      await tab.keyboard.press('ArrowUp');
      await tab.keyboard.press('End');
      assert.equal(await focused(tab), '/hr/schedule/8/');
      await tab.keyboard.press('Home');
      assert.equal(await focused(tab), '/hr/schedule/7/');
      await tab.close();
    });

    await t.test('paint by keyboard alone: choose, select with Space and Enter, Apply posts the choice and the cells', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/industry/en`);
      await tab.waitForSelector('[data-island="rostergrid"][data-mounted] table');
      assert.equal(await tab.isDisabled('button[type="submit"]'), true, 'nothing to apply yet');
      await tab.focus('button.ui-roster-choice:has-text("TD")');
      await tab.keyboard.press('Enter');
      assert.equal(await tab.getAttribute('button.ui-roster-choice:has-text("TD")', 'aria-pressed'), 'true');
      await tab.focus('button.ui-roster-pick[aria-label="Test Person, Mon 23.11.2026: TD"]');
      await tab.keyboard.press('Space');
      await tab.keyboard.press('ArrowDown');                 // (Test Second's Monday has no control) next: none; stays
      await tab.keyboard.press('ArrowRight');
      assert.equal(await focused(tab), 'Test Person, Tue 24.11.2026');
      await tab.keyboard.press('Enter');
      assert.equal(await tab.getAttribute('button[aria-label="Test Person, Mon 23.11.2026: TD"]', 'aria-pressed'), 'true');
      assert.equal(await tab.getAttribute('button[aria-label="Test Person, Tue 24.11.2026"]', 'aria-pressed'), 'true');
      await tab.evaluate(() => { document.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault()); });
      await tab.focus('button[type="submit"]');
      await tab.keyboard.press('Enter');
      const sent = await tab.evaluate(() => [...new FormData(document.querySelector('form') as HTMLFormElement).entries()].map(([k, v]) => [k, String(v)]));
      assert.deepEqual(sent, [['csrfmiddlewaretoken', 'test-token'], ['next', '/hr/schedule/?week=2026-11-23'], ['shift', '5'],
        ['cells', '1:2026-11-23'], ['cells', '1:2026-11-24']]);
      await tab.click('button.ui-roster-choice:has-text("TD")');           // the same paint again: nothing chosen, nothing selected
      assert.equal(await tab.locator('[aria-pressed="true"]').count(), 0);
      assert.equal(await tab.locator('button.ui-roster-pick').count(), 0, 'the cells are links again');
      await tab.close();
    });

    await t.test('the classic look: nothing to apply without a shift and a day, and the button says so', async () => {
      assert.deepEqual(mirrors('hr/roster.html', ...PAINT, 'data-cell="{{ row.employee.pk }}:'), [], 'the classic paint is the template\'s');
      const page = await serve(() => painted(), []);
      const at = page.address();
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      try {
        await tab.goto(`http://127.0.0.1:${typeof at === 'object' && at ? at.port : 0}/page/industry/en`);
        await tab.waitForSelector('form[data-roster-paint]:not([hidden])');
        const off = () => tab.isDisabled('button[type="submit"]');
        assert.equal(await off(), true, 'nothing chosen');
        await tab.click('button[data-shift="5"]');
        assert.equal(await off(), true, 'a shift, no day');
        await tab.click('td[data-cell="1:2026-11-23"] a');
        assert.equal(await off(), false);
        await tab.click('button[data-roster-clear]');
        assert.equal(await off(), true, 'the days taken away');
        await tab.click('td[data-cell="1:2026-11-23"] a');
        await tab.click('button[data-shift="5"]');
        assert.equal(await off(), true, 'the shift taken away');
        await tab.click('button[data-shift="5"]');
        await tab.click('td[data-cell="1:2026-11-24"] a');
        await tab.evaluate(() => { document.addEventListener('submit', (event) => event.preventDefault()); });
        await tab.click('button[type="submit"]');
        assert.deepEqual(await tab.evaluate(() => [...new FormData(document.querySelector('form') as HTMLFormElement).entries()].map(([k, v]) => [k, String(v)])),
          [['shift', '5'], ['cells', '1:2026-11-24']]);
      } finally {
        await tab.close();
        page.close();
      }
    });

    for (const look of ['next', 'classic']) {
      await t.test(`${look} look on a phone: whose day it is stays readable to the end of the week`, async () => {
        assert.deepEqual(mirrors('hr/roster.html', ...CLASSIC), [], 'the classic table is the template\'s');
        const page = await serve((theme, language) => (look === 'next' ? islandPage('rostergrid', WEEK_PROPS, theme, language, 'Shift schedule') : classic()));
        const at = page.address();
        const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
        try {
          await tab.goto(`http://127.0.0.1:${typeof at === 'object' && at ? at.port : 0}/page/industry/en`);
          await tab.waitForSelector('table tbody td[data-roster-cell]');
          const seen = await tab.evaluate(() => {
            const wrap = document.querySelector('table')?.parentElement as HTMLElement;
            wrap.scrollLeft = wrap.scrollWidth;
            const frame = wrap.getBoundingClientRect();
            const name = wrap.querySelector('tbody th')?.getBoundingClientRect() as DOMRect;
            const days = [...wrap.querySelectorAll('tbody tr:first-child td[data-roster-cell]')];
            const clear = days.filter((day) => { const box = day.getBoundingClientRect(); return box.left >= name.right - 1 && box.right <= frame.right + 1; });
            const dates = [...wrap.querySelectorAll('thead th')].slice(1, 8).map((head) => {
              const text = document.createRange();
              text.selectNodeContents(head);
              return new Set([...text.getClientRects()].map((box) => Math.round(box.top))).size;
            });
            return { lines: Math.max(...dates), width: Math.max(...days.map((day) => day.getBoundingClientRect().width)), nameIn: name.left >= frame.left - 1 && name.right <= frame.right, share: name.width / frame.width,
              clear: clear.length, says: days.map((day) => getComputedStyle(day, '::before').content.replaceAll('"', '')) };
          });
          assert.equal(seen.nameIn, true, 'the name is in the frame');
          assert.ok(seen.share < 0.45, `the name leaves room for the days (${seen.share})`);
          assert.ok(seen.clear >= 1, 'a whole day beside it');
          assert.ok(seen.lines <= 2, `a day's date is not broken (${seen.lines} lines)`);
          assert.ok(seen.width <= 128, `a day is no wider than it needs (${seen.width})`);
          assert.deepEqual(seen.says, WEEK.map((day) => day.weekday), 'each day says its weekday');
          // On paper the head stands over the days, and nothing is positioned: Chrome left the first sheet's people unpainted for
          // the corner marks of the plate under the table ("What the marks say").
          await tab.evaluate(() => document.querySelector('.ui-roster')?.insertAdjacentHTML('afterend', '<section class="ui-plate"></section>'));
          await tab.emulateMedia({ media: 'print' });
          assert.deepEqual(await tab.evaluate(() => [...document.querySelectorAll('.ui-roster ~ .ui-plate')].map((plate) =>
            [getComputedStyle(plate).position, getComputedStyle(plate, '::before').display])), look === 'next' ? [['static', 'none']] : [], 'printed');
          assert.deepEqual(await tab.evaluate(() => [getComputedStyle(document.querySelector('tbody th') as Element).position,
            getComputedStyle(document.querySelector('td[data-roster-cell]') as Element, '::before').content,
            ...[...document.querySelectorAll('.roster-paint, .ui-roster-paint')].map((bar) => getComputedStyle(bar).display)]), ['static', 'none', 'none'], 'printed');
        } finally {
          await tab.close();
          page.close();
        }
      });
    }

    for (const theme of THEMES) {
      for (const width of [1440, 390]) {
        await t.test(`${theme} at ${width}: no CSP violation, no serious axe finding, no page-wide scroll`, async () => {
          const tab = await browser.newPage({ viewport: { width, height: 900 } });
          const violations = await watchCsp(tab);
          await tab.goto(`${origin}/page/${theme}/en`);
          await tab.waitForSelector('[data-island="rostergrid"][data-mounted] table');
          await tab.click('button.ui-roster-choice:has-text("Off")');       // the paint's own state, checked too
          await tab.click('button.ui-roster-pick >> nth=0');
          assert.deepEqual(violations, [], 'CSP violations');
          assert.deepEqual(await axe(tab, origin), [], 'axe');
          assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'no page-wide scroll');
          await tab.close();
        });
      }
    }
  } finally {
    await browser.close();
    server.close();
  }
});
