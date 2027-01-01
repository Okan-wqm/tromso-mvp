// What a page says stands where it can be read, in a real browser, in both looks, with the product's own sheets. It holds:
// - a help text after a field, a button or a notice stands clear of it: it was pulled up over the lower edge of whatever
//   came before it, as if that were always a heading (FPG-12), and so was the button that opens a folded introduction;
// - on a phone a tile's name, sub-lines and source and the bottom bar's names are whole: they were cut with an ellipsis
//   and the rest in a title, which a touch cannot open (FPG-19);
// - a name with no place to break (a serial number, a pasted code) never pushes a phone's page sideways, in a list whose column grows with
//   its words either (FPG-26);
// - the lines over a list's section stand inside its plate (FPG-13).
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { islandPage, serve } from './island-page.js';
import { linksOf, mirrors } from './sheets.js';

const LONG = 'SN4408812007715530961142087355120096317745208871';
const HELP = 'What the box is for, said under it in a sentence that is longer than one line on a phone.';
const MORE = '<details class="ui-more"><summary><span class="ui-more-closed">Show all</span><span class="ui-more-open">Show less</span></summary></details>';
const BEFORE: [string, string][] = [
  ['a heading', '<h2 class="edge">Notes</h2>'],
  ['a textarea', '<textarea class="edge" rows="2"></textarea>'],
  ['a field', '<p class="field edge"><label for="n">Name</label><input id="n"></p>'],
  ['a button', '<p class="edge"><button type="button" class="ui-btn">Save</button></p>'],
  ['a notice', '<div class="ui-notice edge" role="status"><div class="ui-notice-body">Nothing is sent yet.</div></div>'],
];
const TILES = ['Cleaner fish among the stocked units of the site', 'Dead fish recorded since midnight, every cause', 'Planned today'].map((label) => `<a class="ui-tile" href="#">
  <span class="ui-tile-label"><span class="ui-tile-label-text" title="${label}">${label}</span></span><span class="ui-tile-figure" data-figure>12,345</span>
  <span class="ui-tile-sub">of 52,340 fish stocked in nine units</span><span class="ui-tile-sub2">the last one three days ago</span><span class="ui-tile-source">Stock ledger, worked out 13:42</span></a>`).join('');
const BAR = ['Production units', 'Overvåking', 'Vannkjemikalkulator', 'Helsehendelser'].map((name) => `<a class="ui-bottombar-link" href="#"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true"></svg><span class="ui-bottombar-label">${name}</span></a>`).join('');
const COPIED: [string, string[]][] = [
  ['app_base.html', ['<nav class="ui-bottombar"', '<a class="ui-bottombar-link" href="{{ entry.url }}"', '<span class="ui-bottombar-label">{{ entry']],
  ['ui/_folded_intro.html', ['<details class="ui-more"><summary><span class="ui-more-closed">']],
  ['_metric_card.html', ['<span class="ui-tile-sub">{{ sub }}</span>', '<span class="ui-tile-sub2">{{ sub2 }}</span>', '<span class="ui-tile-source" data-source>']],
];

const page = (look: string): string => `<!doctype html><html lang="nb" data-theme="${look === 'next' ? 'industry' : 'dark'}"${look === 'next' ? ' data-ui="next"' : ''}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Words</title>${linksOf('app_base.html')}</head><body><main class="content" id="content">
<div class="page-head ui-head"><div class="page-title"><h1>${LONG}</h1></div></div><ul class="audit"><li><h2>${LONG}</h2></li><li><h3>${LONG}</h3></li><li><h4>${LONG}</h4></li></ul><fieldset class="field field-set"><legend>Units</legend><div class="ui-checks"><label class="ui-check"><input type="checkbox"> ${LONG}</label><label class="ui-check"><input type="checkbox"> TT-02</label></div><label class="check"><input type="checkbox"> ${LONG}</label></fieldset><section class="card">
${BEFORE.map(([said, before]) => `<div class="pair" data-said="${said}">${before}<p class="panel-help after">${HELP}</p></div><div class="pair" data-said="the button under ${said}">${before}${MORE.replace('ui-more"', 'ui-more after"')}</div>`).join('')}
</section><div class="ui-tiles" data-fixed>${TILES}</div><div class="ui-tiles">${TILES}</div></main><nav class="ui-bottombar" aria-label="Main">${BAR}</nav></body></html>`;

const LIST = { csrfToken: 't', tabs: null, toolbar: { search: null, filters: [], extras: [], actions: [] }, notices: [], lines: [], groups: null, cards: null, charts: null, timeline: null, pager: null,
  table: { label: 'Counts', actionsLabel: 'Actions', columns: [{ key: 'week', label: 'Week' }], rows: [] }, empty: { title: 'No count yet', text: null, link: null, add: null },
  sections: [{ key: 'weeks', title: 'Weekly averages', lines: ['The latest 12 weeks of counts, per site.'], columns: [{ key: 'week', label: 'Week' }], rows: [{ key: '1', status: null, cells: { week: { text: 'Week 48' } }, actions: [] }] }] };

/** The words of these elements that are cut, each with its element's class. */
const cut = (tab: Page, selector: string) => tab.evaluate((wanted) => Array.from(document.querySelectorAll<HTMLElement>(wanted))
  .filter((each) => each.scrollWidth > each.clientWidth + 1 || each.scrollHeight > each.clientHeight + 2).map((each) => `${each.className}: ${each.textContent}`), selector);

test('a page\'s words stand clear of what is over them, whole and inside the page', { skip: skipWithout(BROWSERS) }, async (t) => {
  for (const [template, tags] of COPIED) assert.deepEqual(mirrors(template, ...tags), [], `${template}: the copied markup is the template's`);
  const server = await serve((look) => (look === 'list' ? islandPage('listpage', LIST, 'industry', 'en', 'Counts') : page(look)));
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    for (const look of ['classic', 'next']) {
      for (const width of [390, 1440]) {
        const tab = await browser.newPage({ viewport: { width, height: 900 } });
        await tab.goto(`${origin}/page/${look}/en`);
        await tab.evaluate(() => document.fonts.ready);
        await t.test(`${look}, ${width} px: a help text and a folded introduction's button stand clear of what is before them`, async () => {
          const over = await tab.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>('.pair')).flatMap((pair) => {
            const before = pair.querySelector('.edge') as HTMLElement;
            const inner = before.querySelector('input, button') ?? before;
            const after = pair.querySelector('.after') as HTMLElement;
            if (!after.getClientRects().length) return [];
            const room = after.getBoundingClientRect().top - inner.getBoundingClientRect().bottom;
            return room < 0 ? [`${pair.dataset.said}: ${room.toFixed(1)} px`] : [];
          }));
          assert.deepEqual(over, []);
        });
        if (width !== 390) { await tab.close(); continue; }
        await t.test(`${look}, 390 px: the names and the lines of a tile are whole`, async () => {
          assert.deepEqual(await cut(tab, '.ui-tile-label-text, .ui-tile-sub, .ui-tile-sub2, .ui-tile-source'), []);
        });
        await t.test(`${look}, 390 px: the names of the bottom bar are whole, inside the bar`, async () => {
          assert.ok(await tab.locator('.ui-bottombar').isVisible());
          assert.deepEqual(await cut(tab, '.ui-bottombar-label'), []);
          assert.deepEqual(await tab.evaluate(() => {
            const bar = (document.querySelector('.ui-bottombar') as HTMLElement).getBoundingClientRect();
            return Array.from(document.querySelectorAll('.ui-bottombar-label')).filter((each) => each.getBoundingClientRect().bottom > bar.bottom + 0.5 || each.getBoundingClientRect().top < bar.top)
              .map((each) => each.textContent);
          }), []);
        });
        await t.test(`${look}, 390 px: a name with no place to break stays inside the page`, async () => {
          assert.deepEqual(await tab.evaluate(() => Array.from(document.querySelectorAll('h1, h2, h3, h4, label')).filter((each) => {
            const words = document.createRange();
            words.selectNodeContents(each);
            return words.getBoundingClientRect().right > window.innerWidth;
          }).map((each) => `${each.tagName} ${each.className}`)), []);
          assert.ok(await tab.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
        });
        await tab.close();
      }
    }
    await t.test('the lines over a list\'s section stand in from its plate\'s edge', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/list/en`);
      const line = tab.getByText('The latest 12 weeks of counts, per site.');
      await line.waitFor();
      const room = await line.evaluate((each) => each.getBoundingClientRect().left - (each.closest('.ui-plate') as HTMLElement).getBoundingClientRect().left);
      assert.ok(room >= 8, `${room} px`);
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
