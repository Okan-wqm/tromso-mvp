// Every page of the menu as a keyboard and a screen reader go through it, in a real browser (Playwright on the machine's own
// Chrome or Edge), on a phone's width and an office screen's, in both looks: the pages Django printed on THE test world
// (core/tests_paper.py keeps them). Run by `npm run test:pages` after the Django tests; missing pages fail it, never skip it.
// Held by axe-core: headings skip no level, no two landmarks have one name, what scrolls is reached by the keyboard, and
// what is pressed is at least 24 px. (The server's own HTML of every tab's pages: core/tests_headings.py.)
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { BROWSERS, skipWithout } from './browsers.js';
import { openKept, withPages } from './kept-pages.js';

const RULES = ['heading-order', 'landmark-unique', 'scrollable-region-focusable', 'target-size'];
type Axe = { run: (context: unknown, options: unknown) => Promise<{ violations: { id: string; nodes: { html: string }[] }[] }> };

test('no page skips a heading, names two landmarks alike or holds what a keyboard cannot reach', { skip: skipWithout(BROWSERS), concurrency: 4 }, async (t) => {
  await withPages('paper-', 80, async (browser, origin, names) => {
    await Promise.all(names.map(async (name) => {
      await t.test(name, async () => {
        const tab = await browser.newPage({ viewport: { width: 390, height: 844 } });
        try {
          await openKept(tab, origin, name);
          await tab.addScriptTag({ url: `${origin}/axe.js` });
          for (const width of [390, 1280]) {
            await tab.setViewportSize({ width, height: 844 });
            await tab.waitForTimeout(100);
            const found = await tab.evaluate(async (rules) => (await (window as unknown as { axe: Axe }).axe.run(document, { runOnly: { type: 'rule', values: rules }, resultTypes: ['violations'] }))
              .violations.flatMap((each) => each.nodes.map((node) => `${each.id}: ${node.html.slice(0, 160)}`)), RULES);
            assert.deepEqual(found, [], `at ${width} px`);
          }
        } finally { await tab.close(); }
      });
    }));
  });
});
