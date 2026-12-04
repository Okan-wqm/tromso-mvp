// A list's row actions on a phone (COVERAGE.md backlog, found by production-plan-charts: Production plans' Growth plan, Plan
// harvest and Delete covered about 85 % of a row at 390 px). In a real browser (Playwright; skipped where there is no Chrome
// or Edge, never under CI=1), the list page island with labelled row actions, as core/listprops.py writes them:
//   - at 390 px the actions scroll with their row: the row's first cell (its name, the link to it) is never under them,
//     wherever the table frame is scrolled to;
//   - at 1440 px the actions column stays at the frame's right edge while a wide table scrolls (the desktop as before).
// One rule for every list (static/css/ds.css, Table). Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { islandPage, serve } from './island-page.js';
import { LIST_PROPS } from './pages/list-props.js';

const labelled = (href: string, label: string, icon: string, danger = false) =>
  ({ kind: 'link' as const, href, label, icon, danger, labelled: true });

const PROPS = {
  ...LIST_PROPS,
  table: {
    ...LIST_PROPS.table,
    rows: LIST_PROPS.table.rows.map((row) => ({ ...row, actions: [
      labelled(`/plans/${row.key}/growth/`, 'Growth plan', 'chart-line'),
      labelled(`/plans/${row.key}/harvest/`, 'Plan harvest', 'calendar'),
      labelled(`/plans/${row.key}/delete/`, 'Delete', 'trash', true),
    ] })),
  },
};

test('a list\'s row actions never cover its rows on a phone', { skip: skipWithout(BROWSERS) }, async (t) => {
  const server = await serve((theme, language) => islandPage('listpage', PROPS, theme, language, 'Production plans'));
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    await t.test('at 390 px the first cell of every row is never under the actions, wherever the frame is scrolled', async () => {
      const tab = await browser.newPage({ viewport: { width: 390, height: 900 } });
      await tab.goto(`${origin}/page/industry/en`);
      await tab.waitForSelector('[data-island="listpage"][data-mounted] table');
      for (const scrolled of ['start', 'end']) {
        const covered = await tab.evaluate((at) => {
          const frame = document.querySelector<HTMLElement>('.ui-table-wrap');
          if (frame && at === 'end') frame.scrollLeft = frame.scrollWidth;
          const found: string[] = [];
          for (const row of document.querySelectorAll('tbody tr')) {
            const first = row.querySelector<HTMLElement>('th, td');
            const actions = row.querySelector<HTMLElement>('.ui-actions');
            if (!first || !actions) continue;
            const cell = first.getBoundingClientRect();
            const shown = frame ? frame.getBoundingClientRect() : cell;
            const left = Math.max(cell.left, shown.left);
            const right = Math.min(cell.right, shown.right);
            if (right <= left) continue;              // scrolled out of the frame: not covered, only not in sight
            const hit = document.elementFromPoint((left + right) / 2, cell.top + cell.height / 2);
            if (hit && actions.contains(hit)) found.push(first.textContent ?? '');
          }
          return found;
        }, scrolled);
        assert.deepEqual(covered, [], `rows whose first cell is under the actions (frame at its ${scrolled})`);
      }
      await tab.close();
    });

    await t.test('at 1440 px the actions column stays at the frame\'s right edge', async () => {
      const tab = await browser.newPage({ viewport: { width: 1440, height: 900 } });
      await tab.goto(`${origin}/page/industry/en`);
      await tab.waitForSelector('[data-island="listpage"][data-mounted] table');
      const position = await tab.evaluate(() => getComputedStyle(document.querySelector('td.ui-actions') as Element).position);
      assert.equal(position, 'sticky');
      await tab.close();
    });
  } finally {
    await browser.close();
    server.close();
  }
});
