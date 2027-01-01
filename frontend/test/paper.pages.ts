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
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';
import { SHEET } from './sheets.js';

const KEPT = resolve('.build/island-props');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
// the pages whose tables were cut off (LATE-46), each with rows in the test world: a page that lost its table says nothing
const TABLES = ['alarms-severity-rules', 'authority-questions', 'operations-feeding-board', 'operations-harvests', 'operations-units', 'operations-production-plans',
  'tanks', 'operations-health-treatments', 'operations-feeding', 'operations-harvest-plan', 'users', 'operations-feed-plan', 'species', 'systems',
  'operations-health-lice', 'operations-health-events', 'reports-duties'];

interface Paper { wide: string[]; words: string[]; broken: string[]; line: string; foot: string; tables: number }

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
    words, broken, tables: [...main.querySelectorAll('table')].filter(shown).length,
    line: shown(line) ? line.innerText.replace(/\s+/g, ' ').trim() : '',
    foot: getComputedStyle(document.documentElement).getPropertyValue('--paper-line'),
  };
}, sheet);

test('every page of the menu fits its sheet and says whose it is and how old', { skip: skipWithout(BROWSERS), concurrency: 4 }, async (t) => {
  const names = existsSync(KEPT) ? readdirSync(KEPT).filter((name) => /^paper-(classic|next)-.*\.html$/.test(name)).map((name) => name.slice(0, -'.html'.length)) : [];
  assert.ok(names.length > 80, `${names.length} pages kept: run core.tests_paper first`);
  const browser = await launch();
  const server = createServer((request, response) => {
    const { pathname } = new URL(request.url ?? '/', 'http://localhost');
    const page = /^\/page\/([\w-]+)$/.exec(pathname)?.[1];
    if (page && names.includes(page)) {
      const html = readFileSync(join(KEPT, `${page}.html`), 'utf8');
      response.writeHead(200, { 'Content-Security-Policy': policy(/nonce="([^"]+)"/.exec(html)?.[1] ?? ''), 'Content-Type': 'text/html; charset=utf-8' });
      response.end(html);
      return;
    }
    const file = join(resolve('.'), pathname);
    if (!pathname.startsWith('/static/') || !file.startsWith(resolve('static')) || !existsSync(file)) { response.writeHead(404).end(); return; }      // a poll has no server behind it
    response.writeHead(200, { 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
    response.end(readFileSync(file));
  });
  await new Promise<void>((done) => { server.listen(0, '127.0.0.1', done); });
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  try {
    await Promise.all(names.map(async (name) => {
      await t.test(name, async () => {
        const tab = await browser.newPage({ viewport: { width: 1280, height: 900 } });
        try {
          await tab.goto(`${origin}/page/${name}`);
          await tab.waitForFunction(() => [...document.querySelectorAll('.ui-island')].every((root) => root.childElementCount));
          assert.equal(await tab.locator('[data-paper-line]').isVisible(), false, 'the line is for paper');
          await tab.emulateMedia({ media: 'print' });
          await tab.setViewportSize({ width: SHEET, height: 720 });
          await tab.waitForTimeout(100);
          const found = await read(tab, SHEET);
          assert.deepEqual({ wide: found.wide, words: found.words, broken: found.broken }, { wide: [], words: [], broken: [] });
          assert.match(found.line, /^Test Farm AS · .*23\.11\.2026 \d\d:42 .*test\.admin/, 'whose, how old, by whom');
          assert.equal(found.foot, JSON.stringify(found.line), 'every sheet says it at its foot');
          assert.ok(await tab.evaluate(() => {
            const dialog = document.getElementById('modal') as HTMLDialogElement;
            dialog.innerHTML = '<div><div class="modal-body"><p>Words</p></div></div>';
            dialog.showModal();
            const line = (document.querySelector('[data-paper-line]') as HTMLElement).getBoundingClientRect();
            return line.height > 0 && line.bottom <= dialog.getBoundingClientRect().top;
          }), 'a dialog printed alone stands under the line');
          if (TABLES.some((table) => name.endsWith(`-${table}`))) assert.ok(found.tables, 'its table is on the paper');
        } finally { await tab.close(); }
      });
    }));
  } finally {
    server.close();
    await browser.close();
  }
});
