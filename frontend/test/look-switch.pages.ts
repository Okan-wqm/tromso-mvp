// The user menu's way between the looks on pages the server drew (Sites with a filter, in each look, in English and
// Norwegian: core/tests_ui_look.py keeps them in .build/island-props, from the test run's own database), with the
// product's scripts and sheets under the server's policy, in a real browser. Run by `npm run test:pages` after the Django
// tests (CI's Django job). At 390 and 1440 px, in either look, it holds:
//   - the user menu opens by keyboard (Enter on its button) and Tab reaches the way into the other look;
//   - the link is the one the server printed: the page's own address, its query kept, `ui=` the other look's;
//   - the link and the whole menu are drawn inside the window: nothing on the page scrolls sideways with the menu open
//     (the menu's theme row of six buttons was wider than the menu: review 1 of look-switch, M1), nor with it closed.
// Test code only.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, join, resolve } from 'node:path';

import type { Page } from 'playwright-core';

import { BROWSERS, browser as launch, skipWithout } from './browsers.js';
import { policy } from './csp.js';

const PAGES = resolve('.build/island-props');
const STATIC = resolve('static');
const TYPES: Record<string, string> = { '.css': 'text/css', '.js': 'text/javascript', '.woff2': 'font/woff2', '.png': 'image/png', '.svg': 'image/svg+xml' };
const LOOKS = ['classic', 'next'];
const LANGUAGES = ['en', 'nb'];
const OTHER: Record<string, string> = { classic: 'next', next: 'classic' };

function kept(look: string, language: string): string {
  return join(PAGES, `look-switch-${look}-${language}.html`);
}

/** The nonce Django printed the page with: the policy the server sent with it allows it. */
function nonceOf(html: string): string {
  return /nonce="([^"]+)"/.exec(html)?.[1] ?? '';
}

function serve(): Promise<Server> {
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://localhost');
    const page = /^\/page\/(classic|next)\/(en|nb)$/.exec(url.pathname);
    if (page) {
      const html = readFileSync(kept(page[1] ?? '', page[2] ?? ''), 'utf8');
      response.writeHead(200, { 'Content-Security-Policy': policy(nonceOf(html)), 'Content-Type': 'text/html; charset=utf-8' });
      response.end(html);
      return;
    }
    const headers = { 'Content-Security-Policy': policy() };
    const file = url.pathname.startsWith('/static/') ? join(STATIC, url.pathname.slice('/static/'.length)) : '';
    if (file.startsWith(STATIC) && existsSync(file)) {
      response.writeHead(200, { ...headers, 'Content-Type': TYPES[extname(file)] ?? 'application/octet-stream' });
      response.end(readFileSync(file));
      return;
    }
    response.writeHead(url.pathname === '/ui/strip/' ? 503 : 404, headers);       // the strip: no server behind it here
    response.end();
  });
  return new Promise((done) => server.listen(0, '127.0.0.1', () => done(server)));
}

/** How wide the page is against the window, and the menu's content against its box. */
async function widths(tab: Page): Promise<{ page: number; window: number; menu: number; menuBox: number }> {
  return tab.evaluate(() => {
    const menu = document.querySelector<HTMLElement>('#user-panel');
    return { page: document.documentElement.scrollWidth, window: window.innerWidth,
      menu: menu ? menu.scrollWidth : 0, menuBox: menu ? menu.clientWidth : 0 };
  });
}

test('the way between the looks in the user menu of pages the server drew', { skip: skipWithout(BROWSERS) }, async (t) => {
  const missing = LOOKS.flatMap((look) => LANGUAGES.map((language) => kept(look, language))).filter((path) => !existsSync(path));
  if (missing.length === LOOKS.length * LANGUAGES.length) {
    t.skip('core.tests_ui_look did not run (a labels run without it): no page was kept');
    return;
  }
  assert.deepEqual(missing, [], 'core.tests_ui_look keeps all four pages');
  assert.ok(existsSync(join(STATIC, 'js', 'shell.js')), 'static/js has no build: run npm run build');
  const server = await serve();
  const address = server.address();
  const origin = `http://127.0.0.1:${typeof address === 'object' && address ? address.port : 0}`;
  const browser = await launch();
  try {
    for (const look of LOOKS) {
      for (const language of LANGUAGES) {
        for (const width of [390, 1440]) {
          await t.test(`${look}-${language} at ${width} px: the menu opens by keyboard, Tab reaches the way to the ${OTHER[look]} look, nothing scrolls sideways`, async () => {
            const tab = await browser.newPage({ viewport: { width, height: 800 } });
            await tab.goto(`${origin}/page/${look}/${language}`);
            await tab.waitForSelector(`html${look === 'next' ? '[data-ui="next"]' : ':not([data-ui])'} .user-trigger`);
            const closed = await widths(tab);
            assert.ok(closed.page <= closed.window + 1, `with the menu closed the page is ${closed.page} px in a ${closed.window} px window`);
            await tab.focus('.user-trigger');
            await tab.keyboard.press('Enter');
            await tab.waitForSelector('#user-panel:not([hidden])');
            const open = await widths(tab);
            assert.ok(open.menu <= open.menuBox + 1, `the menu's content is ${open.menu} px in its ${open.menuBox} px box`);
            assert.ok(open.page <= open.window + 1, `with the menu open the page is ${open.page} px in a ${open.window} px window`);
            const target = `[data-look="${OTHER[look]}"]`;
            let reached = false;
            for (let presses = 0; presses < 15 && !reached; presses += 1) {
              await tab.keyboard.press('Tab');
              reached = await tab.evaluate((selector) => document.activeElement?.matches(selector) ?? false, target);
            }
            assert.ok(reached, `Tab reaches ${target}`);
            const link = tab.locator(target);
            assert.ok(await link.isVisible(), 'drawn');
            const box = await link.boundingBox();
            assert.ok(box && box.x >= 0 && box.x + box.width <= width + 0.5, `the link inside the window: ${JSON.stringify(box)}`);
            assert.equal(await link.getAttribute('href'), `/sites/?status=active&ui=${OTHER[look]}`, 'the server\'s address');
            await tab.close();
          });
        }
      }
    }
  } finally {
    await browser.close();
    server.close();
  }
});
