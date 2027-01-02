// What a list folds on a phone in a real browser (Playwright on the machine's own Chrome or Edge; skipped where there is
// none; core/folded.py): the filters behind one button with their number in its name, those in force in words beside it while
// it is closed, a long introduction after its second line. In both looks on the REAL shell (frontend/test/pages/
// shell-next.html) with the forms as the templates write them, and in the list-page island. It works by the keyboard, says
// open or closed to a screen reader, and without JavaScript; from 640 px every box stands where it stood without it, and
// paper has the whole introduction and neither button. Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { axe, islandPage, serve } from './island-page.js';
import { LIST_PROPS } from './pages/list-props.js';
import { each, type Look } from './shell.js';

const WIDTHS = [360, 390, 639];
const INTRO = 'A long introduction of the page says what its list is for and how its figures are worked out. '.repeat(5).trim();

/** templates/ui/_folded_filters.html and _folded_intro.html. */
const button = (label: string, open: boolean, said: string): string =>
  `<details class="ui-filters"${open ? ' open' : ''}><summary class="ui-btn">${label}<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"></svg></summary></details>${said ? `<p class="ui-filters-said">${said}</p>` : ''}`;
const more = '<details class="ui-more"><summary><span class="ui-more-closed">Read it all</span><span class="ui-more-open">Show less</span></summary></details>';

/** Every shape a page's form of filters has: the shared list's (its search a form of its own, its Add link after the filters),
 *  the server's in the new look (the search in the same form), one of labelled fields, a row of links with a choice. */
function forms(fold: string, intro: string): (look: Look) => string {
  const site = '<label class="sr-only" for="site-ID">Site</label><select id="site-ID" name="site"><option value="">All sites</option><option value="1" selected>North</option></select>';
  const rest = '<label class="date-filter">From <input type="text" name="from" value=""></label><label class="check"><input type="checkbox" name="voided" value="1"> Show voided</label><button type="submit" class="ui-btn">Filter</button>';
  const own = (id: string): string => site.replaceAll('ID', id) + rest;
  return () => `<h1>List</h1>
<div class="toolbar" id="shared"><form method="get" class="search" role="search"><input type="search" name="q" aria-label="Search"></form>
  <form method="get" class="toolbar-filter feeding-filters">${fold}${own('a')}</form><a class="button" href="/add/">Add</a></div>
<div class="ui-toolbar" id="server"><form method="get" class="ui-list-filters"><div class="ui-search"><input type="search" name="q" aria-label="Search"></div>${fold}<label><span class="sr-only">Site</span><select name="site"><option>North</option></select></label>${rest}</form></div>
<form method="get" class="filters" id="fields">${fold}<div class="field"><label for="f-state">Show</label><select id="f-state" name="state"><option>Open</option></select></div><div class="filters-actions"><button type="submit" class="button button-inline">Filter</button></div></form>
<div class="ui-toolbar filter-bar" id="links">${fold}<div class="ui-seg filter-group" role="group" aria-label="Kind"><a href="?a" aria-pressed="true">All</a><a href="?b" aria-pressed="false">Cages</a></div>
  <form method="get" class="filter-status"><select class="ui-select" name="status" aria-label="Status"><option>All statuses</option></select></form></div>
<p class="panel-help" id="intro">${INTRO}</p>${intro}<p id="after">The list.</p>`;
}

const CONTROLS = ':is(select, input:not([type="search"], [type="hidden"]), button, .ui-seg)';

/** The controls of each form that are in sight, the search and the Add link apart. */
const shown = (tab: Page): Promise<Record<string, number>> => tab.evaluate((controls) => Object.fromEntries(
  ['shared', 'server', 'fields', 'links'].map((id) => [id, [...document.querySelectorAll<HTMLElement>(`#${id} ${controls}`)]
    .filter((each) => each.getClientRects().length).length])), CONTROLS);

const boxes = (tab: Page): Promise<string[]> => tab.evaluate(() => [...document.querySelectorAll<HTMLElement>('main *')]
  .filter((each) => !each.closest('.ui-filters, .ui-filters-said, .ui-more')).map((each) => {
    const box = each.getBoundingClientRect();
    return [each.tagName, box.x, box.y, box.width, box.height].join(' ');
  }));

const visible = (tab: Page, what: string): Promise<boolean> => tab.locator(what).first().isVisible();

/** What a screen reader is told of the first element of `what`: its name and whether it is expanded. */
async function told(tab: Page, what: string): Promise<{ name: string; expanded: unknown }> {
  const client = await tab.context().newCDPSession(tab);
  const { root } = await client.send('DOM.getDocument');
  const { nodeId } = await client.send('DOM.querySelector', { nodeId: root.nodeId, selector: what });
  const { nodes } = await client.send('Accessibility.getPartialAXTree', { nodeId, fetchRelatives: false });
  const node = nodes[0];
  return { name: String(node?.name?.value ?? ''), expanded: node?.properties?.find((each) => each.name === 'expanded')?.value.value };
}

test('on a phone the filters stand behind one button that says their number, and the search and the Add link stay', { skip: skipWithout(BROWSERS) }, async () => {
  await each(forms(button('Filters (1)', false, 'Site: North'), more), async (look, open) => {
    for (const width of WIDTHS) {
      const tab = await open(width, true);      // held: a finger, not a mouse
      const at = `${look} at ${width}`;
      assert.deepEqual(await shown(tab), { shared: 0, server: 0, fields: 0, links: 0 }, `${at}: closed`);
      for (const kept of ['#shared input[type="search"]', '#shared a.button', '#server input[type="search"]', '#shared .ui-filters-said', '#links .ui-filters-said']) {
        assert.ok(await visible(tab, kept), `${at}: ${kept} in sight`);
      }
      const box = await tab.locator('#shared summary').boundingBox();
      assert.ok(box && box.height >= 44, `${at}: a button for a finger`);
      assert.deepEqual(await told(tab, '#shared summary'), { name: 'Filters (1)', expanded: false }, at);
      const foot = await tab.evaluate(() => {
        const [card, last] = ['#fields', '#fields .ui-filters-said'].map((each) => document.querySelector(each)?.getBoundingClientRect().bottom ?? 0);
        return (card ?? 0) - (last ?? 0);
      });
      assert.ok(foot >= 12, `${at}: a closed card has its foot (${foot})`);

      await tab.locator('#shared input[type="search"]').focus();
      await tab.keyboard.press('Tab');
      assert.equal(await tab.evaluate(() => document.activeElement?.tagName), 'SUMMARY', `${at}: the next stop after the search`);
      await tab.keyboard.press('Enter');
      assert.deepEqual(await shown(tab), { shared: 4, server: 0, fields: 0, links: 0 }, `${at}: opened by the keyboard`);
      assert.deepEqual(await told(tab, '#shared summary'), { name: 'Filters (1)', expanded: true }, at);
      assert.equal(await visible(tab, '#shared .ui-filters-said'), false, `${at}: the filters themselves say it now`);
      await tab.keyboard.press('Tab');
      assert.equal(await tab.evaluate(() => document.activeElement?.id), 'site-a', `${at}: on to the first filter`);
      await tab.fill('#shared input[name="from"]', '01.12.2026');
      await tab.locator('#shared summary').click();
      assert.equal((await shown(tab)).shared, 0, `${at}: closed again`);
      assert.equal(await tab.inputValue('#shared input[name="from"]'), '01.12.2026', `${at}: what was typed is kept`);
      for (const id of ['server', 'fields', 'links']) await tab.locator(`#${id} summary`).click();
      assert.deepEqual(await shown(tab), { shared: 0, server: 4, fields: 2, links: 2 }, `${at}: each of the other shapes`);
      assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${at}: no wider than the screen`);
      await tab.close();
    }
  });
});

test('filters the address sets stand open, with and without JavaScript', { skip: skipWithout(BROWSERS) }, async () => {
  await each(forms(button('Filters (1)', true, 'Site: North'), more), async (look, open) => {
    const tab = await open(390);
    assert.deepEqual(await shown(tab), { shared: 4, server: 4, fields: 2, links: 2 }, look);
    const plain = await tab.context().browser()?.newPage({ javaScriptEnabled: false, viewport: { width: 390, height: 844 } });
    assert.ok(plain);
    await plain.goto(tab.url());
    assert.ok(await visible(plain, '#shared select'), `${look}: open`);
    await plain.locator('#shared summary').click();
    assert.equal(await visible(plain, '#shared select'), false, `${look}: closed without a script`);
    await plain.locator('#intro + .ui-more summary').click();
    assert.ok(await visible(plain, '.ui-more-open'), `${look}: the whole introduction without a script`);
    await plain.close();
    await tab.close();
  });
});

test('a long introduction shows two lines and the whole of it at a press', { skip: skipWithout(BROWSERS) }, async () => {
  await each(forms('', more), async (look, open) => {
    for (const width of WIDTHS) {
      const tab = await open(width);
      const seen = (): Promise<{ lines: number; whole: boolean }> => tab.evaluate(() => {
        const intro = document.getElementById('intro') as HTMLElement;
        return { lines: Math.round(intro.clientHeight / parseFloat(getComputedStyle(intro).lineHeight)), whole: intro.scrollHeight <= intro.clientHeight + 1 };
      });
      assert.deepEqual(await seen(), { lines: 2, whole: false }, `${look} at ${width}`);
      assert.deepEqual(await told(tab, '.ui-more summary'), { name: 'Read it all', expanded: false });
      await tab.locator('.ui-more summary').focus();
      await tab.keyboard.press('Enter');
      assert.ok((await seen()).whole, `${look} at ${width}: the whole`);
      assert.deepEqual(await told(tab, '.ui-more summary'), { name: 'Show less', expanded: true });
      await tab.keyboard.press('Enter');
      assert.equal((await seen()).lines, 2, `${look} at ${width}: cut again`);
      await tab.emulateMedia({ media: 'print' });
      assert.ok((await seen()).whole, `${look} at ${width}: the whole on paper`);
      assert.equal(await visible(tab, '.ui-more'), false, 'and no button');
      await tab.close();
    }
  });
});

test('from 640 px every box stands where it stood without the buttons', { skip: skipWithout(BROWSERS) }, async () => {
  const before = new Map<string, string[]>();
  for (const [fold, intro] of [['', ''], [button('Filters (1)', false, 'Site: North'), more]] as const) {
    await each(forms(fold, intro), async (look, open) => {
      for (const width of [640, 1024, 1440]) {
        const tab = await open(width);
        const found = await boxes(tab);
        if (fold) assert.deepEqual(found, before.get(`${look} ${width}`), `${look} at ${width}`);
        else before.set(`${look} ${width}`, found);
        await tab.close();
      }
    });
  }
});

test('the list page island draws the same button and the same introduction', { skip: skipWithout(BROWSERS) }, async () => {
  const props = { ...LIST_PROPS, toolbar: { ...LIST_PROPS.toolbar, fold: { label: 'Filters (1)', rest: 'Filters', chips: [{ label: 'Status: Left', href: '?' }], clear: null, takeOff: 'Take off', covered: '' } },
    notices: [{ key: 'how', tone: 'info', text: INTRO, fold: { more: 'Read it all', less: 'Show less' } }] };
  const server = await serve((theme, language) => islandPage('listpage', props, theme, language, 'Team'));
  const address = server.address();
  const browser = await launch();
  try {
    for (const width of [390, 1440]) {
      const tab = await browser.newPage({ viewport: { width, height: 844 } });
      await tab.goto(`http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}/page/industry/en`);
      await tab.waitForSelector('[data-island="listpage"][data-mounted] .ui-toolbar');
      const phone = width < 640;
      // the list page's own toolbar: on a desk the less used ones are behind the button too (lists.browser.test.ts)
      assert.equal(await visible(tab, '.ui-toolbar select'), !phone, `${width}: the filters`);
      assert.equal(await tab.locator('.ui-filters-button summary').innerText(), phone ? 'Filters (1)' : 'Filters', `${width}: the button`);
      assert.equal(await visible(tab, '.ui-more'), phone, `${width}: the introduction's`);
      assert.ok(await visible(tab, '.ui-toolbar input[type="search"]'), `${width}: the search`);
      if (phone) {
        assert.deepEqual(await told(tab, '.ui-filters-button summary'), { name: 'Filters (1)', expanded: false });
        assert.equal(await tab.locator('.ui-in-force a').textContent(), 'Take off: Status: Left');
        await tab.locator('.ui-filters-button summary').click();
        assert.ok(await visible(tab, '.ui-toolbar select'), 'opened');
      }
      await tab.close();
    }
    for (const theme of ['industry', 'fjord', 'polarnatt', 'nordlys', 'tang', 'laks']) {
      const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
      const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
      await tab.goto(`${origin}/page/${theme}/en`);
      await tab.waitForSelector('[data-island="listpage"][data-mounted] .ui-in-force');
      assert.deepEqual(await axe(tab, origin), [], theme);
      await tab.close();
    }
  } finally {
    await browser.close();
    server.close();
  }
});
