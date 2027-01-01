// What a page tells in a real browser (Playwright on the machine's own Chrome or Edge; skipped where there is none), by the
// shared list page (core.listprops: over, explained, column(help=)): two notices in sight and the others behind one button
// with the worst of their tones; how a figure is worked out behind one button at the foot and behind the "?" of its column;
// all of it by the keyboard, for a finger, by the browser's own search and on paper; and an island that could not be drawn says
// so in its place (frontend/stale.ts). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axe, islandPage, lowContrast, serve, watchCsp } from './island-page.js';
import { LIST_PROPS } from './pages/list-props.js';

const warning = (key: string, more = {}) => ({ key, tone: 'warning' as const, text: `Something is wrong with ${key}.`, ...more });
const which = { label: 'Which (2)', text: 'Until then their feed is not counted.', items: [{ text: 'T-01', href: '/t/1/' }, { text: 'T-02', href: null }] };
const PROPS = {
  ...LIST_PROPS,
  notices: [{ ...warning('a'), tone: 'critical' as const, links: [{ href: '/a/', label: 'Put it right' }] }, warning('b', { which }), warning('c'), warning('d')],
  noticesMore: { after: 2, tone: 'warning' as const, label: '2 more warnings' },
  how: { label: 'How it is worked out', parts: [{ title: 'Days', text: 'The days asked for, a half day as 0.5.', items: [] }, { title: '', text: 'Holidays are not counted.', items: [] }] },
  table: { ...LIST_PROPS.table, columns: LIST_PROPS.table.columns.map((column) => (column.key === 'days' ? { ...column, help: 'The days asked for, a half day as 0.5.' } : column)) },
};

const inSight = (tab: Page, text: string): Promise<boolean> => tab.getByText(text, { exact: false }).first().isVisible();

test('what a page tells', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve((theme, language) => (language === 'xx'
    ? islandPage('listpage', { notices: 'not a list' }, theme, 'en', 'Leave').replace('<main class="content" id="content" data-measure="fluid">', (main) => `${main}<div id="page-old" hidden data-failed="This part of the page could not be shown" data-again="Load it again"></div>`)
      .replace('</body>', '<script type="module" src="/js/stale.js"></script></body>')
    : islandPage('listpage', PROPS, theme, language, 'Leave')));
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  const check = (name: string, at: string, options: object, body: (tab: Page, csp: string[]) => Promise<void>) => t.test(name, async () => {
    const tab = await browser.newPage({ viewport: { width: 1280, height: 900 }, ...options });
    const csp = await watchCsp(tab);
    await tab.goto(`${origin}/page/${at}`);
    await body(tab, csp);
    assert.deepEqual(csp, [], 'CSP');
    await tab.close();
  });
  try {
    await check('two in sight, the others by one press of the keyboard', 'industry/en', {}, async (tab) => {
      await tab.waitForSelector('.ui-notices');
      assert.deepEqual([await inSight(tab, 'wrong with a'), await inSight(tab, 'wrong with b'), await inSight(tab, 'wrong with c')], [true, true, false]);
      await tab.locator('.ui-notices-more > summary').focus();
      await tab.keyboard.press('Enter');
      assert.deepEqual([await inSight(tab, 'wrong with c'), await inSight(tab, 'wrong with d')], [true, true]);
      assert.equal(await inSight(tab, 'T-02'), false);
      await tab.locator('.ui-notice-which > summary').focus();
      await tab.keyboard.press('Space');
      assert.deepEqual([await inSight(tab, 'T-02'), await inSight(tab, 'Until then')], [true, true]);
    });
    await check('a column’s words open beside its name and close by Escape, the focus back on its button', 'industry/en', {}, async (tab) => {
      const button = tab.getByRole('button', { name: 'Days?' });
      await button.focus();
      await tab.keyboard.press('Enter');
      const words = tab.locator('.ui-help-words:popover-open');
      assert.equal(await words.innerText(), 'Days\nThe days asked for, a half day as 0.5.');
      const box = await words.boundingBox();
      assert.ok(box && box.x >= 0 && box.x + box.width <= 1280 && box.y >= 0, 'on the screen');
      await tab.keyboard.press('Escape');
      assert.equal(await words.count(), 0);
      assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('aria-label')), 'Days?');
    });
    await check('the browser’s own search finds what is folded', 'industry/en', {}, async (tab) => {
      await tab.waitForSelector('.ui-how');
      assert.equal(await inSight(tab, 'Holidays are not counted'), false);
      await tab.goto('about:blank');
      await tab.goto(`${origin}/page/industry/en#:~:text=Holidays%20are%20not%20counted`);        // the same search, asked by the address
      await tab.waitForSelector('.ui-how[open]');
      assert.equal(await inSight(tab, 'Holidays are not counted'), true);
    });
    await check('for a finger every button is 48 px, and nothing scrolls sideways at 360', 'industry/en', { viewport: { width: 360, height: 800 }, hasTouch: true, isMobile: true }, async (tab) => {
      await tab.waitForSelector('.ui-how');
      await tab.locator('.ui-notices-more > summary').tap();
      for (const each of ['.ui-notices-more > summary', '.ui-notice-which > summary', '.ui-how > summary']) {
        const box = await tab.locator(each).first().boundingBox();
        assert.ok(box && box.height >= 47.9, `${each}: ${box?.height}`);
      }
      assert.equal(await tab.locator('.ui-help').first().isVisible(), false);      // a card has no head: `How` has the words
      await tab.locator('.ui-how > summary').tap();
      assert.equal(await tab.locator('.ui-how dd').first().isVisible(), true);
      assert.equal(await tab.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), 0);
    });
    await check('paper has all of it and no button', 'industry/en', {}, async (tab) => {
      await tab.waitForSelector('.ui-how');
      await tab.emulateMedia({ media: 'print' });
      for (const text of ['wrong with d', 'T-02', 'Until then', 'Holidays are not counted']) assert.ok(await inSight(tab, text), text);
      assert.equal(await tab.locator('.ui-help').first().isVisible(), false);
      assert.equal(await tab.locator('.ui-notices-more > summary').isVisible(), false);
    });
    for (const theme of ['industry', 'fjord', 'polarnatt', 'nordlys', 'tang', 'laks']) {
      await check(`${theme}: readable, no serious finding of axe`, `${theme}/en`, {}, async (tab) => {
        await tab.waitForSelector('.ui-how');
        await tab.evaluate(() => { document.querySelectorAll('details').forEach((each) => { each.open = true; }); });
        assert.deepEqual(await lowContrast(tab, '.ui-notice-said, .ui-notice-which, .ui-notices-more > summary, .ui-how > summary, .ui-how-parts dt, .ui-how-parts dd'), []);
        assert.deepEqual(await axe(tab, origin), []);
      });
    }
    await check('an island that cannot be drawn says so in its place, with the way to load the page again', 'industry/xx', {}, async (tab) => {
      const said = tab.locator('[data-island] [role="alert"]');
      await said.waitFor();
      assert.equal(await said.locator('.ui-empty-title').innerText(), 'This part of the page could not be shown');
      await said.getByRole('link', { name: 'Load it again' }).click();
      await said.waitFor();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
