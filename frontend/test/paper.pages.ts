// Every page of the menu on paper, in a real browser (Playwright on the machine's own Chrome or Edge), in both looks: the
// pages Django printed on THE test world in the test run's own database (core/tests_paper.py keeps them in
// .build/island-props), under the policy they were sent with. Run by `npm run test:pages` after the Django tests; missing
// pages fail it, never skip it. A farm's paper is read without the screen: what stands past the sheet is shrunk, then cut,
// and nobody sees it. So, in print media at the sheet the pages ask for (static/css/ds.css, @page):
//   - no table, and no word, is wider than the sheet;
//   - the line that says whose figures these are, when the page was drawn and who printed it stands on the paper, and is
//     what each sheet's foot says (frontend/paper.ts);
//   - no figure is broken over two lines.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import type { Page } from 'playwright-core';

import { BROWSERS, skipWithout } from './browsers.js';
import { openKept, withPages } from './kept-pages.js';
import { SHEET } from './sheets.js';

// the pages whose tables were cut off (LATE-46), each with rows in the test world: a page that lost its table says nothing
const TABLES = ['authority-questions', 'operations-feeding-board', 'operations-harvests', 'operations-units', 'operations-production-plans',
  'tanks', 'operations-health-treatments', 'operations-feeding', 'operations-harvest-plan', 'users', 'operations-feed-plan', 'species', 'systems',
  'operations-health-lice', 'operations-health-events', 'reports-duties'];

interface Paper { wide: string[]; words: string[]; broken: string[]; line: string; foot: string; tables: number; cues: string[]; facts: boolean[]; parted: number }

const read = (tab: Page, sheet: number): Promise<Paper> => tab.evaluate((width) => {
  const main = document.getElementById('content') as HTMLElement;
  const shown = (part: Element): boolean => part.getClientRects().length > 0 && !part.closest('.sr-only');
  const words: string[] = [];
  const broken: string[] = [];
  const walk = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const said = walk.currentNode.textContent?.trim() ?? '';
    const part = walk.currentNode.parentElement as HTMLElement;
    if (!said || !shown(part) || part.closest('script, style, option, canvas')) continue;
    const range = document.createRange();
    range.selectNodeContents(walk.currentNode);
    const boxes = [...range.getClientRects()].filter((box) => box.width > 1);
    if (boxes.some((box) => box.right + scrollX > width + 1)) words.push(said.slice(0, 40));
    if (/^[-–]?\d[\d.,]*$/.test(said) && new Set(boxes.map((box) => Math.round(box.top))).size > 1) broken.push(said);
  }
  const line = document.querySelector('[data-paper-line]') as HTMLElement;
  return {
    wide: [...document.querySelectorAll('table')].filter((table) => shown(table) && table.getBoundingClientRect().right > width + 1)
      .map((table) => `${table.className} ${Math.round(table.getBoundingClientRect().width)} px`),
    parted: [...main.querySelectorAll('dl > div')].filter((fact) => shown(fact) && getComputedStyle(fact).breakInside !== 'avoid').length,
    facts: [...main.querySelectorAll('.ui-list-card-facts > div')].map(shown),
    cues: [...main.querySelectorAll('[id$="cue"]')].filter(shown).map((cue) => cue.textContent ?? ''),
    words, broken, tables: [...main.querySelectorAll('table')].filter(shown).length,
    line: shown(line) ? line.innerText.replace(/\s+/g, ' ').trim() : '',
    foot: getComputedStyle(document.documentElement).getPropertyValue('--paper-line'),
  };
}, sheet);

test('every page of the menu fits its sheet and says whose it is and how old', { skip: skipWithout(BROWSERS), concurrency: 4 }, async (t) => {
  await withPages('paper-', 80, async (browser, origin, names) => {
    await Promise.all(names.map(async (name) => {
      await t.test(name, async () => {
        const tab = await browser.newPage({ viewport: { width: 1280, height: 900 } });
        try {
          await openKept(tab, origin, name);
          assert.equal(await tab.locator('[data-paper-line]').isVisible(), false, 'the line is for paper');
          await tab.emulateMedia({ media: 'print' });
          await tab.setViewportSize({ width: SHEET, height: 720 });
          await tab.waitForTimeout(100);
          const found = await read(tab, SHEET);
          assert.deepEqual({ wide: found.wide, words: found.words, broken: found.broken }, { wide: [], words: [], broken: [] });
          assert.deepEqual(found.cues, [], 'nothing scrolls on paper');
          assert.match(found.line, /^Test Farm AS · .*23\.11\.2026 \d\d:42 .*test\.admin/, 'whose, how old, by whom');
          assert.equal(found.foot, JSON.stringify(found.line), 'every sheet says it at its foot');
          assert.ok(await tab.evaluate(() => {
            const dialog = document.getElementById('modal') as HTMLDialogElement;
            dialog.innerHTML = '<div><div class="modal-body"><p>Words</p></div></div>';
            dialog.showModal();
            const line = (document.querySelector('[data-paper-line]') as HTMLElement).getBoundingClientRect();
            return line.height > 0 && line.bottom <= dialog.getBoundingClientRect().top;
          }), 'a dialog printed alone stands under the line');
          assert.equal(found.parted, 0, 'no name on one sheet with its value on the next');
          assert.ok(found.facts.every(Boolean), 'all a card says is on the paper');
          if (name.endsWith('-alarms-severity-rules')) assert.ok(found.facts.length >= 13, 'the thirteen settings of a severity, on its card');
          if (TABLES.some((table) => name.endsWith(`-${table}`))) assert.ok(found.tables, 'its table is on the paper');
        } finally { await tab.close(); }
      });
    }));
  });
});
