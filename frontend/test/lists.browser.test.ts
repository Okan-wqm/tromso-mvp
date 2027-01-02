// What a person does with a list, in a real browser (Playwright; skipped where there is no Chrome or Edge, never under CI=1), on the list
// page's island with the product's scripts and sheets under its Content-Security-Policy: one line of filters with the rest behind a button,
// a choice by hand applied at once and one by key not, chips that take a filter off; a head that is pressed to sort; a row's fold-out opened
// by press and by key, and in sight on paper; the actions behind one menu; the heads in sight down a long list; a card short enough to be
// read in one glance. That the lists the server draws have the same is core/tests_lists.py. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Browser, Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axe, islandPage, serve, watchCsp } from './island-page.js';
import { LIST_PROPS } from './pages/list-props.js';

const cell = (text: string, more: object = {}) => ({ text, href: null, strong: false, chip: null, chips: [], sub: [], ...more });
const rows = Array.from({ length: 40 }, (_, at) => ({
  key: String(at), status: at === 0 ? 'critical' : null, voided: false, later: ['place', 'by'],
  cells: {
    name: cell(`TT-${String(at).padStart(2, '0')}`, { href: `/open/${at}/`, strong: true, keep: 1, sub: ['Hall A', 'North'], ...(at ? {} : { chips: [{ kind: 'critical', text: 'Critical' }] }) }),
    water: cell('8.1 °C', { chip: { kind: 'stale', text: '8.1 °C' }, keep: 1, sub: ['39 days ago', 'unit sensor #1'] }),
    fish: cell('900'), place: cell('The third hall from the harbour'), why: cell('By the plan of the year'), by: cell('test.person'),
  },
  actions: [{ kind: 'link', href: `/edit/${at}/`, label: 'Edit', icon: 'pencil' }, { kind: 'link', href: `/delete/${at}/`, label: 'Delete', icon: 'trash', danger: true },
    { kind: 'link', href: `/record/${at}/`, label: 'Record', icon: 'plus', labelled: true }],
}));
const PROPS = { ...LIST_PROPS, tabs: null, pager: null, table: {
  label: 'Units', actionsLabel: 'Actions', moreLabel: 'More', openLabel: 'Details', rows, columns: [
    { key: 'name', label: 'Unit', sort: { href: '?tab=pending&sort=-name', direction: 'ascending' } }, { key: 'water', label: 'Water', sort: { href: '?tab=pending&sort=water', direction: null } },
    { key: 'fish', label: 'Fish', numeric: true }, { key: 'place', label: 'Place' }, { key: 'why', label: 'Why', folded: true }, { key: 'by', label: 'By' }] } };
const FOLD = '#content .ui-row-fold >> nth=0';

async function opened(browser: Browser, origin: string, width: number, theme = 'industry', hasTouch = false): Promise<Page> {
  const tab = await browser.newPage({ viewport: { width, height: 800 }, hasTouch, isMobile: hasTouch });
  await tab.goto(`${origin}/page/${theme}/en`);
  await tab.waitForSelector('[data-island="listpage"][data-mounted] table');
  await tab.evaluate(async () => {        // what the shell does on every page (frontend/shell.ts)
    const [filters, menu, scrolls, cards] = await Promise.all(['filters', 'menu', 'scrolls', 'cards'].map((name) => import(`/js/${name}.js`)));
    filters.bindFilters();
    menu.bindMenus();
    scrolls.bindScrolls();
    cards.bindCards();
  });
  return tab;
}

const seen = (tab: Page, what: string): Promise<boolean> => tab.locator(what).first().isVisible();
const sentBy = async (tab: Page, act: () => Promise<unknown>): Promise<URLSearchParams> => {
  const [request] = await Promise.all([tab.waitForRequest((each) => each.isNavigationRequest() && each.url().includes('/en?')), act()]);
  return new URL(request.url()).searchParams;
};
const stays = async (tab: Page, act: () => Promise<unknown>): Promise<void> => {
  const before = tab.url();
  await act();
  await tab.waitForTimeout(300);
  assert.equal(tab.url(), before, 'nothing was sent');
};

test('a list in a browser', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve((theme, language) => islandPage('listpage', PROPS, theme, language, 'Units'));
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    await t.test('on a desk: one line, the rest behind the button, and a choice by hand applies at once', async () => {
      const tab = await opened(browser, origin, 1280);
      const line = await tab.evaluate(() => [...document.querySelectorAll('.ui-list-filters > :is(.ui-search, label[data-often], details)')].map((each) => Math.round(each.getBoundingClientRect().top)));
      assert.equal(line.length, 4);
      assert.ok(Math.max(...line) - Math.min(...line) < 12, `one line: ${line}`);
      assert.equal(await seen(tab, 'input[name="from"]'), false);
      assert.equal(await seen(tab, 'select[name="sort"]'), false, 'the heads sort, on a desk');
      await tab.locator('.ui-filters-button summary').press('Enter');
      assert.ok(await seen(tab, 'input[name="from"]'), 'opened by key');
      // by key the arrow keys go through the choices: nothing is sent before Enter
      await stays(tab, async () => { await tab.focus('select[name="status"]'); await tab.keyboard.press('ArrowDown'); });
      await tab.locator('select[name="department"]').dispatchEvent('pointerdown');
      const sent = await sentBy(tab, () => tab.selectOption('select[name="department"]', 'p:1'));
      assert.deepEqual([sent.get('department'), sent.get('tab'), sent.get('q'), sent.get('sort')], ['p:1', 'pending', 'Alfa', '-days'], 'the view, the search and the order are kept');
      await tab.close();
    });

    await t.test('on a phone: the search and one button; what is in force is said, and nothing goes before it is asked', async () => {
      const tab = await opened(browser, origin, 390);
      assert.ok(await seen(tab, 'input[name="q"]'));
      assert.equal(await tab.locator('.ui-filters-button summary').innerText(), 'Filters (1)');
      for (const filter of ['select[name="department"]', 'input[name="from"]', 'select[name="sort"]']) assert.equal(await seen(tab, filter), false, filter);
      assert.ok(await seen(tab, '.ui-in-force a'));
      const start = await tab.evaluate(() => document.querySelector('.ui-list-bar')?.getBoundingClientRect().height ?? 0);
      assert.ok(start < 110, `the toolbar is ${start} px high`);
      await tab.locator('.ui-filters-button summary').click();
      for (const filter of ['select[name="department"]', 'input[name="from"]', 'select[name="sort"]']) assert.ok(await seen(tab, filter), filter);
      await tab.locator('select[name="sort"]').dispatchEvent('pointerdown');
      await stays(tab, () => tab.selectOption('select[name="sort"]', 'days'));
      assert.equal((await sentBy(tab, () => tab.locator('.ui-filters-more button').click())).get('sort'), 'days');
      await tab.close();
    });

    await t.test('under a finger the button is as tall as its line, and the list keeps its distance', async () => {
      const tab = await opened(browser, origin, 390, 'industry', true);
      const [button, line] = await tab.evaluate(() => ['.ui-filters-button summary', '.ui-list-bar'].map((each) => { const box = document.querySelector(each)!.getBoundingClientRect(); return [box.top, box.bottom, box.height]; }));
      assert.ok(button[2] >= 44, `a thumb's height: ${button}`);
      assert.ok(button[0] >= line[0] - 1 && button[1] <= line[1] + 1, `in its line: ${button}; ${line}`);
      const held = await tab.evaluate(() => { const at = document.querySelector('.ui-filters-button')!; return at.getBoundingClientRect().height - at.firstElementChild!.getBoundingClientRect().height; });
      assert.ok(Math.abs(held) < 1, `nothing of it over its edge: ${held}`);
      await tab.close();
    });
    await t.test('a chip takes its own filter off, a head sorts', async () => {
      const tab = await opened(browser, origin, 1280);
      assert.deepEqual([...(await sentBy(tab, () => tab.locator('.ui-in-force a').first().click())).keys()], ['tab', 'status']);
      const again = await opened(browser, origin, 1280);
      assert.equal(await again.locator('th[aria-sort="ascending"]').count(), 1);
      assert.equal((await sentBy(again, () => again.locator('th[aria-sort] .ui-sort').press('Enter'))).get('sort'), '-name');
      await tab.close();
      await again.close();
    });

    for (const width of [1280, 390]) {
      await t.test(`at ${width}: a row opens by press and by key, and says what it keeps back; on paper it is open`, async () => {
        const tab = await opened(browser, origin, width);
        const arrow = tab.locator('.ui-row-open').first();
        assert.equal(await seen(tab, FOLD), false);
        assert.equal(await arrow.getAttribute('aria-expanded'), 'false');
        await arrow.press('Enter');
        assert.equal(await arrow.getAttribute('aria-expanded'), 'true');
        assert.equal(await tab.evaluate(() => document.querySelector('.ui-row-open')?.getAttribute('aria-controls') === document.querySelector('.ui-row-fold')?.id), true);
        const said = await tab.locator(FOLD).innerText();
        for (const word of ['North', 'unit sensor #1', 'By the plan of the year']) assert.ok(said.includes(word), word);
        if (width < 640) assert.ok(await seen(tab, '[data-open] [data-label="Place"]'), 'the values its card left out');
        await arrow.click();
        assert.equal(await seen(tab, FOLD), false);
        if (width < 640) assert.equal(await seen(tab, '[data-label="Place"]'), false);
        await tab.emulateMedia({ media: 'print' });
        assert.ok(await seen(tab, FOLD), 'paper has nothing to press');
        for (const gone of ['.ui-row-open', '.ui-menu-open', '.ui-in-force', '.ui-list-filters']) assert.equal(await seen(tab, gone), false, gone);
        await tab.close();
      });

      await t.test(`at ${width}: one action in words, the others in a menu that the keyboard opens, walks and leaves`, async () => {
        const tab = await opened(browser, origin, width);
        const actions = tab.locator('.ui-row-actions').first();
        assert.equal(await actions.locator(':scope > :is(a, button)').count(), 2);
        const menu = actions.locator('.ui-menu-open');
        assert.equal(await menu.getAttribute('aria-label'), 'More: TT-00');
        await menu.press('Enter');
        const lines = tab.locator('.ui-menu:popover-open .ui-menu-item');
        await lines.first().waitFor();
        assert.deepEqual(await lines.allInnerTexts(), ['Edit', 'Delete'], 'what deletes stands last');
        await tab.waitForFunction(() => document.activeElement?.textContent === 'Edit');
        await tab.keyboard.press('ArrowDown');
        assert.equal(await tab.evaluate(() => document.activeElement?.textContent), 'Delete');
        const box = await lines.last().boundingBox();
        assert.ok(box && box.x >= 0 && box.x + box.width <= width && box.y + box.height <= 800, 'in the window');
        await tab.keyboard.press('Escape');
        assert.equal(await tab.locator('.ui-menu:popover-open').count(), 0);
        assert.equal(await tab.evaluate(() => document.activeElement?.getAttribute('aria-label')), 'More: TT-00', 'the focus goes back');
        await tab.close();
      });
    }

    await t.test('the heads stay in sight down a long list; a table wider than its frame scrolls in it and covers nothing', async () => {
      const tab = await opened(browser, origin, 1280);
      await tab.waitForSelector('.ui-table-wrap[data-fits]');
      await tab.evaluate(() => { document.querySelectorAll('.ui-table tbody tr')[50]?.scrollIntoView({ block: 'center' }); });
      const head = await tab.evaluate(() => document.querySelector('.ui-table thead th')?.getBoundingClientRect().top ?? -1);
      assert.ok(head >= 0 && head < 120, `the heads are at ${head}`);
      await tab.close();
    });

    // a tablet held upright, an office screen at 200 %: the last columns (a withdrawal among them) lay under the row's actions
    await t.test('between a phone and a desk a row is a card, with nothing of it past an edge', async () => {
      for (const width of [640, 768, 899]) {
        const tab = await opened(browser, origin, width);
        assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1), `${width}: the page never scrolls sideways`);
        assert.ok(await tab.evaluate(() => { const frame = document.querySelector('.ui-table-wrap'); return frame !== null && frame.scrollWidth <= frame.clientWidth + 1; }), `${width}: the list neither`);
        assert.ok(await seen(tab, '#content .ui-filters-button summary') && !(await seen(tab, 'label[data-often]')), `${width}: one button for the filters, the sorting among them`);
        await tab.click('#content .ui-row-open >> nth=0');
        assert.ok(await seen(tab, FOLD), `${width}: its card opens`);
        await tab.close();
      }
      const desk = await opened(browser, origin, 900);
      assert.ok(await seen(desk, '#content thead th'), 'a table from 900 px');
      await desk.close();
    });

    await t.test('a row and a card are short', async () => {
      const tall = (tab: Page) => tab.evaluate(() => Math.max(...[...document.querySelectorAll('.ui-table tbody tr:not(.ui-row-fold)')].map((each) => each.getBoundingClientRect().height)));
      const desk = await opened(browser, origin, 1280);
      assert.ok(await tall(desk) <= 96, `${await tall(desk)}`);
      await desk.close();
      const phone = await opened(browser, origin, 390);
      assert.ok(await tall(phone) <= 240, `${await tall(phone)}`);
      await phone.close();
    });

    for (const theme of ['industry', 'polarnatt']) {
      await t.test(`${theme}: all of it open, no CSP violation and no serious axe finding`, async () => {
        const tab = await browser.newPage({ viewport: { width: 1280, height: 800 } });
        const violations = await watchCsp(tab);
        await tab.close();
        for (const width of [1280, 390]) {
          const list = await opened(browser, origin, width, theme);
          const found = await watchCsp(list);
          await list.locator('.ui-filters-button summary').click();
          await list.locator('.ui-row-open').first().click();
          assert.deepEqual(await axe(list, origin), [], `${width}`);
          assert.deepEqual([...violations, ...found], []);
          await list.close();
        }
      });
    }
  } finally {
    await browser.close();
    server.close();
  }
});
